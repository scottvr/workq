"""Say who is in the queue: what each of them did last, and the tasks that each worker holds.

All of it comes from the history of `work-queue`, the boxes and GitHub, so nothing is known of a
worker that only waits. Worker IDs are in the claim records. Some changes are not made by the worker
that the record names, such as a request for changes. Those, and changes of the config file, count
for whoever wrote the commit, and the queue has no worker ID for them.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from workq.claims import TIME_FORMAT, Claim
from workq.github import GitHubError
from workq.showing import Look, delivers

RECENT = timedelta(hours=24)

WORKING = "working"
IN_REVIEW = "awaiting review"
CHANGES_REQUESTED = "changes requested"

# The address that GitHub gives to people who keep theirs private.
_PRIVATE_EMAIL = re.compile(r"(?:\d+\+)?([A-Za-z0-9-]+(?:\[bot\])?)@users\.noreply\.github\.com")


@dataclass(frozen=True)
class Act:
    """One change of the queue."""

    kind: str  # the event, such as "claimed"; "changed" if only the message says what it was
    time: datetime
    commit: str
    message: str
    task: str | None = None
    pr: int | None = None

    def to_data(self):
        return {"event": self.kind, "at": _time(self.time), "task": self.task, "pr": self.pr,
                "message": self.message}


@dataclass
class Held:
    """A task that a worker holds."""

    state: str
    claim: Claim
    expired: bool = False  # the lease of a running attempt has run out
    closed: bool = False  # its pull request was closed without merging

    def to_data(self):
        claim = self.claim
        asked = self.state == CHANGES_REQUESTED
        return {"state": self.state, "task": claim.task, "heading": list(claim.heading),
                "text": claim.text, "attempt": claim.attempt, "target": claim.target,
                "pr": claim.pr, "expires_at": _time(claim.expires_at), "expired": self.expired,
                "pr_closed": self.closed,
                "changes_requested": claim.revise.reason if asked else None}


@dataclass
class Person:
    worker: str | None  # None for somebody who changed the queue, but not as a worker
    name: str  # as the Git of whoever made the last change is set up
    email: str
    last: Act
    pr: int | None = None  # the latest one that the worker submitted
    login: str | None = None  # on GitHub, None if unknown
    holds: list[Held] = field(default_factory=list)

    def to_data(self):
        return {"worker": self.worker, "login": self.login, "name": self.name,
                "last": self.last.to_data(), "holds": [held.to_data() for held in self.holds]}


@dataclass
class Who:
    checked_at: datetime
    since: datetime
    people: list[Person] = field(default_factory=list)  # latest first unless reversed
    github_error: str | None = None  # why pull requests and logins could not be checked

    def to_data(self):
        """Return the same facts as plain JSON values."""
        return {"checked_at": _time(self.checked_at), "since": _time(self.since),
                "people": [person.to_data() for person in self.people],
                "github_error": self.github_error}


def who_is_here(queue, pulls, *, recent=RECENT, reverse=False, now=None):
    """Return Who changed the queue within `recent`, and any worker that still holds a task.

    This changes no branch, record or pull request.
    """
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    look = Look(queue, pulls)
    found = Who(now, now - recent, github_error=look.github_error)
    people = _people(queue.changes(look.snapshot))
    for held in _held(look, now):
        person = people.get((held.claim.worker, None))
        if person:  # there is none if nobody can read how the record came about
            person.holds.append(held)
    present = [person for person in people.values()
               if person.holds or person.last.time >= found.since]
    if found.github_error is None:
        try:
            _find_logins(present, pulls)
        except GitHubError as error:
            found.github_error = str(error)
    for person in present:
        private = _PRIVATE_EMAIL.fullmatch(person.email)
        if person.login is None and private:
            person.login = private.group(1)
    found.people = sorted(_joined(present), key=lambda person: person.last.time,
                          reverse=not reverse)
    return found


def _people(changes):
    """Return each Person by worker ID or, without one, by email address."""
    people, records, claimed_by = {}, {}, {}
    for change in changes:
        claim = change.claim
        if claim is None:
            if change.path.endswith(".json") and "/claims/" in change.path:
                continue  # a record that cannot be read does not say whose change it was
            if any(change.commit == person.last.commit for person in people.values()):
                continue  # a claim that ends a hold changes both files
            kind, own = "changed", False
        else:
            kind, own = _kind(records.get(claim.task), claim)
            if kind == "claimed":
                claimed_by[claim.attempt] = change.email
            elif kind in ("paused", "released"):
                # A maintainer can do this to a running attempt too, and the record does not tell.
                own = own and claimed_by.get(claim.attempt, change.email) == change.email
            records[claim.task] = claim
        act = Act(kind, change.time, change.commit, change.subject, claim and claim.task,
                  claim and claim.pr)
        key = (claim.worker, None) if own else (None, change.email.lower())
        person = people.setdefault(key, Person(key[0], change.name, change.email, act))
        person.name, person.email, person.last = change.name, change.email, act
        if own and kind == "submitted":
            person.pr = claim.pr
    return people


def _kind(before, claim):
    """Return what a change of a record was, and whether the worker named in it can have made it."""
    if before is None or before.attempt != claim.attempt:
        return claim.state, True
    if claim.state == before.state == "claimed":
        return "renewed", True
    if claim.state == "submitted" and before.state == "claimed":
        return "submitted", True
    if claim.state == before.state == "submitted" and claim.revise != before.revise:
        answered = claim.revise is not None and claim.revise.answered
        return ("answered", True) if answered else ("changes-requested", False)
    if claim.state in ("paused", "released") and claim.state != before.state:
        if before.state == "submitted":
            return ("handed-over" if claim.handed_over else "rejected"), False
        return claim.state, before.state == "claimed"
    return "changed", False


def _held(look, now):
    """Return what every worker holds, running attempts first."""
    finished = {look.id_of(box) for box in look.boxes if box.task.checked}
    running, submitted = [], []
    for task, claim in sorted(look.snapshot.claims.items()):
        states = {pull.state for pull in look.results if delivers(pull, claim)}
        if "merged" in states:
            continue
        if claim.state == "claimed":
            running.append(Held(WORKING, claim, expired=claim.expired(now)))
        elif claim.state == "submitted" and task not in finished:
            asked = claim.revise is not None and not claim.revise.answered
            submitted.append(Held(CHANGES_REQUESTED if asked else IN_REVIEW, claim,
                                  closed="closed" in states))
    return running + submitted


def _find_logins(people, pulls):
    """Ask GitHub, which checked who opened a pull request but not who wrote a commit."""
    if not people:
        return
    commits, numbers = pulls.logins([person.last.commit for person in people],
                                    [person.pr for person in people if person.pr])
    for person in people:
        person.login = numbers.get(person.pr) or commits.get(person.last.commit)


def _joined(people):
    """Leave out all but the latest of several people without a worker ID who share a login."""
    latest = {}
    for person in people:
        key = (person.worker, None if person.worker else person.login or person.email.lower())
        if key not in latest or person.last.time >= latest[key].last.time:
            latest[key] = person
    return list(latest.values())


def _time(value):
    return value and value.strftime(TIME_FORMAT)
