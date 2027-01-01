"""Read and change claim records on the `work-queue` branch.

The record format and the rules are in `docs/CLAIMS.md`. This module enforces what can be decided
from the records alone. The caller chooses the task and checks for pull requests, as
`workq/choosing.py` does.

Every change is one commit pushed without force. Nothing here retries a rejected push: the caller
loads the queue again and decides again. Changes are built from Git objects, so the clone's working
tree, index and branches are never touched.
"""
import json
import os
import re
import secrets
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timedelta, timezone

from workq.access import push_error

# A repo's standing orders, on its default branch. `workq/standing.py` says what they are.
ORDERS = ".workq/templates/standing-orders.md"
CLAIMS_DIR = ".workq/claims"
CONFIG = ".workq/config.json"
DEFAULT_LEASE = timedelta(minutes=60)
DEFAULT_DEADLINE = timedelta(hours=4)
STATES = ("claimed", "submitted", "paused", "released")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# After a push is refused in a way a simultaneous push can cause, look again this many times,
# this far apart, before deciding the refusal was not a lost race.
PUSH_RETRY_LOOKS = 5
PUSH_RETRY_SECONDS = 1

# Passed instead of an attempt ID by the maintainer, who may change any record.
MAINTAINER = object()

# These only save later fetches from downloading everything again. Other commands in the clone move
# them too, so what a fetch found is never read from them.
_FETCHED_REF = "refs/workq/work-queue"
_TARGET_REF = "refs/workq/target"
_TASK_ID = re.compile(r"wq-[0-9a-f]{8}")
_COMMIT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class ClaimsError(Exception):
    """A record could not be read or changed."""


class GitError(ClaimsError):
    """A Git command failed for a reason other than a lost race."""


class PushRefused(GitError):
    """The remote can be reached but did not take the push, for a reason other than a lost race."""


class LostRace(ClaimsError):
    """Somebody else changed the queue first. Load it again and decide again.

    When a new claim loses a race, `task`, `task_id` and `same_task` say which task was lost and
    whether it is being tried again. `choose_another` is false when the worker named that task and
    will not fall back to a different one.
    """

    task = None
    task_id = None
    same_task = None
    choose_another = True


class NotAvailable(ClaimsError):
    """The task cannot be claimed in its current state."""


class NotOwner(ClaimsError):
    """The attempt no longer holds the task. Change nothing and stop work on it."""


class DeadlinePassed(ClaimsError):
    """The attempt can no longer renew. It may submit, pause or release while it holds the task."""


@dataclass(frozen=True)
class Revision:
    """A request for changes to a submitted attempt's pull request."""

    id: str
    reason: str
    requested_at: datetime
    answered: bool
    unknown: dict = field(default_factory=dict, hash=False)

    def to_data(self):
        data = {"id": self.id, "reason": self.reason,
                "requested_at": self.requested_at.strftime(TIME_FORMAT),
                "answered": self.answered}
        data.update(self.unknown)
        return data


@dataclass(frozen=True)
class Handover:
    """The attempt whose work a task's next attempts continue."""

    attempt: str
    worker: str
    pr: int
    reason: str
    by: str  # the lead's login
    changes: str | None = None  # the request for changes that was open, if any
    taken_over: bool = False  # the next worker took it, and no lead handed it over
    unknown: dict = field(default_factory=dict, hash=False)

    def to_data(self):
        data = {"attempt": self.attempt, "worker": self.worker, "pr": self.pr,
                "reason": self.reason, "by": self.by, "changes": self.changes}
        if self.taken_over:
            data["taken_over"] = True
        data.update(self.unknown)
        return data

    @classmethod
    def from_data(cls, data):
        if not isinstance(data, dict):
            raise ValueError("continues must be an object")
        names = ("attempt", "worker", "pr", "reason", "by", "changes")
        values = {name: data.get(name) for name in names}
        if (not all(isinstance(values[name], str) for name in ("attempt", "worker", "reason", "by"))
                or type(values["pr"]) is not int
                or not isinstance(values["changes"], str | None)):
            raise ValueError("continues has missing fields or fields of the wrong type")
        taken = data.get("taken_over", False)
        if type(taken) is not bool:
            raise ValueError("continues.taken_over must be true or false")
        return cls(**values, taken_over=taken,
                   unknown={key: value for key, value in data.items()
                            if key not in (*names, "taken_over")})


