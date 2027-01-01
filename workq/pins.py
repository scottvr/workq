"""Read the "Takeover:" line of a task, by "Saying until when a task is not taken over" in
`docs/CLAIMS.md`."""
import re
from datetime import date, datetime, time, timezone

from workq.tasks import _SPAN_OR_COMMENT

FORM = "Takeover: not before 2027-01-20"
_PIN = re.compile(r"not\s+before\s+([0-9]{4}-[0-9]{2}-[0-9]{2})")
# On a box line, prose may say "Takeover:" too, so away from its start only a pin counts.
_ON_BOX_LINE = re.compile(r"\s*(?:\([A-Za-z0-9-]+\)\s*)?Takeover:|.*\bTakeover:\s*not\s+before\b")


def not_before(task):
    """Return (pinned, start): whether `task` has a "Takeover:" line, and from when it can be
    offered.

    `start` is the beginning of the latest date named, in UTC. It is None without such a line, and
    when any of them cannot be read, which keeps the task from being offered at all.
    """
    if not task.pins:
        return False, None
    days = [_day(text) for _, text in task.pins]
    if None in days:
        return True, None
    return True, datetime.combine(max(days), time(), timezone.utc)


def unreadable(task):
    """Return (line, message) for each "Takeover:" line of `task` that cannot be read."""
    return [(line, f'cannot read "{" ".join(f"Takeover: {text}".split())}"; write it as "{FORM}"')
            for line, text in task.pins if _day(text) is None]


def misplaced(task):
    """Return (line, message) for each box line of `task` and its steps with "Takeover:" on it.

    Only a line of its own counts, so one there is ignored. Code and comments do not count.
    """
    found = []
    for box in (task, *task.steps):
        line = _SPAN_OR_COMMENT.sub(" ", box.box_text).split("\n")[0]
        if _ON_BOX_LINE.match(line):
            found.append((box.line, 'its box line has "Takeover:", which is ignored there; put '
                                    f'"{FORM}" on a line of its own'))
    return found


def _day(text):
    """Return the date in what follows "Takeover:", or None if it cannot be read."""
    match = _PIN.fullmatch(text)
    if match is None:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None
