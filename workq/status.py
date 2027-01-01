"""Describe the queue for a person: every unchecked task, and what the maintainer must settle.

Eligibility comes from `workq/choosing.py`, so this never disagrees with `workq claim`.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from workq import floors, pins, versioning
from workq.choosing import describe_lost, survey, without_box
from workq.claims import TIME_FORMAT, Claim
from workq.completed import TASKS
from workq.github import GitHubError
from workq.needs import labels, misplaced_needs
from workq.tasks import Task, matching, parse_tasks

AVAILABLE = "available"
CLAIMED = "claimed"
IN_REVIEW = "awaiting review"
PAUSED = "paused"
WAITING = "waiting"  # for other tasks that it needs
BLOCKED = "blocked"  # the maintainer has to settle something before anyone can claim it


@dataclass
class Entry:
    """One unchecked task, with its record if it has one."""

    state: str
    reason: str | None
    task: Task
    claim: Claim | None = None
    renewed_at: datetime | None = None  # when it was claimed, if it has not been renewed
    branch_changed_at: datetime | None = None  # None if no work was pushed, or not looked up
    unrecorded_pr: int | None = None  # open from the claim's own branch, but not in its record
    steps_done: int | None = 0  # None if the result branch no longer has the task as claimed
    steps_on_branch: bool = False  # whether they were counted there, not on the target
    on_offer_since: datetime | None = None  # when another worker could first take it over

    @property
    def minimum(self):
        """The oldest version of workq that may take the task, or None."""
        return floors.minimum(self.task)

    @property
    def version_warning(self):
        """What to say if the attempt's workq is older than that, or None."""
        return None if self.state == AVAILABLE else floors.warning(self.minimum, self.claim)


@dataclass
class Status:
    checked_at: datetime
    target: str | None  # None if no work is offered
    base: str | None
    tasks: list[Entry] = field(default_factory=list)
    elsewhere: list[Entry] = field(default_factory=list)  # unfinished, on other targets
    problems: list[str] = field(default_factory=list)  # for the maintainer to settle
    github_error: str | None = None  # why pull requests could not all be checked
    holds: list = field(default_factory=list)  # active holds in the config

    def to_data(self):
        """Return the same facts as plain JSON values."""
        return {"checked_at": _time(self.checked_at), "target": self.target, "base": self.base,
                "tasks": [_entry_data(entry) for entry in self.tasks],
                "other_targets": [_entry_data(entry) for entry in self.elsewhere],
                "problems": self.problems, "github_error": self.github_error,
                "holds": [hold.to_data() for hold in self.holds]}


def read_status(queue, pulls, now=None, snapshot=None, *, every_push=False):
    """Look at the queue once, as of `snapshot` if given.

    When work was last pushed is looked up for running claims or, with `every_push`, also for those
    that are submitted or paused.

    This changes no branch, record or pull request.
    """
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    snapshot = snapshot or queue.load()
    found = survey(queue, snapshot, pulls, now)
    status = Status(now, found.target, found.base, problems=list(found.problems),
                    holds=list(found.active_holds))
    reasons = {task.line: reason for task, reason in found.refused}
    for task in sorted(found.eligible + [task for task, _ in found.refused],
                       key=lambda task: task.line):
        claim = found.records.get(task.line)
        reason = reasons.get(task.line)
        if reason is None:
            hold = found.holds.get(task.line)
            why = hold.reason() if hold else _why_free(claim)
            if hold and claim is not None and claim.handed_over:
                why = f"{why}; {_why_free(claim)}"
            status.tasks.append(Entry(AVAILABLE, why, task, claim))
        elif task.line in found.waiting:
            status.tasks.append(Entry(WAITING, reason, task, claim))
        elif claim is None or task.line in found.unclear:
            status.tasks.append(Entry(BLOCKED, reason, task, claim))
        else:
            status.tasks.append(Entry(_state(claim), reason, task, claim))

    elsewhere, lost = without_box(queue, snapshot, found.target, found.tasks)
    status.elsewhere = [Entry(_state(claim), _why_held(claim), task, claim)
                        for claim, task in elsewhere if not task.checked]
    try:
        for claim in lost:
            if not pulls.merged(claim):
                status.problems.append(describe_lost(claim))
        for entry in status.tasks + status.elsewhere:
            if entry.claim:
                _check_pulls(entry, pulls, status, now)
    except GitHubError as error:
        status.github_error = str(error)
    for task in found.tasks:
        if task.checked:
            continue  # a finished box cannot be offered too early, and stays in the file a while
        for label in misplaced_needs(task, labels(found.tasks)):
            status.problems.append(f"line {task.line}: its box line has \"Needs: {label}\", which "
                                   "is ignored there; put \"Needs:\" on a line of its own")
        status.problems += [f"line {line}: {message}" for line, message in floors.misplaced(task)
                            + pins.unreadable(task) + pins.misplaced(task)]
    # The survey may have reported some of these already, and twin boxes share a record.
    status.problems = list(dict.fromkeys(status.problems))
    running = [entry for entry in status.tasks + status.elsewhere
               if entry.claim and entry.claim.state == "claimed"]
    # A new attempt starts from the target, so what a released one did no longer counts.
    stepped = [entry for entry in status.tasks + status.elsewhere
               if entry.task.steps and entry.claim and entry.claim.state != "released"]
    held = [entry for entry in status.tasks + status.elsewhere
            if every_push and entry.claim and entry.claim.state in ("submitted", "paused")]
    results = queue.results([entry.claim for entry in running + stepped + held])
    changed = queue.changed_at_many(snapshot, [entry.claim.task for entry in running])
    for entry in running:
        entry.renewed_at = changed.get(entry.claim.task)
    commit_times = queue.commit_times(
        [results[entry.claim.attempt] for entry in running + held
         if entry.claim.attempt in results])
    for entry in running + held:
        if entry.claim.attempt in results:
            entry.branch_changed_at = commit_times.get(results[entry.claim.attempt])
    for entry in status.tasks + status.elsewhere:
        entry.steps_done = _done(entry.task)
    for entry in status.tasks:
        offer = found.offered.get(entry.task.line)
        entry.on_offer_since = offer.since if offer else None
    stepped_results = [(entry, results[entry.claim.attempt]) for entry in stepped
                       if entry.claim.attempt in results]
    if stepped_results:
        contents = queue.read_files([(commit, TASKS) for _, commit in stepped_results])
        for (entry, _), text in zip(stepped_results, contents):
            entry.steps_on_branch = True
            entry.steps_done = _done_on_text(text, entry.claim)
    return status