@dataclass(frozen=True)
class Claim:
    """One record, with its fields in the order they are written."""

    task: str
    state: str
    heading: tuple
    text: str
    base: str
    worker: str
    attempt: str
    branch: str
    expires_at: datetime
    deadline: datetime | None = None  # every new claim has one
    pr: int | None = None
    reason: str | None = None
    target: str | None = None  # every new claim has one
    worker_version: str | None = None  # the workq version reported by the worker
    version_attempt: str | None = None  # the attempt that version belongs to
    revise: Revision | None = None  # the latest request for changes, if any
    continues: Handover | None = None  # set when a lead handed the task over
    unknown: dict = field(default_factory=dict, hash=False)  # fields this version does not know

    @property
    def handed_over(self):
        """Whether this is the version that handed this very attempt over."""
        return (self.state == "released" and self.continues is not None
                and self.continues.attempt == self.attempt)

    def expired(self, now=None):
        """Whether the lease has run out. Only a `claimed` record has a lease that matters."""
        return _utc(now) >= self.expires_at

    def to_json(self):
        data = {name: getattr(self, name) for name in _FIELDS}
        data["heading"] = list(self.heading)
        data["expires_at"] = self.expires_at.strftime(TIME_FORMAT)
        if self.deadline is not None:
            data["deadline"] = self.deadline.strftime(TIME_FORMAT)
        if self.revise is not None:
            data["revise"] = self.revise.to_data()
        if self.continues is not None:
            data["continues"] = self.continues.to_data()
        for name in _ADDED:
            if data[name] is None:
                del data[name]
        data.update(self.unknown)
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"

    @classmethod
    def from_json(cls, text):
        """Parse a record, raising ValueError if it does not follow the documented format.

        A record that lacks a field in `_ADDED` is still read, so that a queue with an incomplete
        record keeps working. Only `revise` is meant to be left out. Fields
        this version does not know are kept in `unknown`.
        """
        data = json.loads(text)
        required = [name for name in _FIELDS if name not in _ADDED]
        if not isinstance(data, dict) or not data.keys() >= set(required):
            raise ValueError(f"expected an object with the fields {', '.join(required)}")
        unknown = {name: value for name, value in data.items() if name not in _FIELDS}
        data = {name: data.get(name) for name in _FIELDS}
        if data["state"] not in STATES:
            raise ValueError(f"unknown state {data['state']!r}")
        heading = data["heading"]
        if not isinstance(heading, list) or not all(isinstance(part, str) for part in heading):
            raise ValueError("heading must be a list of strings")
        for name in ("task", "text", "base", "worker", "attempt", "branch", "expires_at"):
            if not isinstance(data[name], str):
                raise ValueError(f"{name} must be a string")
        for name in _ADDED:
            if name in ("revise", "continues"):
                continue
            if not isinstance(data[name], str | None):
                raise ValueError(f"{name} must be a string")
        revision_data = data.pop("revise", None)
        revise = None
        if revision_data is not None:
            if not isinstance(revision_data, dict):
                raise ValueError("revise must be an object")
            try:
                revision_id = revision_data["id"]
                reason = revision_data["reason"]
                requested_at = revision_data["requested_at"]
                answered = revision_data["answered"]
                unknown_revision = {key: value for key, value in revision_data.items()
                                    if key not in ("id", "reason", "requested_at", "answered")}
                revise = Revision(
                    revision_id, reason, _parse_time(requested_at), answered, unknown_revision)
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"bad revise request: {error}") from error
            if (not isinstance(revise.id, str) or not isinstance(revise.reason, str)
                    or not isinstance(revise.answered, bool)):
                raise ValueError("revise has fields of the wrong type")
        if data["continues"] is not None:
            data["continues"] = Handover.from_data(data["continues"])
        deadline = None if data["deadline"] is None else _parse_time(data["deadline"])
        return cls(**{**data, "heading": tuple(heading), "deadline": deadline,
                      "revise": revise, "expires_at": _parse_time(data["expires_at"]),
                      "unknown": unknown})


_FIELDS = tuple(field.name for field in fields(Claim) if field.name != "unknown")
_ADDED = ("deadline", "target", "worker_version", "version_attempt", "revise",
          "continues")  # may be None


@dataclass(frozen=True)
class Snapshot:
    """Every record as of one commit on the queue branch, keyed by task ID."""

    tip: str
    claims: dict

    def find(self, heading, text, task=None):
        """Return a box's record, or None. `task` is the ID in the box's comment, if any."""
        if task is not None:
            return self.claims.get(task)
        locator = (tuple(heading), text)
        matches = [claim for claim in self.claims.values()
                   if (claim.heading, claim.text) == locator]
        if len(matches) > 1:
            ids = ", ".join(claim.task for claim in matches)
            raise NotAvailable(f"several records match this untagged task: {ids}")
        return matches[0] if matches else None

    def held(self, task, attempt):
        """Return the record of `task` if `attempt` holds it. Raises NotOwner otherwise."""
        claim = self.claims.get(task)
        if claim is None:
            raise NotOwner(f"{task} has no claim record")
        if attempt is not MAINTAINER:
            if claim.attempt != attempt:
                raise NotOwner(f"{task} belongs to {claim.attempt} ({claim.worker}), not {attempt}")
            if claim.state != "claimed":
                raise NotOwner(f"{task} is {claim.state}, so {attempt} no longer holds it")
        return claim


@dataclass(frozen=True)
class Change:
    """What one commit on the queue branch did to one file."""

    commit: str
    time: datetime  # by the clock of whoever wrote it
    name: str  # of the commit's author, as their Git is set up
    email: str
    subject: str
    path: str
    claim: Claim | None  # the record it wrote, or None for the config file or an unreadable one


def parse_record(path, content):
    """Read the claim record at `path` from its bytes, or raise ClaimsError naming the path."""
    try:
        claim = Claim.from_json(content.decode())
        if path != _path(claim.task):
            raise ValueError(f"it is the record of {claim.task}")
    except ValueError as error:
        raise ClaimsError(f"bad claim record {path}: {error}") from error
    return claim


def claim_record(snapshot, heading, text, base, worker, *, task=None, lease=DEFAULT_LEASE,
                 deadline=DEFAULT_DEADLINE, take_expired=False, target=None, now=None,
                 worker_version=None, takeover=None):
    """Return the record for a new claim on `snapshot`, or raise why it cannot be taken."""
    now = _utc(now)
    if task is not None and not _TASK_ID.fullmatch(task):
        raise ValueError(f"not a task ID: {task!r}")
    if not _COMMIT_ID.fullmatch(base):
        raise ValueError(f"not a full commit SHA: {base!r}")
    held = snapshot.find(heading, text, task)
    if held is not None:
        # A submitted attempt is replaced only by taking over the request it left unanswered.
        taken = (takeover is not None and held.state == "submitted"
                 and (held.attempt, held.pr) == (takeover.attempt, takeover.pr)
                 and held.revise is not None and not held.revise.answered
                 and held.revise.reason == takeover.changes)
        if held.state == "paused" or held.state == "submitted" and not taken:
            raise NotAvailable(f"{held.task} is {held.state}")
        if held.state == "claimed" and not held.expired(now):
            raise NotAvailable(f"{held.task} is claimed by {held.worker}")
        if held.state == "claimed" and not take_expired:
            raise NotAvailable(f"{held.task} has an expired claim by {held.worker}; "
                               "check it for an open pull request before taking it")
        task = held.task
    elif takeover is not None:
        raise NotAvailable(f"there is no record to take over from {takeover.attempt}")
    elif task is None:
        task = _new_id("wq")
        while task in snapshot.claims:
            task = _new_id("wq")
    attempt = _new_id("at")
    return Claim(task=task, state="claimed", heading=tuple(heading), text=text, base=base,
                 worker=worker, attempt=attempt, branch=f"workq/{task}/{attempt}",
                 expires_at=now + min(lease, deadline), deadline=now + deadline, target=target,
                 worker_version=worker_version,
                 version_attempt=attempt if worker_version is not None else None,
                 continues=takeover or (held.continues if held is not None else None),
                 unknown=held.unknown if held is not None else {})


