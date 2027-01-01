"""Tell which version of workq a task asks for, by "Tasks that need a newer workq" in
`docs/CLAIMS.md`, and whether a copy or a claim is new enough."""
import re

from workq import __version__, versioning
from workq.tasks import _SPAN_OR_COMMENT

FORM = "Workq: 0.5.0 or later"
_FLOOR = re.compile(r"([0-9]{1,9}(?:\.[0-9]{1,9})*)\s+or\s+later")
_RELEASE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,9})*")
# On a box line, prose may say "Workq:" too, so away from its start only a version counts.
_ON_BOX_LINE = re.compile(r"\s*(?:\([A-Za-z0-9-]+\)\s*)?Workq:|.*\bWorkq:\s*v?[0-9]")


def minimum(task):
    """Return the oldest version that may take `task`, as written, or None if any may.

    Of several lines the highest counts, as one claim covers the whole task. A line that cannot be
    read sets none: `unreadable` reports it.
    """
    versions = [match.group(1) for _, text in task.floors if (match := _FLOOR.fullmatch(text))]
    return max(versions, key=_numbers, default=None)


def unreadable(task):
    """Return (line, message) for each "Workq:" line of `task` that cannot be read."""
    return [(line, f'cannot read "{" ".join(f"Workq: {text}".split())}"; write it as "{FORM}"')
            for line, text in task.floors if not _FLOOR.fullmatch(text)]


def misplaced(task):
    """Return (line, message) for each box line of `task` and its steps with "Workq:" on it.

    Only a line of its own counts, so one there is ignored. Code and comments do not count.
    """
    found = []
    for box in (task, *task.steps):
        line = _SPAN_OR_COMMENT.sub(" ", box.box_text).split("\n")[0]
        if _ON_BOX_LINE.match(line):
            found.append((box.line, 'its box line has "Workq:", which is ignored there; put '
                                    f'"{FORM}" on a line of its own'))
    return found


def allows(floor, label):
    """Whether the version in `label` is `floor` or later. One that is not known is not."""
    if floor is None:
        return True
    release = _release(label)
    return release is not None and _numbers(release) >= _numbers(floor)


def refusal(floor, label=None):
    """Say why this copy, of version `label`, must not take a task that asks for `floor`, or None."""
    label = label or __version__
    if allows(floor, label):
        return None
    return (f"it needs workq {floor} or later, and this is {_release(label) or label}; update with "
            f"`{versioning.update_command()}`")


def warning(floor, claim):
    """Say that the worker of `claim` used an older workq than `floor`, or an unknown one, or None.

    A released claim is over, so it gives no warning.
    """
    if floor is None or claim is None or claim.state == "released":
        return None
    label = versioning.known_version(claim)
    if allows(floor, label):
        return None
    used = f"reports {_release(label) or label}" if label else "does not say which version it used"
    return f"the task asks for workq {floor} or later, but the claim by {claim.worker} {used}"


def _release(label):
    """Return the version in a label, without what follows its "+", or None if it is not one."""
    base = str(label).partition("+")[0]
    return base if _RELEASE.fullmatch(base) else None


def _numbers(version):
    """Return what to compare a version by: 0.10.0 is later than 0.9.0, and 0.5 is 0.5.0."""
    numbers = [int(part) for part in version.split(".")]
    while numbers and not numbers[-1]:
        numbers.pop()
    return numbers