def _done(task):
    return len(task.steps) - len(task.unchecked())


def _done_on_text(text, claim):
    """Count the finished steps in result TASKS.md, or return None if it lacks the claim."""
    if text is None:
        return None
    tasks = parse_tasks(text)
    found = [task for task in matching(tasks, claim.task, claim.heading, claim.text)
             if task.text == claim.text]
    return _done(found[0]) if len(found) == 1 else None


def _state(claim):
    return {"claimed": CLAIMED, "submitted": IN_REVIEW, "paused": PAUSED}[claim.state]


def _why_free(claim):
    if claim is None:
        return None
    if claim.state == "claimed":
        return f"the claim by {claim.worker} has expired"
    if claim.handed_over:
        return f"{claim.reason}; PR {claim.continues.pr} is to be continued"
    return f"released: {claim.reason}" if claim.reason else "released"


def _why_held(claim):
    if claim.state == "submitted":
        reason = f"{claim.task} is submitted as PR {claim.pr}"
        if claim.revise is not None and not claim.revise.answered:
            reason += f"; changes requested: {claim.revise.reason}"
        return reason
    if claim.state == "paused":
        return f"{claim.task} is paused: {claim.reason}"
    return f"{claim.task} is claimed by {claim.worker}"


def _check_pulls(entry, pulls, status, now):
    """Compare a record with its task's pull requests, and note what the maintainer must settle."""
    claim = entry.claim
    own = False
    for number, branch in pulls.all_open(claim.task):
        if number == claim.pr or branch == claim.branch:
            own = True
            if claim.state == "claimed":
                entry.unrecorded_pr = number
            if entry.state == CLAIMED and claim.expired(now):
                entry.state = IN_REVIEW
                entry.reason = f"{claim.task} has an expired claim, but PR {number} is open"
        elif (claim.continues is None or number != claim.continues.pr
              or claim.state == "submitted"):
            status.problems.append(f"PR {number} for {claim.task} is open, but it is not from the "
                                   f"latest attempt, {claim.attempt}")
    if claim.state == "submitted" and not own:
        if not pulls.merged(claim):
            status.problems.append(f"{claim.task} is submitted as PR {claim.pr}, which was closed "
                                   "without merging: release or pause the task")
        elif entry in status.elsewhere or claim.target in (None, status.target):
            status.problems.append(f"PR {claim.pr} for {claim.task} was merged, but the task's box "
                                   "is unchecked")
        else:
            entry.reason = f"PR {claim.pr} for {claim.task} was merged into {claim.target}"


def _entry_data(entry):
    task, claim = entry.task, entry.claim
    data = {"state": entry.state, "reason": entry.reason, "task": claim.task if claim else task.id,
            "heading": task.heading, "text": task.text, "line": task.line,
            "steps": len(task.steps), "steps_done": entry.steps_done,
            "steps_on_branch": entry.steps_on_branch, "minimum_version": entry.minimum,
            "version_warning": entry.version_warning, "claim": None}
    if entry.on_offer_since:
        data["on_offer_since"] = _time(entry.on_offer_since)
    if claim:
        label = versioning.reported_version(claim)
        data["claim"] = {
            "state": claim.state, "worker": claim.worker, "attempt": claim.attempt,
            "branch": claim.branch, "target": claim.target, "pr": claim.pr,
            "unrecorded_pr": entry.unrecorded_pr,
            "renewed_at": _time(entry.renewed_at),
            "branch_changed_at": _time(entry.branch_changed_at),
            "expires_at": _time(claim.expires_at), "deadline": _time(claim.deadline),
            "worker_version": claim.worker_version, "version_attempt": claim.version_attempt,
            "revise": claim.revise.to_data() if claim.revise is not None else None,
            **versioning.version_data(label, claimed=claim.state == "claimed")}
        data["changes_requested"] = (
            claim.revise.reason if claim.revise is not None and not claim.revise.answered else None)
        if claim.continues is not None:
            data["claim"]["continues"] = claim.continues.to_data()
    return data


def _time(value):
    return value and value.strftime(TIME_FORMAT)