def renewal(snapshot, task, attempt, *, lease=DEFAULT_LEASE, now=None, worker_version=None):
    """Return the record after renewing `task`, or raise why it cannot be renewed."""
    now = _utc(now)
    claim = snapshot.held(task, attempt)
    expires_at = now + lease
    if claim.deadline is not None:
        if now >= claim.deadline:
            raise DeadlinePassed(f"{attempt} had until {claim.deadline.strftime(TIME_FORMAT)} "
                                 f"to finish {task}")
        expires_at = min(expires_at, claim.deadline)
    changes = {"expires_at": expires_at}
    if worker_version is not None:
        changes.update(worker_version=worker_version, version_attempt=claim.attempt)
    return replace(claim, **changes)


def submission(snapshot, task, attempt, pr, *, worker_version=None):
    """Return the record after submitting `task` as PR `pr`, or raise why it cannot be."""
    if type(pr) is not int or pr < 1:
        raise ValueError(f"not a pull request number: {pr!r}")
    claim = snapshot.held(task, attempt)
    changes = {"state": "submitted", "pr": pr, "reason": None}
    if worker_version is not None:
        changes.update(worker_version=worker_version, version_attempt=claim.attempt)
    return replace(claim, **changes)


def revision_request(snapshot, pr, reason, *, now=None):
    """Return the record after asking for changes to submitted PR `pr`, or raise why not."""
    if not isinstance(reason, str) or not reason.strip():
        raise ClaimsError("a reason is required")
    matches = [claim for claim in snapshot.claims.values() if claim.pr == pr]
    if not matches:
        raise ClaimsError(f"no claim record names PR {pr}")
    if len(matches) > 1:
        tasks = ", ".join(sorted(claim.task for claim in matches))
        raise ClaimsError(f"several claim records name PR {pr}: {tasks}")
    claim = matches[0]
    if claim.state != "submitted":
        raise ClaimsError(f"PR {pr} belongs to {claim.task}, which is {claim.state}, not submitted")
    current = claim.revise
    if current is not None and not current.answered:
        if _asked(current.reason, reason):
            return claim
        reason = f"{current.reason}\n\n{reason}"
    revision = Revision(_new_id("rv"), reason, _utc(now), False)
    return replace(claim, revise=revision)


def _asked(pending, reason):
    """Whether `reason` is already one of the requests in `pending`."""
    return (pending == reason or pending.endswith("\n\n" + reason)
            or ("\n\n" + reason + "\n\n") in pending)


def answering_revision(snapshot, task, attempt, pr, *, revision_id=None, worker_version=None):
    """Return the record after answering the revision request on submitted PR `pr`."""
    claim = snapshot.claims.get(task)
    if claim is None or (claim.attempt, claim.state, claim.pr) != (attempt, "submitted", pr):
        raise NotOwner(f"{task} is no longer submitted as PR {pr} by {attempt}; "
                       "its record was not changed")
    if claim.revise is None or claim.revise.answered:
        return claim
    if revision_id is not None and claim.revise.id != revision_id:
        return claim  # a newer request replaced the one that submit started with
    changes = {"revise": replace(claim.revise, answered=True)}
    if worker_version is not None:
        changes.update(worker_version=worker_version, version_attempt=claim.attempt)
    return replace(claim, **changes)


def stopped_record(claim, state, reason, *, worker_version=None):
    """Return `claim` after pausing or releasing it."""
    if state not in ("paused", "released"):
        raise ValueError(f"unknown stop state {state!r}")
    changes = {"state": state, "reason": reason}
    if worker_version is not None:
        changes.update(worker_version=worker_version, version_attempt=claim.attempt)
    return replace(claim, **changes)


def stopping(snapshot, task, attempt, state, reason, *, worker_version=None):
    """Return the record after pausing or releasing `task`, or raise why it cannot be."""
    return stopped_record(snapshot.held(task, attempt), state, reason,
                          worker_version=worker_version)


def rejection(snapshot, task, attempt, pr, reason, *, pause=False):
    """Return the record after rejecting submitted PR `pr`, or raise why it cannot be."""
    claim = snapshot.claims.get(task)
    if claim is None or (claim.attempt, claim.state, claim.pr) != (attempt, "submitted", pr):
        raise NotOwner(f"{task} is no longer submitted as PR {pr} by {attempt}; "
                       "its record was not changed")
    # Rejected work is not for the next attempt to continue.
    return stopped_record(replace(claim, continues=None), "paused" if pause else "released",
                          reason)


