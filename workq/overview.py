"""Gather how the project stands: what waits for a lead, who works, the sprint and what happened.

Each part comes from one look at `work-queue` and GitHub, and nothing is changed. Without GitHub it
holds what the queue knows, and says what is missing.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from workq.check_wait import PASSED
from workq.claims import TIME_FORMAT
from workq.github import GitHubError
from workq.proposing import ProposeError, list_proposals
from workq.sprints import list_sprints
from workq.status import read_status
from workq.tasks import shorten
from workq.watching import _PENDING
from workq.who import _kind

RECENT = timedelta(hours=24)


@dataclass
class Waiting:
    """Something that a lead can act on."""

    kind: str  # "review", "closed", "delivery", "close", "paused", "proposal" or "advice"
    text: str
    command: str | None  # for the next step, if there is one
    pr: int | None = None
    task: str | None = None
    issue: int | None = None
    checks: str | None = None  # "passed", "failed", "running", "none" or "unknown"

    def to_data(self):
        return {"kind": self.kind, "text": self.text, "command": self.command, "pr": self.pr,
                "task": self.task, "issue": self.issue, "checks": self.checks}


@dataclass
class Working:
    """A task that a worker has to do something about."""

    worker: str
    task: str
    text: str
    state: str  # "working" or "changes requested"
    since: datetime | None
    expired: bool = False
    pr: int | None = None
    on_offer_since: datetime | None = None  # when another worker could first take it over

    def to_data(self, now):
        minutes = None if self.since is None else int((now - self.since).total_seconds() // 60)
        return {"worker": self.worker, "task": self.task, "text": self.text, "state": self.state,
                "since": self.since and self.since.strftime(TIME_FORMAT), "minutes": minutes,
                "expired": self.expired, "pr": self.pr,
                "on_offer_since": self.on_offer_since
                and self.on_offer_since.strftime(TIME_FORMAT)}


@dataclass
class Happened:
    at: datetime
    event: str  # as in `workq who`, or "merged"
    task: str | None = None
    pr: int | None = None
    worker: str | None = None  # None if the worker in the record cannot have done it
    message: str | None = None
    text: str | None = None  # of the task, if it is known

    def to_data(self):
        return {"at": self.at.strftime(TIME_FORMAT), "event": self.event, "task": self.task,
                "pr": self.pr, "worker": self.worker, "message": self.message,
                "text": self.text}


@dataclass
class Overview:
    checked_at: datetime
    target: str | None
    waiting: list = field(default_factory=list)  # for a lead
    working: list = field(default_factory=list)  # the longest first
    sprint: str | None = None  # the branch of the open sprint
    closing: str | None = None  # the branch of a sprint that takes no new claims
    tasks: dict = field(default_factory=dict)  # how many are in each state
    events: list = field(default_factory=list)  # of the last 24 hours, the latest first
    problems: int = 0  # how many things `workq status` says the maintainer has to settle
    missing: list = field(default_factory=list)  # what GitHub would have said
    github_error: str | None = None

    def to_data(self):
        """Return the same facts as plain JSON values."""
        return {"checked_at": self.checked_at.strftime(TIME_FORMAT), "target": self.target,
                "waiting_for_lead": [item.to_data() for item in self.waiting],
                "working": [item.to_data(self.checked_at) for item in self.working],
                "sprint": {"open": self.sprint, "closing": self.closing, "tasks": self.tasks},
                "events": [event.to_data() for event in self.events],
                "problems": self.problems, "missing": self.missing,
                "github_error": self.github_error}


def read_overview(queue, pulls, repo=".", now=None):
    """Return the Overview. This changes no branch, record or pull request."""
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    snapshot = queue.load()
    status = read_status(queue, pulls, now=now, snapshot=snapshot)
    found = Overview(now, status.target, problems=len(status.problems))
    errors = []

    def ask(what, question, default):
        try:
            return question()
        except GitHubError as error:
            found.missing.append(what)
            errors.append(str(error))
            return default

    results = ask("which pull requests are merged", pulls.results, [])
    checks = ask("checks", pulls.open_checks, None) if results else None
    if status.github_error:
        errors.append(status.github_error)
    sprints = list_sprints(queue, pulls, snapshot=snapshot, status=status)
    if sprints.github_error:
        found.missing.append("deliveries")
        errors.append(sprints.github_error)

    history = _history(queue.changes(snapshot))
    claims = {entry.claim.task: entry for entry in status.tasks + status.elsewhere if entry.claim}
    merged = {pull.number for pull in results if pull.state == "merged"}
    paused = []
    for task, entry in claims.items():
        claim = entry.claim
        if claim.pr in merged:
            continue
        asked = (claim.state == "submitted" and claim.revise is not None
                 and not claim.revise.answered)
        if claim.state == "claimed" or asked:
            since = claim.revise.requested_at if asked else history.claimed.get(claim.attempt)
            found.working.append(Working(
                claim.worker, task, claim.text, "changes requested" if asked else "working",
                since, not asked and claim.expired(now), claim.pr, entry.on_offer_since))
        elif claim.state == "submitted":
            found.waiting.append(_review(claim, checks, results))
        elif claim.state == "paused":
            paused.append(Waiting(
                "paused", f"paused: {shorten(claim.text)}",
                f"workq release {task} --maintainer --reason WHY", task=task))
    found.waiting.sort(key=lambda item: item.pr)
    found.working.sort(key=lambda item: item.since or now)

    found.sprint = sprints.open and sprints.open.branch
    found.closing = sprints.closing and sprints.closing.branch
    if sprints.open:
        found.tasks = sprints.open.tasks
    else:
        for entry in status.tasks:
            found.tasks[entry.state] = found.tasks.get(entry.state, 0) + 1
    found.waiting = _deliveries(sprints, checks) + found.waiting + paused
    found.waiting += ask("open proposals", lambda: _proposals(repo), [])
    found.waiting += [Waiting("advice", line, None) for line in sprints.advice]

    recent = history.events + [Happened(pull.merged_at, "merged", pr=pull.number,
                                        message=pull.branch,
                                        text=_task_text(snapshot, pull.branch))
                               for pull in results if pull.state == "merged" and pull.merged_at]
    # Turned around first, so that of two in the same second the later one comes first.
    found.events = sorted((event for event in reversed(recent) if event.at >= now - RECENT),
                          key=lambda event: event.at, reverse=True)
    found.github_error = errors[0] if errors else None
    return found


@dataclass
class _History:
    claimed: dict  # when each attempt was first claimed
    events: list


def _history(changes):
    claimed, events, records = {}, [], {}
    with_record = {change.commit for change in changes if change.claim is not None}
    for change in changes:
        claim = change.claim
        if claim is None:
            if change.commit not in with_record and not change.path.startswith(".workq/claims/"):
                events.append(Happened(change.time, "changed", message=change.subject))
            continue
        kind, own = _kind(records.get(claim.task), claim)
        records[claim.task] = claim
        if kind == "claimed":
            claimed[claim.attempt] = change.time
        if kind != "renewed":
            events.append(Happened(change.time, kind, claim.task, claim.pr,
                                   claim.worker if own else None, change.subject, claim.text))
    return _History(claimed, events)


def _task_text(snapshot, branch):
    """Return the text of the task that `branch` is an attempt at, or None."""
    parts = branch.split("/")
    claim = snapshot.claims.get(parts[1]) if len(parts) == 3 and parts[0] == "workq" else None
    return claim and claim.text


def _checks(checks, number):
    if checks is None or number not in checks:
        return "unknown"
    results = [(check.result or "").strip().upper() for check in checks[number]]
    if not results:
        return "none"
    if any(result not in PASSED and result not in _PENDING for result in results):
        return "failed"
    return "running" if any(result in _PENDING for result in results) else "passed"


def _review(claim, checks, results):
    closed = any(pull.number == claim.pr and pull.state == "closed" for pull in results)
    if closed:
        return Waiting("closed", f"closed unmerged: {shorten(claim.text)}",
                       f"workq reject {claim.pr} --reason WHY", claim.pr, claim.task)
    state = _checks(checks, claim.pr)
    word = "no checks" if state == "none" else f"checks {state}"
    return Waiting("review", f"{word}: {shorten(claim.text)}", f"workq review {claim.pr}",
                   claim.pr, claim.task, checks=state)


def _deliveries(sprints, checks):
    numbers = [(sprint.branch, pull.number) for sprint in sprints.delivering
               for pull in sprint.pulls if pull.state == "open"]
    closing = sprints.closing
    waiting = closing and closing.waiting
    if waiting and waiting.pr:
        numbers.append((closing.branch, waiting.pr))
    found = []
    for branch, number in numbers:
        state = _checks(checks, number)
        word = "no checks" if state == "none" else f"checks {state}"
        found.append(Waiting("delivery", f"{word}: delivers {branch}",
                             f"gh pr merge {number} --merge", number, checks=state))
    if waiting and waiting.undelivered and not waiting.pr and not waiting.unfinished:
        found.append(Waiting("close", f"{closing.branch} is ready to deliver",
                             "workq sprint close --test COMMAND"))
    return found


def _proposals(repo):
    try:
        proposals = list_proposals(repo, access=False)
    except ProposeError:
        return []  # issues are turned off, so there can be none
    return [Waiting("proposal", f"{item.kind} by {item.author}: {item.title}",
                    f"workq propose --show {item.number}", issue=item.number)
            for item in proposals]
