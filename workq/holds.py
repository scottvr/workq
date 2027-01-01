"""Reserve unclaimed tasks for worker IDs, stored in `.workq/config.json`.

A hold is an agreement between workers following the rules, not a lock: worker IDs are not
checked against GitHub, and an older copy of workq can still read the queue but ignores holds.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from workq.claims import CONFIG, TIME_FORMAT, ClaimsError, LostRace, NotAvailable
from workq.tasks import parse_tasks, shorten, task_name

FIELD = "holds"
DEFAULT_MINUTES = 24 * 60


class HoldError(ClaimsError):
    """A task cannot be held, or a hold cannot be ended."""


@dataclass(frozen=True)
class Hold:
    """One active or past reservation of a task for a worker ID pattern."""

    task: str | None
    heading: tuple
    text: str
    worker: str
    expires_at: datetime

    def allows(self, worker):
        """Whether `worker` is the worker ID or NAME followed by a dash."""
        return worker == self.worker or worker.startswith(self.worker + "-")

    def matches(self, task, record=None):
        """Whether this hold is for the task box `task`, with its `record` if any."""
        if self.task is not None and (task.id == self.task
                                      or (record is not None and record.task == self.task)):
            return True
        return list(task.heading) == list(self.heading) and task.text == self.text

    def reason(self):
        return f"held for {self.worker} until {self.expires_at.strftime(TIME_FORMAT)}"

    def to_data(self):
        return {"task": self.task, "heading": list(self.heading), "text": self.text,
                "for": self.worker, "expires_at": self.expires_at.strftime(TIME_FORMAT)}


def _utc(now=None):
    now = datetime.now(timezone.utc) if now is None else now
    if now.tzinfo is None:
        raise ValueError("a time needs a timezone")
    return now.astimezone(timezone.utc).replace(microsecond=0)


def _parse(entry):
    if not isinstance(entry, dict):
        raise ValueError("a hold must be an object")
    task = entry.get("task")
    heading = entry.get("heading")
    text, worker = entry.get("text"), entry.get("for")
    expires = entry.get("expires_at")
    if task is not None and not isinstance(task, str):
        raise ValueError("hold task must be a string or null")
    if not isinstance(heading, list) or not all(isinstance(part, str) for part in heading):
        raise ValueError("hold heading must be a list of strings")
    if not isinstance(text, str) or not isinstance(worker, str):
        raise ValueError("hold text and for must be strings")
    if not isinstance(expires, str):
        raise ValueError("hold expires_at must be a string")
    when = datetime.strptime(expires, TIME_FORMAT).replace(tzinfo=timezone.utc)
    return Hold(task, tuple(heading), text, worker, when)


def parse_holds(config):
    """Return the readable holds in `config`, including expired ones."""
    if not isinstance(config, dict):
        return []
    raw = config.get(FIELD)
    if not isinstance(raw, list):
        return []
    found = []
    for entry in raw:
        try:
            found.append(_parse(entry))
        except (TypeError, ValueError):
            continue
    return found


def active_holds(config, now=None):
    """Return the holds whose time has not run out."""
    now = _utc(now)
    return [hold for hold in parse_holds(config) if hold.expires_at > now]


def remove_hold(config, hold):
    """Return `config` without `hold` in its holds field."""
    remaining = [other for other in parse_holds(config) if other != hold]
    return _with_holds(config, remaining)


def _with_holds(config, holds):
    updated = dict(config or {})
    if holds:
        updated[FIELD] = [hold.to_data() for hold in holds]
    else:
        updated.pop(FIELD, None)
    return updated


def _records(tasks, snapshot):
    records, problems = {}, {}
    for task in tasks:
        try:
            claim = snapshot.find(task.heading, task.text, task.id)
        except NotAvailable as error:
            problems[task.line] = error
            continue
        if claim is not None:
            records[task.line] = claim
    return records, problems


def _label(task, claim=None):
    if task.id:
        return task.id
    if claim is not None:
        return claim.task
    return repr(shorten(task.text))


def _resolve_task(tasks, records, query, problems=None):
    exact, prefixed = [], []
    for task in tasks:
        record = records.get(task.line)
        ids = {task.id} if task.id else set()
        if record is not None:
            ids.add(record.task)
        name = task.name
        if (query in ids
                or (name is not None and query in (name, f"({name})"))
                or task.text == query):
            exact.append(task)
        elif task.text.startswith(query):
            prefixed.append(task)
    if len(exact) == 1:
        matches = exact
    else:
        matches = exact + prefixed
    if not matches:
        raise HoldError(f"no task matches {query!r}")
    if len(matches) > 1:
        places = ", ".join(str(task.line) for task in matches)
        raise HoldError(f"several tasks match {query!r}: lines {places}")
    task = matches[0]
    if problems and task.line in problems:
        raise HoldError(str(problems[task.line]))
    return task


def add_hold(queue, query, worker, minutes=DEFAULT_MINUTES, now=None):
    """Hold the unclaimed task named by `query` for `worker` and return the new hold."""
    now = _utc(now)
    expires_at = now + timedelta(minutes=minutes)
    while True:
        snapshot = queue.load()
        config = queue.config(snapshot)
        target = queue.default_branch() if config is None else config["target"]
        if target is None:
            raise HoldError("no work is offered: the target in .workq/config.json is null, so "
                            "nothing can be held")
        _, source = queue.read_branch(target)
        tasks = parse_tasks(source)
        records, problems = _records(tasks, snapshot)
        task = _resolve_task(tasks, records, query, problems)
        claim = records.get(task.line)
        label = _label(task, claim)
        if task.checked:
            raise HoldError(f"{label} is finished and cannot be held")
        if claim is not None and claim.state != "released":
            if claim.state == "claimed":
                detail = f"claimed by {claim.worker}"
            elif claim.state == "submitted":
                detail = f"submitted as PR {claim.pr}"
            else:
                detail = "paused"
            raise HoldError(f"{label} is {detail} and cannot be held")
        active = active_holds(config, now)
        existing = next((hold for hold in active if hold.matches(task, claim)), None)
        if existing is not None:
            raise HoldError(f"{label} is already held for {existing.worker} until "
                            f"{existing.expires_at.strftime(TIME_FORMAT)}")
        hold = Hold(task.id or (claim.task if claim else None), tuple(task.heading),
                    task.text, worker, expires_at)
        base = dict(config) if config is not None else {"target": target}
        updated = _with_holds(base, [*active, hold])
        try:
            queue.write_config(snapshot, updated, f"Hold {label} for {worker}")
            return hold
        except LostRace:
            continue


def end_hold(queue, query, now=None):
    """End the hold named by `query` and return it."""
    while True:
        snapshot = queue.load()
        config = queue.config(snapshot)
        holds = parse_holds(config)
        exact, prefixed = [], []
        for hold in holds:
            ids = {hold.task} if hold.task else set()
            name = task_name(hold.text)
            if (query in ids
                    or (name is not None and query in (name, f"({name})"))
                    or hold.text == query):
                exact.append(hold)
            elif hold.text.startswith(query):
                prefixed.append(hold)
        matches = exact if len(exact) == 1 else exact + prefixed
        if not matches:
            raise HoldError(f"{query!r} is not held")
        if len(matches) > 1:
            texts = ", ".join(shorten(hold.text) for hold in matches)
            raise HoldError(f"several holds match {query!r}: {texts}")
        hold = matches[0]
        updated = _with_holds(config, [other for other in holds if other != hold])
        try:
            queue.write_config(snapshot, updated, f"End hold on {hold.task or shorten(hold.text)}")
            return hold
        except LostRace:
            continue


def with_hold(config, default_branch, claim, worker, now=None):
    """Return `config` with the task of `claim` held for `worker`, in place of any hold on it."""
    now = _utc(now)
    hold = Hold(claim.task, tuple(claim.heading), claim.text, worker,
                now + timedelta(minutes=DEFAULT_MINUTES))
    base = dict(config) if config is not None else {"target": default_branch}
    others = [other for other in active_holds(config, now) if other.task != claim.task
              and (other.heading, other.text) != (hold.heading, hold.text)]
    return _with_holds(base, [*others, hold])


def list_holds(queue, now=None):
    """Return the holds in `queue` that have not expired."""
    snapshot = queue.load()
    return active_holds(queue.config(snapshot), now)