class Queue:
    """The queue branch of `remote`, reached through the local clone at `repo`."""

    def __init__(self, repo, remote="origin", branch="work-queue"):
        self.repo = os.fspath(repo)
        self.remote = remote
        self.branch = branch
        self._default_branch = None
        self._file_cache = {}
        self._branch_cache = {}
        self._prefetch = None

    def check_clone(self):
        """Raise GitError unless this is a clone with the remote. Nothing is fetched."""
        self._git("remote", "get-url", self.remote)

    def load(self):
        """Fetch the queue branch and return its records."""
        self._branch_cache = {}
        self._prefetch = None
        self._file_cache = {}
        listed = self._run("ls-remote", "--symref", self.remote, "HEAD",
                           f"refs/heads/{self.branch}")
        if listed.returncode != 0:
            raise GitError(f"git fetch failed: {_text(listed.stderr)}")
        listing = listed.stdout.decode()
        default_name = default_sha = None
        for line in listing.splitlines():
            if line.startswith("ref: refs/heads/") and line.endswith("\tHEAD"):
                default_name = line[len("ref: refs/heads/"):-len("\tHEAD")]
                continue
            parts = line.split("\t")
            if len(parts) == 2:
                sha, ref = parts
                if ref == "HEAD":
                    default_sha = sha
        if default_name:
            self._default_branch = default_name
        prefetch = bool(default_name and default_sha and default_name != self.branch)
        own = f"refs/workq/fetch/{uuid.uuid4().hex}"
        own_default = f"refs/workq/fetch/{uuid.uuid4().hex}" if prefetch else None
        specs = [f"+refs/heads/{self.branch}:{own}"]
        if own_default:
            specs.append(f"+refs/heads/{default_name}:{own_default}")

        def fetch(*refspecs):
            return self._run("fetch", "--quiet", "--no-tags", "--no-write-fetch-head",
                             "--refmap=", self.remote, *refspecs)

        result = fetch(*specs)
        if result.returncode != 0 and prefetch:
            # The default branch may have vanished between the listing and the fetch.
            self._update_refs([("delete", own_default)])
            prefetch, own_default = False, None
            result = fetch(specs[0])
        if result.returncode != 0:
            self._update_refs([("delete", own), *([("delete", own_default)]
                                                   if own_default else [])])
            raise GitError(f"git fetch failed: {_text(result.stderr)}")
        names = [own, *([own_default] if own_default else []), _FETCHED_REF]
        refs = self._git("for-each-ref", "--format=%(refname) %(objectname)", *names)
        found = dict(line.split() for line in refs.splitlines())
        tip = found.get(own)
        if tip is None:
            self._update_refs([("delete", own), *([("delete", own_default)]
                                                   if own_default else [])])
            raise GitError(f"git fetch failed: {self.remote} did not fetch refs/heads/{self.branch}")
        prefetch_sha = found.get(own_default) if own_default else None
        if prefetch_sha is None:
            prefetch = False
        else:
            self._prefetch = (default_name, prefetch_sha)
        if found.get(_FETCHED_REF) != tip:
            self._update_refs([("update", _FETCHED_REF, tip)])
        deletes = [("delete", own)]
        if own_default:
            deletes.append(("delete", own_default))
        self._update_refs(deletes)

        listing = self._git("ls-tree", "-r", "-z", "--full-tree", tip, ".workq/")
        entries = []
        for entry in listing.split("\0"):
            if not entry:
                continue
            info, tab, path = entry.partition("\t")
            if not tab:
                continue
            if path == CONFIG or (path.startswith(CLAIMS_DIR + "/") and path.endswith(".json")):
                entries.append((path, info.split()[2]))
        blobs = [blob for _, blob in entries]
        # What claiming reads from the default branch, so that one Git call reads it all.
        wanted = ("TASKS.md", "COMPLETED.md", ORDERS) if prefetch else ()
        prefetch_names = [f"{prefetch_sha}:{path}" for path in wanted]
        contents = self._blobs_optional(blobs + prefetch_names)
        config_text = None
        claims = {}
        for (path, _), content in zip(entries, contents[:len(blobs)]):
            if content is None:
                continue
            if path == CONFIG:
                config_text = content
            else:
                claim = parse_record(path, content)
                claims[claim.task] = claim
        self._file_cache[(tip, CONFIG)] = config_text
        if prefetch:
            for path, content in zip(wanted, contents[len(blobs):]):
                self._file_cache[(prefetch_sha, path)] = content
        return Snapshot(tip, claims)

    def target(self, snapshot):
        """Return the branch that takes new work as of `snapshot`, or None if none is offered."""
        config = self.config(snapshot)
        return self.default_branch() if config is None else config["target"]

    def config(self, snapshot):
        """Return the contents of the config file as of `snapshot`, or None if there is none."""
        content = self.read_file(snapshot.tip, CONFIG)
        if content is None:
            return None
        try:
            config = json.loads(content)
            if not isinstance(config, dict) or "target" not in config:
                raise ValueError('expected an object with a "target"')
            for name in ("target", "closing"):
                value = config.get(name)
                if value is not None and not (isinstance(value, str) and self._is_branch(value)):
                    raise ValueError(f"not a branch name: {value!r}")
        except ValueError as error:
            raise ClaimsError(f"bad {CONFIG} on {self.branch}: {error}") from error
        return config

    def write_config(self, snapshot, config, message):
        """Replace the config file. Raises LostRace if the queue has changed since `snapshot`."""
        content = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
        self._push(snapshot, self._commit(snapshot.tip, CONFIG, content, message), CONFIG)

    def default_branch(self):
        """Ask the remote for its default branch. The clone's own idea of it can be out of date."""
        if self._default_branch is not None:
            return self._default_branch
        for line in self._git("ls-remote", "--symref", self.remote, "HEAD").splitlines():
            if line.startswith("ref: refs/heads/"):
                return line.split("\t")[0].removeprefix("ref: refs/heads/")
        raise ClaimsError(f"{self.remote} does not say what its default branch is")

    def has_head(self):
        """Whether the remote's HEAD leads to a commit."""
        return bool(self._git("ls-remote", self.remote, "HEAD").strip())

    def read_branch(self, branch, path="TASKS.md"):
        """Fetch `branch` and return its latest commit and the text of the file at `path`."""
        commit = self.fetch_branch(branch)
        text = self.read_file(commit, path)
        if text is None:
            raise GitError(f"branch {branch} has no {path}")
        return commit, text

    def read_file(self, commit, path):
        """Return the text of the file at `path` in `commit`, or None if there is none."""
        key = (commit, path)
        if key not in self._file_cache:
            value = self._blobs_optional([f"{commit}:{path}"])[0]
            if value is None:
                check = self._run("ls-tree", "--full-tree", commit, path)
                if check.returncode != 0:
                    raise GitError(f"git ls-tree failed: {_text(check.stderr)}")
            self._file_cache[key] = value
        value = self._file_cache[key]
        return None if value is None else value.decode()

    def has_path(self, commit, path):
        """Whether `commit` has a file or folder at `path`."""
        return self._run("cat-file", "-e", f"{commit}:{path}").returncode == 0

    def read_files(self, pairs):
        """Return the text at each (commit, path) pair, in one Git call, None if missing."""
        missing_keys = []
        for commit, path in pairs:
            key = (commit, path)
            if key not in self._file_cache and key not in missing_keys:
                missing_keys.append(key)
        if missing_keys:
            values = self._blobs_optional([f"{commit}:{path}" for commit, path in missing_keys])
            for key, value in zip(missing_keys, values):
                self._file_cache[key] = value
        result = []
        for commit, path in pairs:
            value = self._file_cache[(commit, path)]
            if value is None:
                result.append(None)
            else:
                try:
                    result.append(value.decode())
                except UnicodeDecodeError:
                    result.append(None)
        return result

    def fetch_branch(self, branch, *, fresh=False):
        """Fetch `branch` and return its latest commit."""
        if not fresh and branch in self._branch_cache:
            return self._branch_cache[branch]
        if not fresh and self._prefetch is not None and branch == self._prefetch[0]:
            commit = self._prefetch[1]
            self._prefetch = None
            self._update_refs([("update", _TARGET_REF, commit)])
        else:
            commit = self._fetch(branch, _TARGET_REF)
        self._branch_cache[branch] = commit
        return commit

    def push_branch(self, commit, branch):
        """Create `branch` at `commit`, or move it forward to it."""
        pushed = self._run("push", "--quiet", self.remote, f"{commit}:refs/heads/{branch}")
        # As in _push, the branch says what happened, not the error.
        if pushed.returncode != 0 and not (self.has_branch(branch)
                                           and self.fetch_branch(branch, fresh=True) == commit):
            raise GitError(push_error(self.repo, self.remote, _text(pushed.stderr)))

    def has_branch(self, branch):
        """Whether the remote has `branch` now."""
        return bool(self._git("ls-remote", self.remote, f"refs/heads/{branch}"))

    def earlier_ref(self, claim):
        """Return the ref of the remote that still has the work that `claim` continues, or None.

        That is the attempt's branch or, if it was deleted, where GitHub keeps the commits of its
        pull request.
        """
        handover = claim.continues
        for ref in (f"refs/heads/workq/{claim.task}/{handover.attempt}",
                    f"refs/pull/{handover.pr}/head"):
            if self._git("ls-remote", self.remote, ref):
                return ref
        return None

    def changed_at(self, snapshot, task):
        """Return when the record of `task` last changed, by the clock of whoever changed it."""
        return self._commit_time(snapshot.tip, "--", _path(task))

    def history(self, snapshot, task):
        """Return every version of the record of `task`, oldest first, even if it was deleted.

        Each is a pair of when it was written, by the clock of whoever wrote it, and the Claim, or
        None for the Claim if that version cannot be read.
        """
        return self.histories(snapshot, [task]).get(task, [])

    def histories(self, snapshot, tasks):
        """Return each task's record history, oldest first, in two Git calls for all of them."""
        wanted = {_path(task): task for task in tasks if _TASK_ID.fullmatch(task)}
        if not wanted:
            return {}
        log = self._git("log", "--reverse", "--no-show-signature", "--diff-filter=AM",
                        "--format=__WORKQ__%H %ct", "--name-only", snapshot.tip, "--", *wanted)
        entries = {task: [] for task in wanted.values()}
        current = None
        for line in log.splitlines():
            if line.startswith("__WORKQ__"):
                parts = line[len("__WORKQ__"):].split()
                if len(parts) == 2 and parts[1].isdigit():
                    current = (parts[0], datetime.fromtimestamp(int(parts[1]), timezone.utc))
            elif line and current is not None:
                task = wanted.get(line)
                if task is not None:
                    entries[task].append((current[0], current[1], line))
        names = [f"{commit}:{path}" for task in sorted(entries)
                 for commit, _, path in entries[task]]
        blobs = self._blobs_optional(names)
        result = {task: [] for task in entries}
        position = 0
        for task in sorted(entries):
            for _, time, _ in entries[task]:
                content = blobs[position]
                position += 1
                try:
                    claim = Claim.from_json(content.decode()) if content is not None else None
                except ValueError:
                    claim = None
                result[task].append((time, claim))
        return result

    def changes(self, snapshot):
        """Return every Change to a record or the config file, oldest first, in two Git calls."""
        log = self._git("log", "--reverse", "--no-show-signature", "--diff-filter=AM",
                        "--format=__WORKQ__%H%x00%ct%x00%an%x00%ae%x00%s", "--name-only",
                        snapshot.tip, "--", CLAIMS_DIR, CONFIG)
        found, current = [], None
        for line in log.split("\n"):
            if line.startswith("__WORKQ__"):
                commit, seconds, name, email, subject = line[len("__WORKQ__"):].split("\0")
                current = (commit, datetime.fromtimestamp(int(seconds), timezone.utc), name, email,
                           subject)
            elif line:
                found.append((current, line))
        contents = self._blobs([f"{facts[0]}:{path}" for facts, path in found])
        changes = []
        for (facts, path), content in zip(found, contents):
            try:
                claim = None if path == CONFIG else Claim.from_json(content.decode())
            except ValueError:
                claim = None
            changes.append(Change(*facts, path, claim))
        return changes

    def config_history(self, snapshot):
        """Return every version of the config file, oldest first, as `history` does for a record.

        Each is a pair of when it was written and its contents. Unreadable ones are left out.
        """
        versions = []
        for time, content in self._versions(snapshot.tip, CONFIG):
            try:
                config = json.loads(content.decode())
            except ValueError:
                continue
            if isinstance(config, dict):
                versions.append((time, config))
        return versions

    def _versions(self, tip, path):
        """Return the time and bytes of each version of the file at `path`, oldest first."""
        log = self._git("log", "--reverse", "--no-show-signature", "--diff-filter=AM",
                        "--format=%H %ct", tip, "--", path)
        commits = [line.split() for line in log.splitlines()]
        contents = self._blobs([f"{commit}:{path}" for commit, _ in commits])
        return [(datetime.fromtimestamp(int(seconds), timezone.utc), content)
                for (_, seconds), content in zip(commits, contents)]

    def changed_at_many(self, snapshot, tasks):
        """Return when each named task record last changed, in one Git call."""
        wanted = {}
        for task in tasks:
            if isinstance(task, str) and _TASK_ID.fullmatch(task):
                wanted[_path(task)] = task
        if not wanted:
            return {}
        log = self._git("log", "--no-show-signature", "--format=__WORKQ__%ct", "--name-only",
                        snapshot.tip, "--", *wanted)
        result, current = {}, None
        for line in log.splitlines():
            if line.startswith("__WORKQ__"):
                current = datetime.fromtimestamp(int(line[len("__WORKQ__"):]), timezone.utc)
            elif line:
                task = wanted.get(line)
                if task is not None and task not in result:
                    result[task] = current
        return result

    def commit_times(self, commits):
        """Return the commit time of each commit, in one Git call."""
        wanted = list(dict.fromkeys(commit for commit in commits if commit))
        if not wanted:
            return {}
        output = self._git("log", "--no-walk", "--no-show-signature", "--format=%H %ct", *wanted)
        result = {}
        for line in output.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                result[parts[0]] = datetime.fromtimestamp(int(parts[1]), timezone.utc)
        return result

    def results(self, claims):
        """Return the latest commit of each result branch, by attempt.

        An attempt is left out if its branch is not on the
        remote or has nothing beyond the base. The commits are fetched, but no ref is written.
        """
        wanted = {f"refs/heads/{claim.branch}": claim for claim in claims}
        if not wanted:
            return {}
        tips = {}
        for line in self._git("ls-remote", self.remote, "refs/heads/workq/*").splitlines():
            commit, ref = line.split("\t")
            if ref in wanted and commit != wanted[ref].base:
                tips[ref] = commit
        if not tips:
            return {}
        # An empty refmap keeps Git from updating the clone's remote-tracking branches as well.
        self._git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--refmap=",
                  self.remote, *tips)
        return {wanted[ref].attempt: commit for ref, commit in tips.items()}

    def committed_at(self, commit):
        """Return the date of a commit that the clone has."""
        return self._commit_time(commit)

    def claim(self, snapshot, heading, text, base, worker, *, task=None, lease=DEFAULT_LEASE,
              deadline=DEFAULT_DEADLINE, take_expired=False, target=None, now=None,
              change_config=None, worker_version=None, takeover=None):
        """Claim a task as a new attempt, on the strength of what `snapshot` showed.

        `heading`, `text` and `base` are the task's locator. Pass `task` if its box carries an ID.
        `target` is the branch they were read from, where the attempt's pull request will go.
        `lease` and `deadline` are lengths of time from now, and the lease ends by the deadline.
        An expired claim is refused unless `take_expired` is set, because an open pull request
        from an earlier attempt still reserves the task and only the caller can look for one.
        Raises LostRace if the queue has changed since the snapshot. Do no work until this returns.
        """
        claim = claim_record(snapshot, heading, text, base, worker, task=task, lease=lease,
                             deadline=deadline, take_expired=take_expired, target=target, now=now,
                             worker_version=worker_version, takeover=takeover)
        extra = {}
        if change_config is not None:
            config = self.config(snapshot)
            if config is not None:
                updated = change_config(config)
                if updated != config:
                    extra[CONFIG] = json.dumps(updated, indent=2, ensure_ascii=False) + "\n"
        message = f"Claim {claim.task} for {claim.worker} ({claim.attempt})"
        if extra:
            return self._publish(snapshot, claim, message, extra)
        return self._publish(snapshot, claim, message)

    def renew(self, task, attempt, *, lease=DEFAULT_LEASE, now=None, worker_version=None):
        """Extend a lease from now, but not past the attempt's deadline, which never moves.

        An expired lease can be renewed if nobody has retaken the task. Raises DeadlinePassed once
        the deadline is reached. After LostRace, call this again: it checks ownership afresh.
        """
        now = _utc(now)
        snapshot = self.load()
        claim = renewal(snapshot, task, attempt, lease=lease, now=now,
                        worker_version=worker_version)
        return self._publish(snapshot, claim,
                             f"Renew {task} for {claim.worker} ({claim.attempt})")

    def submit(self, task, attempt, pr, *, worker_version=None):
        """Record the pull request that delivers the task, even if the deadline has passed."""
        if type(pr) is not int or pr < 1:
            raise ValueError(f"not a pull request number: {pr!r}")
        snapshot = self.load()
        claim = submission(snapshot, task, attempt, pr, worker_version=worker_version)
        return self._publish(snapshot, claim, f"Submit {task} as PR {pr} ({claim.attempt})")

    def revise(self, pr, reason, *, now=None):
        """Record a request for changes on submitted PR `pr`."""
        snapshot = self.load()
        claim = revision_request(snapshot, pr, reason, now=now)
        return self._publish(snapshot, claim, f"Request changes to PR {pr} ({claim.attempt})")

    def answer_revision(self, task, attempt, pr, *, revision_id=None, worker_version=None):
        """Mark the current revision request of a submitted attempt answered."""
        snapshot = self.load()
        claim = answering_revision(snapshot, task, attempt, pr, revision_id=revision_id,
                                   worker_version=worker_version)
        return self._publish(snapshot, claim,
                             f"Answer changes requested for {task} ({attempt})")

    def pause(self, task, attempt, reason, *, worker_version=None):
        """Stop a task until the maintainer releases it. `attempt` may be MAINTAINER."""
        return self._stop(task, attempt, "paused", reason, worker_version)

    def release(self, task, attempt, reason, *, worker_version=None):
        """Make a task free for anyone. `attempt` may be MAINTAINER."""
        return self._stop(task, attempt, "released", reason, worker_version)

    def hand_over(self, snapshot, claim, config=None):
        """Push the record of a handed over task, with `config` in the same commit if given.

        Raises LostRace if the queue has changed since `snapshot`.
        """
        extra = {}
        if config is not None:
            extra[CONFIG] = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
        return self._publish(snapshot, claim, f"Hand over {claim.task} ({claim.attempt})",
                             extra)

    def withdraw_handover(self, task, attempt, pr, reason, *, pause=False):
        """Turn down the work of PR `pr`, which a released task is still to continue.

        `attempt` is the task's last. Raises NotOwner if the task has moved on, so after LostRace it
        can be called again.
        """
        snapshot = self.load()
        claim = snapshot.claims.get(task)
        if (claim is None or claim.continues is None
                or (claim.attempt, claim.state, claim.continues.pr) != (attempt, "released", pr)):
            raise NotOwner(f"{task} no longer waits to continue PR {pr}; its record was not "
                           "changed")
        claim = stopped_record(replace(claim, continues=None),
                               "paused" if pause else "released", reason)
        return self._publish(snapshot, claim, f"Reject PR {pr} of {claim.task} ({claim.attempt})")

    def reject(self, task, attempt, pr, reason, *, pause=False):
        """Release or pause a task whose submitted result, `pr`, the maintainer turned down.

        Unlike a change by MAINTAINER, this is refused with NotOwner if the task has moved on, so
        after LostRace it can be called again.
        """
        snapshot = self.load()
        claim = rejection(snapshot, task, attempt, pr, reason, pause=pause)
        verb = {"paused": "Pause", "released": "Release"}[claim.state]
        return self._publish(snapshot, claim, f"{verb} {claim.task} ({claim.attempt})")

    def _stop(self, task, attempt, state, reason, worker_version=None):
        if attempt is MAINTAINER:
            worker_version = None
        snapshot = self.load()
        claim = stopping(snapshot, task, attempt, state, reason,
                         worker_version=worker_version)
        verb = {"paused": "Pause", "released": "Release"}[claim.state]
        return self._publish(snapshot, claim, f"{verb} {claim.task} ({claim.attempt})")

    def _publish(self, snapshot, claim, message, extra=None):
        """Push one commit that writes one record on top of the snapshot, or raise."""
        if not extra and snapshot.claims.get(claim.task) == claim:
            return claim
        if extra:
            files = {_path(claim.task): claim.to_json(), **extra}
            commit = self.commit(snapshot.tip, files, message)
        else:
            commit = self._commit(snapshot.tip, _path(claim.task), claim.to_json(), message)
        self._push(snapshot, commit, claim.task)
        return claim

    def _push(self, snapshot, commit, changed):
        """Push a commit made on top of the snapshot, or raise. `changed` names what it changes."""
        # A push can fail after the remote took it, and the wording of a rejection varies by
        # server, so what happened is read from the branch and not from the error.
        pushed = self._run("push", "--quiet", self.remote, f"{commit}:refs/heads/{self.branch}")
        if pushed.returncode != 0:
            tip = self._fetch(self.branch, _FETCHED_REF)
            if self._contains(tip, commit):
                return
            if tip != snapshot.tip:
                raise LostRace(f"the queue changed before {changed} could be updated")
            if _collision_refusal(pushed.stderr):
                for _ in range(PUSH_RETRY_LOOKS):
                    time.sleep(PUSH_RETRY_SECONDS)
                    tip = self._fetch(self.branch, _FETCHED_REF)
                    if self._contains(tip, commit):
                        return
                    if tip != snapshot.tip:
                        raise LostRace(f"the queue changed before {changed} could be updated")
            raise PushRefused(push_error(self.repo, self.remote, _text(pushed.stderr)))

    def _blobs(self, names):
        """Yield the bytes of each named object, in one Git call however many there are."""
        for value in self._blobs_optional(names):
            if value is None:
                raise GitError("git cat-file failed: an object is missing")
            yield value

    def _blobs_optional(self, names):
        """Return the bytes of each named object, or None if missing, in one Git call.

        `cat-file --batch` prints "<name> <type> <size>" and a newline before that many bytes and
        a newline, or "<name> missing" and a newline in every language when an object is absent.
        """
        if not names:
            return []
        batch = self._run("cat-file", "--batch", stdin="".join(f"{name}\n" for name in names))
        if batch.returncode != 0:
            raise GitError(f"git cat-file failed: {_text(batch.stderr)}")
        output = batch.stdout
        values = []
        for _ in names:
            header, _, rest = output.partition(b"\n")
            if header.endswith(b" missing"):
                values.append(None)
                output = rest
                continue
            size = int(header.split()[2])
            values.append(rest[:size])
            output = rest[size + 1:]
        return values

    def _commit(self, parent, path, content, message):
        return self._fast_commit(parent, {path: content}, message)

    def commit(self, start, files, message, parents=None):
        """Make a commit of `start` with `files` changed, a dict of contents by path. Return its ID.

        Its parent is `start` unless others are given. With none, `start` may be a tree. No branch
        is moved.
        """
        with tempfile.TemporaryDirectory(prefix="workq-") as directory:
            env = {"GIT_INDEX_FILE": os.path.join(directory, "index")}
            self._git("read-tree", start, env=env)
            for path, content in files.items():
                blob = self._git("hash-object", "-w", "--stdin", stdin=content).strip()
                self._git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
            tree = self._git("write-tree", env=env).strip()
        parents = [start] if parents is None else parents
        options = [option for parent in parents for option in ("-p", parent)]
        return self._git("commit-tree", tree, *options, stdin=message + "\n").strip()

    def _fast_commit(self, parent, files, message):
        """Make a one-parent commit for a claim record in a single Git call."""
        committer = self._git("var", "GIT_COMMITTER_IDENT").strip()
        author = self._git("var", "GIT_AUTHOR_IDENT").strip()
        ref = f"refs/workq/commit/{uuid.uuid4().hex}"
        body = (message + "\n").encode()
        stream = [f"commit {ref}\nmark :1\nauthor {author}\ncommitter {committer}"
                  f"\ndata {len(body)}\n".encode(), body, b"\n",
                  f"from {parent}\n".encode()]
        for path, content in files.items():
            data = content.encode()
            stream.append(f"M 100644 inline {path}\ndata {len(data)}\n".encode())
            stream.append(data)
            stream.append(b"\n")
        stream.append(f"get-mark :1\nreset {ref}\n".encode())
        result = self._run("fast-import", "--quiet", stdin=b"".join(stream))
        if result.returncode != 0:
            self._update_refs([("delete", ref)])
            raise GitError(f"git fast-import failed: {_text(result.stderr)}")
        return result.stdout.decode().strip().splitlines()[-1]

    def commit_root(self, files, message):
        """Make a commit of only `files`, with no history. Return its ID. No branch is moved."""
        return self.commit(self._git("mktree").strip(), files, message, [])

    def same_files(self, one, other):
        """Whether two commits hold the same files."""
        return (self._git("rev-parse", "--verify", f"{one}^{{tree}}")
                == self._git("rev-parse", "--verify", f"{other}^{{tree}}"))

    def _commit_time(self, *args):
        """Return the date of the latest commit that `git log` finds with `args`."""
        seconds = self._git("log", "-1", "--no-show-signature", "--format=%ct", *args)
        return datetime.fromtimestamp(int(seconds), timezone.utc)

    def fetch_ref(self, ref):
        """Fetch the full ref `ref` and return its commit."""
        return self._fetch(None, _TARGET_REF, ref=ref)

    def _fetch(self, branch, kept, *, ref=None):
        """Fetch `branch` and return its latest commit, whatever other commands do in the clone.

        The commit goes to a ref that only this call uses, so nobody else can lock or move it. An
        empty refmap keeps Git from updating the remote-tracking branch, which others may lock.
        """
        own = f"refs/workq/fetch/{uuid.uuid4().hex}"
        ref = ref or f"refs/heads/{branch}"
        result = self._run("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--refmap=",
                           self.remote, f"+{ref}:{own}")
        if result.returncode != 0:
            self._update_refs([("delete", own)])
            raise GitError(f"git fetch failed: {_text(result.stderr)}")
        refs = self._git("for-each-ref", "--format=%(refname) %(objectname)", own, kept)
        found = dict(line.split() for line in refs.splitlines())
        commit = found.get(own)
        if commit is None:
            self._update_refs([("delete", own)])
            raise GitError(f"git fetch failed: {self.remote} did not fetch {ref}")
        if found.get(kept) != commit:
            self._update_refs([("update", kept, commit)])
        self._update_refs([("delete", own)])
        return commit

    def _update_refs(self, updates):
        """Update or delete several refs in one Git call, without failing on a locked ref.

        Moving the shared ref or deleting a temporary one can fail if another command holds a
        lock. Neither matters: the caller already has the commit, and a ref left behind is never
        read. They are apart because Git locks more of the clone to delete a ref than to move one.
        """
        if not updates:
            return
        lines = []
        for command in updates:
            if command[0] == "update":
                lines.append(f"update {command[1]} {command[2]}\n")
            else:
                lines.append(f"delete {command[1]}\n")
        result = self._run("update-ref", "--stdin", stdin="".join(lines))
        if result.returncode == 0 or len(updates) == 1:
            return
        for command in updates:
            if command[0] == "update":
                self._run("update-ref", command[1], command[2])
            else:
                self._run("update-ref", "-d", command[1])

    def _is_branch(self, name):
        return self._run("check-ref-format", f"refs/heads/{name}").returncode == 0

    def _contains(self, tip, commit):
        return self._run("merge-base", "--is-ancestor", commit, tip).returncode == 0

    def _run(self, *args, stdin="", env=None):
        # Bytes, so that no platform translates line endings. Never wait for a password.
        data = stdin.encode() if isinstance(stdin, str) else stdin
        return subprocess.run(["git", "-C", self.repo, *args], input=data,
                              capture_output=True,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})})

    def _git(self, *args, stdin="", env=None):
        result = self._run(*args, stdin=stdin, env=env)
        if result.returncode != 0:
            raise GitError(f"git {args[0]} failed: {_text(result.stderr)}")
        return result.stdout.decode()


