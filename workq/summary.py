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
    pr: int | None = None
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
    accepted_without_changes: int = 0
    unknown_review_rounds: int = 0
    review_rounds: list = field(default_factory=list)

    def median_seconds(self):
        if not self.durations:
            return None
        return _median(self.durations)

    def median_review_rounds(self):
        if not self.review_rounds:
            return None
        return _median(self.review_rounds)

    def to_data(self, by):
        return {by: self.name, "finished": self.finished, "attempts": self.attempts,
                "released": self.released, "rejected": self.rejected, "expired": self.expired,
                "median_claim_to_submission_seconds": self.median_seconds(),
                "accepted_without_changes": self.accepted_without_changes,
                "median_review_rounds": self.median_review_rounds(),
                "review_rounds_unknown": self.unknown_review_rounds}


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
    # One read of work-queue for all the tasks, not one for each.
    versions = queue.histories(snapshot, sorted(tasks))
    attempt_map = {task: _attempts(versions.get(task, []), now) for task in tasks}

    numbers = {entry.pr for entry in completed}
    if by == "model":
        numbers |= {attempt.pr for attempts in attempt_map.values() for attempt in attempts
                    if attempt.pr is not None}
    histories, github_error = _histories(pulls, numbers, bodies=by == "model")
    rounds, review_error = _review_stats(completed, pulls, histories)
    github_error = github_error or review_error

    if by == "worker":
        groups = {}
        for entry in completed:
            row = _group(groups, entry.worker)
            row.finished += 1
            _add_rounds(row, rounds.get(entry.task))
        for task in sorted(tasks):
            for attempt in attempt_map[task]:
                row = _group(groups, attempt.worker)
                _add_attempt(row, attempt)
        return Summary(by, [groups[name] for name in sorted(groups)], github_error, model_note)

    models = _models_from_histories(numbers, histories)
    groups = {}
    for entry in completed:
        model = models.get(entry.pr, UNKNOWN)
        row = _group(groups, model)
        row.finished += 1
        _add_rounds(row, rounds.get(entry.task))
    for task in sorted(tasks):
        for attempt in attempt_map[task]:
            model = models.get(attempt.pr, UNKNOWN) if attempt.pr is not None else UNKNOWN
            _add_attempt(_group(groups, model), attempt)
    return Summary(by, [groups[name] for name in sorted(groups)], github_error, model_note)


def _median(values):
    values = sorted(values)
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return (values[middle - 1] + values[middle]) / 2


def _histories(pulls, numbers, *, bodies):
    if not numbers:
        return {}, None
    try:
        return pulls.histories(sorted(numbers), bodies=bodies), None
    except GitHubError as error:
        return {}, str(error)


def _review_stats(completed, pulls, histories):
    rounds = {}
    allowed = {}
    error = None
    for entry in completed:
        if entry.task in rounds:
            continue
        if error is not None:
            rounds[entry.task] = None
            continue
        history = histories.get(entry.pr)
        if history is None:
            rounds[entry.task] = None
            continue
        try:
            rounds[entry.task] = _round_count(history, pulls, allowed)
        except GitHubError as failure:
            error = str(failure)
            rounds[entry.task] = None
    return rounds, error


def _round_count(history, pulls, allowed):
    if (not history.complete or history.merged_by is None
            or history.merged_by == history.author):
        return None
    author = history.author
    feedback_times = []
    for item in history.feedback:
        if item.author == author:
            continue
        if item.author not in allowed:
            allowed[item.author] = pulls.may_write(item.author)
        if allowed[item.author]:
            feedback_times.append(item.time)
    commits = list(history.commits)
    if history.merged_at is not None:
        commits = [commit for commit in commits if commit <= history.merged_at]
    elif feedback_times and commits:
        return None
    feedback_times.sort()
    commits.sort()
    rounds = 0
    index = 0
    pending = False
    for commit in commits:
        while index < len(feedback_times) and feedback_times[index] < commit:
            pending = True
            index += 1
        if pending:
            rounds += 1
            pending = False
    return rounds


def _add_rounds(row, rounds):
    if rounds is None:
        row.unknown_review_rounds += 1
    else:
        row.review_rounds.append(rounds)
        if rounds == 0:
            row.accepted_without_changes += 1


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


def _attempts(versions, now):
    order = []
    by_id = {}
    for time, claim in versions:
        if claim is None:
            continue
        attempt = by_id.get(claim.attempt)
        if attempt is None:
            attempt = Attempt(claim.worker, time)
            by_id[claim.attempt] = attempt
            order.append(attempt)
        if claim.state == "submitted" and attempt.submitted_at is None:
            attempt.submitted_at = time
        if claim.pr is not None:
            attempt.pr = claim.pr
        attempt.latest = claim
    # An attempt that was taken over was given up by its worker, whatever its record last said.
    for _, claim in versions:
        if claim is not None and claim.continues is not None and claim.continues.taken_over:
            taken = by_id.get(claim.continues.attempt)
            if taken is not None and taken.latest.state == "submitted":
                taken.released = True
    for index, attempt in enumerate(order):
        final = attempt.latest
        submitted = attempt.submitted_at is not None
        if final.state == "released":
            if submitted and not final.handed_over:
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


def _models_from_histories(numbers, histories):
    models = {}
    for number in sorted(numbers):
        history = histories.get(number)
        body = history.body if history is not None else ""
        match = _MODEL.search(body or "")
        model = match.group(1).strip() if match else UNKNOWN
        models[number] = model or UNKNOWN
    return models
