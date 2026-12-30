"""Summarise finished tasks and attempts by worker, or by the model named in each pull request."""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from workq.claims import Queue
from workq.completed import COMPLETED
from workq.github import GitHubError
from workq.tasks import parse_tasks

_TITLE = re.compile(r"^(wq-[0-9a-f]{8}): PR ([1-9][0-9]*), (\d{4}-\d{2}-\d{2}), (.+)$")
_MODEL = re.compile(r"(?m)^[ \t]*Model:[ \t]*(.+?)[ \t]*$")
UNKNOWN = "unknown"
MODEL_NOTE = "workers name their model themselves; nobody checks them."


@dataclass
class Entry:
    task: str
    pr: int
    merged: date
    worker: str
    target: str | None


@dataclass
class Attempt:
    worker: str
    claimed_at: datetime
    submitted_at: datetime | None = None
    released: bool = False
    rejected: bool = False
    expired: bool = False
    latest: object = field(default=None, repr=False, compare=False)

    def duration(self):
        if self.submitted_at is None:
            return None
        return max(0.0, (self.submitted_at - self.claimed_at).total_seconds())


@dataclass
class Row:
    name: str
    finished: int = 0
    attempts: int = 0
    released: int = 0
    rejected: int = 0
    expired: int = 0
    durations: list = field(default_factory=list)

    def median_seconds(self):
        if not self.durations:
            return None
        values = sorted(self.durations)
        middle = len(values) // 2
        if len(values) % 2:
            return values[middle]
        return (values[middle - 1] + values[middle]) / 2

    def to_data(self, by):
        return {by: self.name, "finished": self.finished, "attempts": self.attempts,
                "released": self.released, "rejected": self.rejected, "expired": self.expired,
                "median_claim_to_submission_seconds": self.median_seconds()}


@dataclass
class Summary:
    by: str
    rows: list = field(default_factory=list)
    github_error: str | None = None
    model_note: str | None = None

    def to_data(self):
        return {"by": self.by, "groups": [row.to_data(self.by) for row in self.rows],
                "model_note": self.model_note, "github_error": self.github_error}


def build_summary(queue, pulls, *, by="worker", sprint=None, since=None, now=None):
    """Read COMPLETED.md, claim records and work-queue history and return a Summary."""
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    snapshot = queue.load()
    default = queue.default_branch()
    completed = _completed(queue, default)
    if sprint is not None:
        wanted = {sprint, sprint if sprint.startswith("sprint/") else f"sprint/{sprint}"}
        completed = [entry for entry in completed if entry.target in wanted]
    if since is not None:
        completed = [entry for entry in completed if entry.merged >= since]
    filtered = bool(sprint is not None or since is not None)
    model_note = MODEL_NOTE if by == "model" else None
    github_error = None

    tasks = set(snapshot.claims) | {entry.task for entry in completed}
    if filtered:
        tasks &= {entry.task for entry in completed}
    attempt_map = {task: _attempts(queue, snapshot, task, now) for task in tasks}

    if by == "worker":
        groups = {}
        for entry in completed:
            _group(groups, entry.worker).finished += 1
        for task in sorted(tasks):
            for attempt in attempt_map[task]:
                row = _group(groups, attempt.worker)
                _add_attempt(row, attempt)
        return Summary(by, [groups[name] for name in sorted(groups)], github_error, model_note)

    models, github_error = _models(pulls, completed)
    groups = {}
    for entry in completed:
        model = models.get(entry.pr, UNKNOWN)
        _group(groups, model).finished += 1
    for task in sorted(tasks):
        model = models.get(task, UNKNOWN)
        for attempt in attempt_map[task]:
            _add_attempt(_group(groups, model), attempt)
    return Summary(by, [groups[name] for name in sorted(groups)], github_error, model_note)


def _group(groups, name):
    return groups.setdefault(name, Row(name))


def _add_attempt(row, attempt):
    row.attempts += 1
    row.released += attempt.released
    row.rejected += attempt.rejected
    row.expired += attempt.expired
    duration = attempt.duration()
    if duration is not None:
        row.durations.append(duration)


def _completed(queue, branch):
    commit = queue.fetch_branch(branch)
    text = queue.read_file(commit, COMPLETED) or ""
    entries = []
    for task in parse_tasks(text):
        for index in range(len(task.heading) - 1, -1, -1):
            match = _TITLE.fullmatch(task.heading[index])
            if not match:
                continue
            try:
                merged = date.fromisoformat(match.group(3))
            except ValueError:
                break
            target = task.heading[index - 1] if index else None
            entries.append(Entry(match.group(1), int(match.group(2)), merged,
                                 match.group(4), target))
            break
    return entries


def _attempts(queue, snapshot, task_id, now):
    order = []
    by_id = {}
    for time, claim in queue.history(snapshot, task_id):
        if claim is None:
            continue
        attempt = by_id.get(claim.attempt)
        if attempt is None:
            attempt = Attempt(claim.worker, time)
            by_id[claim.attempt] = attempt
            order.append(attempt)
        if claim.state == "submitted" and attempt.submitted_at is None:
            attempt.submitted_at = time
        attempt.latest = claim
    for index, attempt in enumerate(order):
        final = attempt.latest
        submitted = attempt.submitted_at is not None
        if final.state == "released":
            if submitted:
                attempt.rejected = True
            else:
                attempt.released = True
        elif final.state == "paused" and submitted:
            attempt.rejected = True
        elif final.state == "claimed":
            boundary = order[index + 1].claimed_at if index + 1 < len(order) else now
            if final.expires_at <= boundary or final.expires_at <= now:
                attempt.expired = True
    return order


def _models(pulls, entries):
    models, error = {}, None
    by_pr = {}
    for entry in entries:
        if entry.pr in by_pr:
            model = by_pr[entry.pr]
        elif error is not None:
            model = UNKNOWN
        else:
            try:
                body = pulls.body(entry.pr)
            except GitHubError as failure:
                error, model = str(failure), UNKNOWN
            else:
                match = _MODEL.search(body or "")
                model = match.group(1).strip() if match else UNKNOWN
                if not model:
                    model = UNKNOWN
            by_pr[entry.pr] = model
        models[entry.pr] = model
        models[entry.task] = model
    return models, error