def retrying(change):
    """Call `change` until it does not lose a race, and return its result.

    Only for changes that check afresh each time that they still apply, as Queue's do for a holder.
    """
    while True:
        try:
            return change()
        except LostRace:
            pass


# Push status lines Git can print for a refusal that a simultaneous push can cause. A hook,
# protected branch or missing access prints a different reason and must fail at once.
_PUSH_STATUS = re.compile(
    r"^\s*!\s+\[(?:remote )?rejected\]\s+\S+\s+->\s+\S+\s+\((?P<why>[^)]*)\)\s*$",
    re.MULTILINE)
_COLLISION_REASONS = ("fetch first", "non-fast-forward", "incorrect old value provided",
                      "failed to update ref", "failed to lock", "cannot lock ref",
                      "reference already exists", "stale info")
# Servers may put the ref-lock detail in parentheses, for example "cannot lock ref '...':
# is at A but expected B" or "cannot lock ref '...': Unable to create '...lock': File exists."
_COLLISION_PREFIXES = ("cannot lock ref ",)


def _collision_refusal(error):
    """Whether a refused push, whose stderr is `error`, could be another push at the same moment."""
    text = _text(error)
    reasons = [match.group("why") for match in _PUSH_STATUS.finditer(text)]
    if reasons:
        return any(reason in _COLLISION_REASONS
                   or reason.startswith(_COLLISION_PREFIXES) for reason in reasons)
    return ("cannot lock ref" in text
            and any(part in text for part in ("but expected", "incorrect old value", "File exists",
                                              "lock file", "reference already exists")))


def _path(task):
    if not _TASK_ID.fullmatch(task):
        raise ValueError(f"not a task ID: {task!r}")
    return f"{CLAIMS_DIR}/{task}.json"


def _new_id(prefix):
    return f"{prefix}-{secrets.token_hex(4)}"


def _text(output):
    return output.decode(errors="replace").strip()


def _parse_time(text):
    return datetime.strptime(text, TIME_FORMAT).replace(tzinfo=timezone.utc)


def _utc(now):
    """The given or current time as UTC in whole seconds, which is all a record can hold."""
    now = datetime.now(timezone.utc) if now is None else now
    if now.tzinfo is None:
        raise ValueError("a time needs a timezone")
    return now.astimezone(timezone.utc).replace(microsecond=0)
