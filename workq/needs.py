"""Tell which tasks wait for others, by "Tasks that need other tasks" in `docs/CLAIMS.md`."""
import re
from collections import defaultdict

from workq.claims import NotAvailable
from workq.tasks import _SPAN_OR_COMMENT

_ENTRY = re.compile(r"[A-Za-z0-9-]+")
_ID = re.compile(r"wq-[0-9a-f]{8}")
_NEEDS_ON_LINE = re.compile(r"Needs:(.*)")
_LABEL = re.compile(r"\s*([A-Za-z0-9-]+)")


def check_needs(tasks, snapshot, read_completed):
    """Look up what each unchecked task needs. Returns (waiting, problems).

    Both give a reason by the line of the task's box: that it waits for tasks that are not
    finished, or what the maintainer must settle about its needs. A task whose needs are all met
    is in neither. `read_completed` returns the tasks in COMPLETED.md, and is called only if a
    task needs one that is not in `tasks`.
    """
    needy = [task for task in tasks if task.needs and not task.checked]
    if not needy:
        return {}, {}
    boxes = defaultdict(list)  # by ID and by name
    for task in tasks:
        task_id = task.id or _recorded_id(task, tasks, snapshot)
        if task_id:
            boxes[task_id].append(task)
        if task.name and not _ID.fullmatch(task.name):  # an ID always means the ID itself
            boxes[task.name].append(task)
    completed = None

    unfinished = {}  # by line, the (entry, task) pairs that it waits for
    problems = defaultdict(list)
    for task in needy:
        unfinished[task.line] = pending = []
        for entry in task.needs:
            found = boxes.get(entry, [])
            if not _ENTRY.fullmatch(entry):
                problems[task.line].append(
                    f'its "Needs:" line has {entry!r}, which is not a name or an ID' if entry else
                    'its "Needs:" line has an empty entry')
            elif len(found) > 1:
                lines = ", ".join(str(other.line) for other in found)
                problems[task.line].append(f"it needs {entry}, which is on several boxes: "
                                           f"lines {lines}")
            elif found and _finished(found[0]):
                pass
            else:
                if completed is None:
                    completed = {key for done in read_completed() if _finished(done)
                                 for key in (done.id, done.name)}
                # A name in TASKS.md means that task, even if an earlier one had it too.
                if entry in completed and (not found or _ID.fullmatch(entry)):
                    pass
                elif found:
                    pending.append((entry, found[0]))
                else:
                    problems[task.line].append(f"it needs {entry}, which no task has")

    needed = {line: {other.line for _, other in pending} for line, pending in unfinished.items()}
    reach = {line: _reachable(needed, line) for line in needed}
    for line, reached in reach.items():
        if line in reached:
            circle = sorted(other for other in reached if line in reach.get(other, ()))
            problems[line].append(
                "it needs itself" if circle == [line] else "these tasks need each other in a "
                f"circle: lines {', '.join(map(str, circle))}")
    waiting = {line: "waits for " + ", ".join(f"{entry} (line {task.line})"
                                              for entry, task in pending)
               for line, pending in unfinished.items() if pending and line not in problems}
    return waiting, {line: "; ".join(found) for line, found in problems.items()}


def labels(tasks):
    """Return every name and ID that some task in `tasks` has."""
    return {label for task in tasks for label in (task.name, task.id) if label}


def misplaced_needs(task, known):
    """Return the labels in `known` that `Needs:` on the task's own box line would name.

    Only a `Needs:` line of its own counts, so one on the box line is ignored, and this says so.
    Code spans and comments do not count, nor does a `Needs:` that names no known task.
    """
    # Comments and code spans are blanked across the whole text, then only its first line is read.
    line = _SPAN_OR_COMMENT.sub(" ", task.box_text).split("\n")[0]
    found = []
    for match in _NEEDS_ON_LINE.finditer(line):
        for piece in match.group(1).split(","):
            label = _LABEL.match(piece)
            if label and label.group(1) in known and label.group(1) not in found:
                found.append(label.group(1))
    return found


def _finished(task):
    return task.checked and not task.unchecked()


def _recorded_id(task, tasks, snapshot):
    """Return the ID that an untagged box has only in its claim record, or None."""
    try:
        claim = snapshot.find(task.heading, task.text)
    except NotAvailable:
        return None
    return claim.task if claim and all(other.id != claim.task for other in tasks) else None


def _reachable(needed, start):
    """Return the lines of the tasks that `start` needs, directly or through others."""
    reached, ahead = set(), list(needed[start])
    while ahead:
        line = ahead.pop()
        if line not in reached:
            reached.add(line)
            ahead += needed.get(line, ())
    return reached
