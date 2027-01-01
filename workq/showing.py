"""Look up tasks: every finished one, or one in full with its earlier attempts.

A task is finished if its box is checked in TASKS.md, or was moved to COMPLETED.md, on a branch that
the project accepts work on. One that has lost its box is finished if its pull request was merged.
The pull request, worker and date come from the claim records and GitHub, which also know the
attempts that were not accepted. When GitHub cannot be reached, a task in COMPLETED.md keeps the
facts written in its entry there.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from workq import floors, versioning
from workq.choosing import describe_lost
from workq.claims import TIME_FORMAT, Claim, ClaimsError, NotAvailable
from workq.github import GitHubError, Result
from workq.status import read_status
from workq.tasks import Task, parse_tasks

FINISHED = "finished"
RELEASED = "released"  # free, but no box offers it
NOT_OFFERED = "not offered"  # it has a box, but not on a branch that workers claim from now

_COMPLETED = "COMPLETED.md"
_FILES = ("TASKS.md", _COMPLETED)
_COMPLETED_TITLE = re.compile(
    r"^(wq-[0-9a-f]{8}): PR ([1-9][0-9]*), (\d{4}-\d{2}-\d{2}), (.+)$")


@dataclass
class Box:
    """Where a task is written."""

    task: Task
    branch: str
    file: str


@dataclass
class Finished:
    id: str | None  # None if its box has no ID and no record matches it
    heading: list[str]
    text: str
    box: Box | None  # None if it was removed
    pr: int | None = None  # these are None if unknown
    worker: str | None = None
    merged_at: datetime | None = None
    version: str | None = None  # effective worker version reported for this attempt
    version_claimed: bool = False  # whether behind-main applies to the version

    def to_data(self):
        return {"task": self.id, "heading": self.heading, "text": self.text, "pr": self.pr,
                "worker": self.worker, "merged_at": _time(self.merged_at),
                "box": _box_data(self.box),
                **versioning.version_data(self.version, claimed=self.version_claimed)}


@dataclass
class Listing:
    # Latest first unless reversed. Those without a date are at the end either way.
    tasks: list[Finished] = field(default_factory=list)
    github_error: str | None = None  # why pull requests could not be checked

    def to_data(self):
        return {"tasks": [task.to_data() for task in self.tasks],
                "github_error": self.github_error}


@dataclass
class Attempt:
    id: str
    branch: str
    claim: Claim | None = None  # its last record, or None if only its pull request is known
    claimed_at: datetime | None = None
    changed_at: datetime | None = None  # last renewed or, if it no longer runs, when that ended
    replaced: bool = False  # another attempt took the task while this one still held it
    pull: Result | None = None

    def to_data(self):
        claim = self.claim
        pull = self.pull and {"number": self.pull.number, "state": self.pull.state,
                              "merged_at": _time(self.pull.merged_at)}
        label = versioning.reported_version(claim)
        continues = ({"continues": claim.continues.to_data()}
                     if claim and claim.continues is not None else {})
        return {**continues,
                "attempt": self.id, "worker": claim and claim.worker, "branch": self.branch,
                "target": claim and claim.target, "base": claim and claim.base,
                "claimed_at": _time(self.claimed_at), "changed_at": _time(self.changed_at),
                "expires_at": claim and _time(claim.expires_at),
                "deadline": claim and _time(claim.deadline),
                "state": claim and claim.state, "replaced": self.replaced,
                "reason": claim and claim.reason, "recorded_pr": claim and claim.pr,
                "worker_version": claim and claim.worker_version,
                "version_attempt": claim and claim.version_attempt,
                **versioning.version_data(label,
                                          claimed=bool(claim and claim.state == "claimed")),
                "pull_request": pull}


@dataclass
class Details:
    id: str
    state: str
    heading: list[str]
    text: str
    box: Box | None
    reason: str | None = None  # why an unfinished task is in its state
    finished: Finished | None = None
    # Oldest first unless reversed. Those without a record are at the end either way.
    attempts: list[Attempt] = field(default_factory=list)
    unreadable: int = 0  # versions of its record that could not be read
    github_error: str | None = None
    version_warning: str | None = None  # if the latest attempt's workq is older than asked for

    @property
    def minimum(self):
        """The oldest version of workq that may take the task, or None if any may or no box says."""
        return floors.minimum(self.box.task) if self.box else None

    def to_data(self):
        done = self.finished
        return {"task": self.id, "state": self.state, "reason": self.reason,
                "heading": self.heading, "text": self.text, "box": _box_data(self.box),
                "steps": [{"text": step.text, "checked": step.checked}
                          for step in (self.box.task.steps if self.box else ())],
                "minimum_version": self.minimum, "version_warning": self.version_warning,
                "pr": done and done.pr, "worker": done and done.worker,
                "merged_at": done and _time(done.merged_at),
                "attempts": [attempt.to_data() for attempt in self.attempts],
                "unreadable_records": self.unreadable, "github_error": self.github_error}


def list_finished(queue, pulls, *, reverse=False):
    """Return a Listing of every finished task. This changes no branch, record or pull request."""
    look = Look(queue, pulls)
    found, seen = [], set()
    for box in look.boxes:
        task = box.task
        task_id = look.id_of(box)
        key = task_id or (tuple(task.heading), task.text)
        if task.checked and key not in seen:
            seen.add(key)
            found.append(look.finished(task_id, box))
    if look.github_error is None:
        boxed = {look.id_of(box) for box in look.boxes}
        found += [look.finished(task_id, None) for task_id in look.snapshot.claims
                  if task_id not in boxed and look.merged(task_id)]
    dated = sorted((task for task in found if task.merged_at),
                   key=lambda task: (task.merged_at, task.pr), reverse=not reverse)
    return Listing(dated + [task for task in found if not task.merged_at], look.github_error)


def show_task(queue, pulls, task_id, *, reverse=False):
    """Return the Details of one task. This changes no branch, record or pull request."""
    look = Look(queue, pulls)
    boxes = [box for box in look.boxes if look.id_of(box) == task_id]
    box = next((box for box in boxes if box.task.checked), boxes[0] if boxes else None)
    attempts, unreadable = look.attempts(task_id)
    claim = look.snapshot.claims.get(task_id)
    if not (box or claim or attempts):
        raise ClaimsError(f"nothing is known of {task_id}. `workq show` lists finished tasks and "
                          "`workq status` the others")
    # A record that was deleted, or a pull request by itself, can be all that is left.
    last = claim or next((attempt.claim for attempt in reversed(attempts) if attempt.claim), None)
    source = box.task if box else last
    if reverse:
        dated = [attempt for attempt in attempts if attempt.claimed_at]
        attempts = dated[::-1] + [attempt for attempt in attempts if not attempt.claimed_at]
    details = Details(task_id, FINISHED, look.heading(task_id, box),
                      source.text if source else "", box, attempts=attempts,
                      unreadable=unreadable, github_error=look.github_error)
    details.version_warning = floors.warning(details.minimum, claim)
    if box.task.checked if box else look.merged(task_id):
        details.finished = look.finished(task_id, box)
        return details

    status = read_status(queue, pulls)
    details.github_error = details.github_error or status.github_error
    for entry in status.tasks + status.elsewhere:
        if task_id in (entry.task.id, entry.claim and entry.claim.task):
            details.state, details.reason = entry.state, entry.reason
            details.version_warning = entry.version_warning
            return details
    if box:
        details.state = NOT_OFFERED
        details.reason = f"its box is on {box.branch}, which is not offering work now"
    elif claim and claim.state != "released":
        details.state, details.reason = claim.state, describe_lost(claim)
    else:
        details.state = RELEASED
        details.reason = "no box offers it" + (f": {claim.reason}" if claim and claim.reason
                                               else "")
    return details


class Look:
    """One look at the queue, the branches with boxes, and GitHub."""

    def __init__(self, queue, pulls):
        self.queue = queue
        self.snapshot = queue.load()
        self.boxes = self._read_boxes()
        self._tagged = {(box.branch, box.task.id) for box in self.boxes if box.task.id}
        self.github_error = None
        try:
            self.results = pulls.results()
        except GitHubError as error:
            self.results, self.github_error = [], str(error)

    def _read_boxes(self):
        """Return every box on the default branch, then on the target, then on a closing sprint."""
        config = self.queue.config(self.snapshot) or {}
        branches = [self.queue.default_branch(), config.get("target")]
        closing = config.get("closing")
        if closing and self.queue.has_branch(closing):
            branches.append(closing)
        boxes = []
        for branch in dict.fromkeys(filter(None, branches)):
            commit = self.queue.fetch_branch(branch)
            for file in _FILES:
                boxes += [Box(task, branch, file)
                          for task in parse_tasks(self.queue.read_file(commit, file) or "")]
        return boxes

    def id_of(self, box):
        """Return the ID of a box, from its comment or else from the only record matching it."""
        task = box.task
        if task.id:
            return task.id
        try:
            claim = self.snapshot.find(task.heading, task.text)
        except NotAvailable:
            return None
        return claim.task if claim and (box.branch, claim.task) not in self._tagged else None

    def merged(self, task_id):
        """Return the Result that delivered a task, or None. The latest attempt's comes first."""
        claim = self.snapshot.claims.get(task_id)
        merged = [pull for pull in self.results if pull.state == "merged"]
        own = [pull for pull in merged if claim and delivers(pull, claim)]
        others = [pull for pull in merged if pull.branch.startswith(f"workq/{task_id}/")]
        return max(own or others, key=lambda pull: pull.merged_at, default=None)

    def heading(self, task_id, box):
        """Return the headings a task was under in TASKS.md, or an empty list if unknown.

        Those above a box in COMPLETED.md belong to that file, so its record says instead.
        """
        if box and box.file != _COMPLETED:
            return box.task.heading
        claim = self.snapshot.claims.get(task_id)
        if not claim and task_id:
            versions = self.queue.history(self.snapshot, task_id)
            claim = next((claim for _, claim in reversed(versions) if claim), None)
        return list(claim.heading) if claim else []

    def finished(self, task_id, box):
        claim = self.snapshot.claims.get(task_id)
        source = box.task if box else claim
        done = Finished(task_id, self.heading(task_id, box), source.text if source else "", box)
        if not task_id:
            return done
        pull = self.merged(task_id)
        version_claim = None
        if pull:
            done.pr, done.merged_at = pull.number, pull.merged_at
            if claim and delivers(pull, claim):
                done.worker, version_claim = claim.worker, claim
            else:
                owner = next((attempt.claim for attempt in self.attempts(task_id)[0]
                              if attempt.claim and attempt.pull == pull), None)
                done.worker = owner.worker if owner else None
                version_claim = owner
        elif self.github_error:
            facts = _completed_facts(box, task_id)
            if facts:
                done.pr, done.merged_at, done.worker = facts
            elif claim and claim.state == "submitted":
                done.pr, done.worker = claim.pr, claim.worker  # most likely, as its box is checked
                version_claim = claim
        done.version = versioning.reported_version(version_claim)
        done.version_claimed = bool(version_claim and version_claim.state == "claimed")
        return done

    def attempts(self, task_id):
        """Return each Attempt at a task, oldest first, and how many versions cannot be read."""
        attempts, unreadable = {}, 0
        for time, claim in self.queue.history(self.snapshot, task_id):
            if claim is None:
                unreadable += 1
                continue
            if claim.attempt not in attempts:
                for earlier in attempts.values():
                    earlier.replaced |= earlier.claim.state == "claimed"
                attempts[claim.attempt] = Attempt(claim.attempt, claim.branch, claimed_at=time)
            attempt = attempts[claim.attempt]
            # A request for changes, for example, is later than when it was submitted.
            if (attempt.claim is None or claim.state == "claimed"
                    or claim.state != attempt.claim.state):
                attempt.changed_at = time
            attempt.claim = claim
        found = list(attempts.values())
        for pull in sorted(self.results, key=lambda pull: pull.number):
            owner = next((attempt for attempt in found
                          if attempt.claim and delivers(pull, attempt.claim)), None)
            if owner:
                owner.pull = pull
            elif pull.branch.startswith(f"workq/{task_id}/"):
                found.append(Attempt(pull.branch.split("/", 2)[2], pull.branch, pull=pull))
        return found, unreadable


def _completed_facts(box, task_id):
    """Return a finished task's PR, merge date and worker from its COMPLETED.md heading."""
    if not box or box.file != _COMPLETED:
        return None
    for heading in reversed(box.task.heading):
        match = _COMPLETED_TITLE.fullmatch(heading)
        if not match or match.group(1) != task_id:
            continue
        try:
            date = datetime.strptime(match.group(3), "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
        return int(match.group(2)), date, match.group(4)
    return None


def delivers(pull, claim):
    """Whether `pull` is the pull request of the attempt in `claim`."""
    return pull.number == claim.pr if claim.pr is not None else pull.branch == claim.branch


def _box_data(box):
    return box and {"branch": box.branch, "file": box.file, "line": box.task.line,
                    "checked": box.task.checked}


def _time(value):
    return value and value.strftime(TIME_FORMAT)
