"""Read and change claim records on the `work-queue` branch.

The record format and the rules are in `docs/CLAIMS.md`. This module enforces what can be decided
from the records alone. The caller reads TASKS.md, chooses the task, and checks for pull requests.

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
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timedelta, timezone

CLAIMS_DIR = ".workq/claims"
DEFAULT_LEASE = timedelta(minutes=60)
STATES = ("claimed", "submitted", "paused", "released")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# Passed instead of an attempt ID to `pause` or `release`: the maintainer may change any record.
MAINTAINER = object()

_FETCHED_REF = "refs/workq/work-queue"
_TASK_ID = re.compile(r"wq-[0-9a-f]{8}")
_COMMIT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class ClaimsError(Exception):
    """A record could not be read or changed."""


class GitError(ClaimsError):
    """A Git command failed for a reason other than a lost race."""


class LostRace(ClaimsError):
    """Somebody else changed the queue first. Load it again and decide again."""


class NotAvailable(ClaimsError):
    """The task cannot be claimed in its current state."""


class NotOwner(ClaimsError):
    """The attempt no longer holds the task. Change nothing and stop work on it."""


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
    pr: int | None = None
    reason: str | None = None

    def expired(self, now=None):
        """Whether the lease has run out. Only a `claimed` record has a lease that matters."""
        return _utc(now) >= self.expires_at

    def to_json(self):
        data = asdict(self)
        data["heading"] = list(self.heading)
        data["expires_at"] = self.expires_at.strftime(TIME_FORMAT)
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"

    @classmethod
    def from_json(cls, text):
        """Parse a record, raising ValueError if it is not exactly the documented format."""
        data = json.loads(text)
        names = {field.name for field in fields(cls)}
        if not isinstance(data, dict) or set(data) != names:
            raise ValueError(f"expected an object with the fields {', '.join(sorted(names))}")
        if data["state"] not in STATES:
            raise ValueError(f"unknown state {data['state']!r}")
        heading = data["heading"]
        if not isinstance(heading, list) or not all(isinstance(part, str) for part in heading):
            raise ValueError("heading must be a list of strings")
        for name in ("task", "text", "base", "worker", "attempt", "branch", "expires_at"):
            if not isinstance(data[name], str):
                raise ValueError(f"{name} must be a string")
        expires_at = datetime.strptime(data["expires_at"], TIME_FORMAT)
        return cls(**{**data, "heading": tuple(heading),
                      "expires_at": expires_at.replace(tzinfo=timezone.utc)})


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


class Queue:
    """The queue branch of `remote`, reached through the local clone at `repo`."""

    def __init__(self, repo, remote="origin", branch="work-queue"):
        self.repo = os.fspath(repo)
        self.remote = remote
        self.branch = branch

    def load(self):
        """Fetch the queue branch and return its records."""
        tip = self._fetch()
        claims = {}
        for path, content in self._records(tip):
            try:
                claim = Claim.from_json(content.decode())
                if path != _path(claim.task):
                    raise ValueError(f"it is the record of {claim.task}")
            except ValueError as error:
                raise ClaimsError(f"bad claim record {path}: {error}") from error
            claims[claim.task] = claim
        return Snapshot(tip, claims)

    def claim(self, snapshot, heading, text, base, worker, *, task=None, lease=DEFAULT_LEASE,
              take_expired=False, now=None):
        """Claim a task as a new attempt, on the strength of what `snapshot` showed.

        `heading`, `text` and `base` are the task's locator. Pass `task` if its box carries an ID.
        An expired claim is refused unless `take_expired` is set, because an open pull request
        from an earlier attempt still reserves the task and only the caller can look for one.
        Raises LostRace if the queue has changed since the snapshot. Do no work until this returns.
        """
        now = _utc(now)
        if task is not None and not _TASK_ID.fullmatch(task):
            raise ValueError(f"not a task ID: {task!r}")
        if not _COMMIT_ID.fullmatch(base):
            raise ValueError(f"not a full commit SHA: {base!r}")
        held = snapshot.find(heading, text, task)
        if held is not None:
            if held.state in ("submitted", "paused"):
                raise NotAvailable(f"{held.task} is {held.state}")
            if held.state == "claimed" and not held.expired(now):
                raise NotAvailable(f"{held.task} is claimed by {held.worker}")
            if held.state == "claimed" and not take_expired:
                raise NotAvailable(f"{held.task} has an expired claim by {held.worker}; "
                                   "check it for an open pull request before taking it")
            task = held.task
        elif task is None:
            task = _new_id("wq")
            while task in snapshot.claims:
                task = _new_id("wq")
        attempt = _new_id("at")
        claim = Claim(task=task, state="claimed", heading=tuple(heading), text=text, base=base,
                      worker=worker, attempt=attempt, branch=f"workq/{task}/{attempt}",
                      expires_at=now + lease)
        return self._publish(snapshot, claim, f"Claim {task} for {worker} ({attempt})")

    def renew(self, task, attempt, *, lease=DEFAULT_LEASE, now=None):
        """Extend a lease from now. An expired one can be renewed if nobody has retaken the task."""
        snapshot, claim = self._held(task, attempt)
        return self._publish(snapshot, replace(claim, expires_at=_utc(now) + lease),
                             f"Renew {task} for {claim.worker} ({claim.attempt})")

    def submit(self, task, attempt, pr):
        """Record the pull request that delivers the task."""
        if type(pr) is not int or pr < 1:
            raise ValueError(f"not a pull request number: {pr!r}")
        snapshot, claim = self._held(task, attempt)
        return self._publish(snapshot, replace(claim, state="submitted", pr=pr, reason=None),
                             f"Submit {task} as PR {pr} ({claim.attempt})")

    def pause(self, task, attempt, reason):
        """Stop a task until the maintainer releases it. `attempt` may be MAINTAINER."""
        return self._stop(task, attempt, "paused", reason)

    def release(self, task, attempt, reason):
        """Make a task free for anyone. `attempt` may be MAINTAINER."""
        return self._stop(task, attempt, "released", reason)

    def _stop(self, task, attempt, state, reason):
        snapshot, claim = self._held(task, attempt)
        verb = {"paused": "Pause", "released": "Release"}[state]
        return self._publish(snapshot, replace(claim, state=state, reason=reason),
                             f"{verb} {task} ({claim.attempt})")

    def _held(self, task, attempt):
        """Fetch, and return the snapshot and record if `attempt` may change the task."""
        snapshot = self.load()
        claim = snapshot.claims.get(task)
        if claim is None:
            raise NotOwner(f"{task} has no claim record")
        if attempt is not MAINTAINER:
            if claim.attempt != attempt:
                raise NotOwner(f"{task} belongs to {claim.attempt} ({claim.worker}), not {attempt}")
            if claim.state != "claimed":
                raise NotOwner(f"{task} is {claim.state}, so {attempt} no longer holds it")
        return snapshot, claim

    def _publish(self, snapshot, claim, message):
        """Push one commit that writes one record on top of the snapshot, or raise."""
        if snapshot.claims.get(claim.task) == claim:
            return claim
        commit = self._commit(snapshot.tip, claim, message)
        # A push can fail after the remote took it, and the wording of a rejection varies by
        # server, so what happened is read from the branch and not from the error.
        pushed = self._run("push", "--quiet", self.remote, f"{commit}:refs/heads/{self.branch}")
        if pushed.returncode != 0:
            tip = self._fetch()
            if not self._contains(tip, commit):
                if tip != snapshot.tip:
                    raise LostRace(f"the queue changed before {claim.task} could be updated")
                raise GitError(f"git push failed: {_text(pushed.stderr)}")
        return claim

    def _records(self, tip):
        """Yield the path and bytes of each record, in two Git calls however many there are."""
        listing = self._git("ls-tree", "-r", "-z", "--full-tree", tip, f"{CLAIMS_DIR}/")
        entries = [entry.split("\t", 1) for entry in listing.split("\0") if entry]
        records = [(path, info.split()[2]) for info, path in entries if path.endswith(".json")]
        if not records:
            return
        batch = self._run("cat-file", "--batch", stdin="".join(f"{blob}\n" for _, blob in records))
        if batch.returncode != 0:
            raise GitError(f"git cat-file failed: {_text(batch.stderr)}")
        # Each object is "<id> <type> <size>", a newline, that many bytes, and a newline.
        output = batch.stdout
        for path, _ in records:
            header, output = output.split(b"\n", 1)
            size = int(header.split()[2])
            yield path, output[:size]
            output = output[size + 1:]

    def _commit(self, parent, claim, message):
        blob = self._git("hash-object", "-w", "--stdin", stdin=claim.to_json()).strip()
        with tempfile.TemporaryDirectory(prefix="workq-") as directory:
            env = {"GIT_INDEX_FILE": os.path.join(directory, "index")}
            self._git("read-tree", parent, env=env)
            self._git("update-index", "--add", "--cacheinfo", f"100644,{blob},{_path(claim.task)}",
                      env=env)
            tree = self._git("write-tree", env=env).strip()
        return self._git("commit-tree", tree, "-p", parent, stdin=message + "\n").strip()

    def _fetch(self):
        self._git("fetch", "--quiet", "--no-tags", self.remote,
                  f"+refs/heads/{self.branch}:{_FETCHED_REF}")
        return self._git("rev-parse", "--verify", f"{_FETCHED_REF}^{{commit}}").strip()

    def _contains(self, tip, commit):
        return self._run("merge-base", "--is-ancestor", commit, tip).returncode == 0

    def _run(self, *args, stdin="", env=None):
        # Bytes, so that no platform translates line endings. Never wait for a password.
        return subprocess.run(["git", "-C", self.repo, *args], input=stdin.encode(),
                              capture_output=True,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})})

    def _git(self, *args, stdin="", env=None):
        result = self._run(*args, stdin=stdin, env=env)
        if result.returncode != 0:
            raise GitError(f"git {args[0]} failed: {_text(result.stderr)}")
        return result.stdout.decode()


def _path(task):
    if not _TASK_ID.fullmatch(task):
        raise ValueError(f"not a task ID: {task!r}")
    return f"{CLAIMS_DIR}/{task}.json"


def _new_id(prefix):
    return f"{prefix}-{secrets.token_hex(4)}"


def _text(output):
    return output.decode(errors="replace").strip()


def _utc(now):
    """The given or current time as UTC in whole seconds, which is all a record can hold."""
    now = datetime.now(timezone.utc) if now is None else now
    if now.tzinfo is None:
        raise ValueError("a time needs a timezone")
    return now.astimezone(timezone.utc).replace(microsecond=0)
