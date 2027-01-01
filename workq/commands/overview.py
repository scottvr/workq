"""`workq overview`: show on one screen how the project stands."""
import shutil
import sys

from workq.claims import Queue
from workq.commands import reporting_errors
from workq.commands.status import length
from workq.github import PullRequests
from workq.overview import read_overview
from workq.table import cut_text, display_width
from workq.tasks import shorten
from workq.visibility import say, to_json, visible

WIDTH = 80
# How many lines of items each part gets, so that the whole fits in 24 lines.
_WAITING, _WORKING, _EVENTS = 6, 5, 4
# Like `workq who`, but with the number of a pull request first, so that a cut does not take it.
_DONE = {"claimed": "claimed {task}", "submitted": "submitted PR {pr}: {task}",
         "answered": "answered the changes requested to PR {pr}: {task}",
         "paused": "paused {task}", "released": "released {task}",
         "changes-requested": "requested changes to PR {pr}: {task}",
         "handed-over": "handed over PR {pr}: {task}", "rejected": "rejected PR {pr}: {task}",
         "changed": "changed {task}"}
_COUNTS = ("finished", "claimed", "awaiting review", "available", "waiting", "paused", "blocked")


def register(subparsers):
    parser = subparsers.add_parser(
        "overview", help="show on one screen how the project stands",
        description="Show four short parts: what waits for a lead, with the command for the next "
                    "step; who works on what and for how long; how far the open sprint is; and "
                    "what happened in the last 24 hours, the latest first. A long part is cut and "
                    "says how many more there are and which command lists them. Run it in a clone "
                    "of the repo. It changes nothing, and reading the repo is enough. If GitHub "
                    "cannot be reached, it shows what the queue knows, says what is missing and "
                    "exits with status 1.")
    parser.add_argument("--json", action="store_true", help="print the same facts, uncut, as JSON")
    parser.set_defaults(run=run)
    parser.workq_mutates = False
    parser.workq_glance = []
    parser.workq_overview = 1


@reporting_errors
def run(args):
    found = read_overview(Queue("."), PullRequests("."))
    if args.json:
        print(to_json(found.to_data()))
    else:
        width = shutil.get_terminal_size().columns if sys.stdout.isatty() else WIDTH
        for line in format_overview(found, width):
            say(line)
    if found.github_error:
        say(f"workq: not all of GitHub was read: {found.github_error}", file=sys.stderr)
        return 1
    return 0


def format_overview(found, width=WIDTH):
    """Return the lines of the overview, none wider than `width`."""
    lines = []
    if found.missing:
        lines.append(f"GitHub was not read, so missing: {', '.join(found.missing)}")
    lines.append("Waiting for a lead" if found.waiting else "Waiting for a lead: nothing")
    shown, rest = _cut(found.waiting, _WAITING)
    for item in shown:
        if item.command:
            room = width - display_width(item.command) - 6
            text = cut_text(_one(item.text), max(room, 10))
            lines.append(f"  {text}  > {item.command}")
        else:
            lines.append(f"  {_one(item.text)}")
    if rest:
        lines.append(_more(rest, _listing(rest)))

    lines += ["", "At work" if found.working else "At work: nobody"]
    shown, rest = _cut(found.working, _WORKING)
    for item in shown:
        state = f"changes requested to PR {item.pr}" if item.state != "working" else item.state
        time = "" if item.since is None else f" for {length(found.checked_at - item.since)}"
        late = ", claim expired" if item.expired else ""
        late += ", on offer" if item.on_offer_since else ""
        lines.append(f"  {item.worker}: {state}{time}{late}: {shorten(item.text)}")
    if rest:
        lines.append(_more(rest, "workq who"))

    lines += [""] + _sprint(found)

    lines += ["", "Latest" if found.events else "Latest: nothing in the last 24 hours"]
    shown, rest = _cut(found.events, _EVENTS)
    for event in shown:
        lines.append(f"  {length(found.checked_at - event.at)} ago: {_event(event)}")
    if rest:
        lines.append(_more(rest, "workq overview --json"))
    return [cut_text(visible(line), width) for line in lines]


def _sprint(found):
    if found.sprint:
        title = f"Sprint {found.sprint}"
    elif found.closing:
        title = f"Sprint {found.closing} is closing"
    else:
        title = f"No sprint is open; new work goes to {found.target or 'no branch'}"
    counts = [f"{found.tasks[state]} {state}" for state in _COUNTS if found.tasks.get(state)]
    if found.sprint:
        total = sum(found.tasks.values())
        title += f": {found.tasks.get('finished', 0)} of {total} tasks finished"
        counts = [count for count in counts if not count.endswith(" finished")]
    lines = [title]
    if counts:
        lines.append(f"  {', '.join(counts)}")
    if found.problems:
        lines.append(f"  {found.problems} to settle: workq status")
    return lines


def _cut(items, limit):
    """Return the items to show in `limit` lines, and the rest."""
    keep = len(items) if len(items) <= limit else limit - 1
    return items[:keep], items[keep:]


def _listing(rest):
    commands = {"proposal": "workq propose", "delivery": "workq sprint", "close": "workq sprint",
                "advice": "workq sprint"}
    return ", ".join(dict.fromkeys(commands.get(item.kind, "workq status") for item in rest))


def _more(rest, command):
    return f"  and {len(rest)} more: {command}"


def _event(event):
    name = shorten(event.text) if event.text else event.task
    if event.event == "merged":
        if event.text:
            return f"PR {event.pr} was merged: {name}"
        return f"PR {event.pr} was merged ({event.message})"
    known = event.task and event.event in _DONE
    done = _DONE[event.event].format(task=name, pr=event.pr) if known else event.message
    return f"{event.worker} {done}" if event.worker else done


def _one(text):
    return " ".join(text.splitlines())
