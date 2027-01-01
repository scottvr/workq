"""`workq status`: show who is working on what, without changing anything."""
import json
import math
import sys

from workq import versioning
from workq.claims import CONFIG, Queue
from workq.commands import reporting_errors
from workq.github import PullRequests
from workq.status import AVAILABLE, CLAIMED, read_status
from workq.table import print_table
from workq.tasks import shorten
from workq.updating import notice as _notice_update
from workq.visibility import say


def register(subparsers):
    parser = subparsers.add_parser(
        "status", help="show the state of every unchecked task",
        description="Show whether each unchecked task is available, claimed, awaiting review, "
                    "paused, waiting for tasks that it needs, or blocked until the maintainer "
                    "settles something. Show how many steps of a task are finished, and the "
                    "oldest workq that a task asks for, with a warning if its worker uses an "
                    "older or unknown one. Also show "
                    "unfinished claims on other targets, and pull requests that were opened but "
                    "not recorded. Run it in a clone of the repo. It changes "
                    "nothing. If pull requests cannot be checked, it shows the rest and exits with "
                    "status 1.")
    form = parser.add_mutually_exclusive_group()
    form.add_argument("--json", action="store_true", help="print the same facts as JSON")
    form.add_argument("--table", action="store_true",
                      help="print one line per task, cut to the width of a terminal")
    parser.set_defaults(run=run)
    parser.workq_mutates = False
    parser.workq_glance = ["--table"]
    parser.workq_overview = 1


@reporting_errors
def run(args):
    _notice_update()
    status = read_status(Queue("."), PullRequests("."), every_push=args.table)
    if args.json:
        print(json.dumps(status.to_data(), indent=2, ensure_ascii=False))
    elif args.table:
        _show_table(status)
    else:
        _show(status)
    if status.github_error:
        say(f"workq: pull requests were not all checked: {status.github_error}", file=sys.stderr)
        return 1
    return 0


def _show(status):
    _show_target(status)
    for entry in status.tasks:
        _show_entry(entry, status)
    if status.elsewhere:
        say("\nunfinished on other targets:")
        for entry in status.elsewhere:
            _show_entry(entry, status)
    _show_holds(status)
    _show_problems(status)


def _show_target(status):
    if status.target is None:
        say(f"no work is offered: the target in {CONFIG} is null")
    else:
        say(f"target: {status.target} at {status.base[:12]}")
        if not status.tasks:
            say("no unchecked tasks")


def _show_holds(status):
    if status.holds:
        say("\nholds:")
        for hold in status.holds:
            label = hold.task or shorten(hold.text)
            say(f"  {label}: {hold.reason()} ({shorten(hold.text)})")


def _show_problems(status):
    if status.problems:
        say("\nfor the maintainer to settle:")
        for problem in status.problems:
            say(f"  {problem}")


def _show_table(status):
    _show_target(status)
    header = ("STATE", "ID", "WORKER", "PUSHED", "PR", "TASK")
    entries = status.tasks + status.elsewhere
    rows = [(entry.state, _label(entry), *_work(entry, status.checked_at),
             shorten(entry.task.text, math.inf)) for entry in entries]
    if status.elsewhere:
        header = ("TARGET", *header)
        targets = [status.target] * len(status.tasks)
        targets += [entry.claim.target or "-" for entry in status.elsewhere]
        rows = [(target, *row) for target, row in zip(targets, rows)]
    if rows:
        say()
        print_table(header, rows, cut=("TASK",))
    held = {hold.reason() for hold in status.holds}  # shown below the notes
    notes = [note for entry in entries if entry.reason not in held
             for note in _notes(entry, status.checked_at) if note not in status.problems]
    if notes:
        say("\nnotes:")
        for note in notes:
            say(f"  {note}")
    _show_holds(status)
    _show_problems(status)


def _work(entry, now):
    """Return the worker, the last push and the pull request of a task that somebody has."""
    claim = entry.claim
    if claim is None or entry.state == AVAILABLE or claim.state == "released":
        return "-", "-", "-"
    pushed = entry.branch_changed_at
    version = versioning.version_text(versioning.reported_version(claim),
                                      claimed=claim.state == "claimed")
    return (f"{claim.worker} {version}", f"{length(now - pushed)} ago" if pushed else "-",
            claim.pr or entry.unrecorded_pr or "-")


def _notes(entry, now):
    """Return what is worth knowing about a task and has no column in the table."""
    claim, label = entry.claim, _label(entry)
    running = entry.state == CLAIMED and not claim.expired(now)
    in_review = claim and entry.reason == f"{claim.task} is submitted as PR {claim.pr}"
    notes = [entry.reason] if entry.reason and not (running or in_review) else []
    if entry.unrecorded_pr:
        notes.append(_unrecorded(entry))
    if entry.minimum:
        notes.append(_minimum(entry))
    if entry.version_warning:
        notes.append(f"warning: {entry.version_warning}")
    return [note if note.startswith(label) else f"{label}: {note}" for note in notes]


def _name(entry):
    return entry.claim.task if entry.claim else entry.task.id


def _label(entry):
    """Return what the table and its notes call a task: its ID or, without one, its line."""
    return _name(entry) or f"line {entry.task.line}"


def _unrecorded(entry):
    return (f"PR {entry.unrecorded_pr} is open but not recorded: running `workq submit` again "
            "will record it")


def _minimum(entry):
    return f"needs workq {entry.minimum} or later"


def _show_entry(entry, status):
    task, claim, now = entry.task, entry.claim, status.checked_at
    name = _name(entry) or "no ID yet"
    say(f"\n{entry.state}: {shorten(task.text)} (line {task.line}, {name})")
    if entry.reason:
        say(f"  {entry.reason}")
    if claim and claim.target not in (None, status.target):
        say(f"  target: {claim.target}")
    if task.steps:
        done = "unknown" if entry.steps_done is None else entry.steps_done
        where = " on the result branch" if entry.steps_on_branch else ""
        say(f"  steps: {done} of {len(task.steps)} finished{where}")
    if entry.unrecorded_pr:
        say(f"  {_unrecorded(entry)}")
    if entry.minimum:
        say(f"  {_minimum(entry)}")
    if entry.version_warning:
        say(f"  warning: {entry.version_warning}")
    if entry.renewed_at is None:
        return
    pushed = (f"{length(now - entry.branch_changed_at)} ago" if entry.branch_changed_at
              else "no work pushed")
    say(f"  worker: {claim.worker} ({claim.attempt})")
    version = versioning.version_text(versioning.reported_version(claim),
                                      claimed=claim.state == "claimed")
    say(f"  workq version: {version}")
    say(f"  last renewed: {length(now - entry.renewed_at)} ago")
    say(f"  result branch last changed: {pushed}")
    say(f"  lease: {_left(claim.expires_at, now)}")
    say(f"  deadline: {_left(claim.deadline, now) if claim.deadline else 'none'}")


def _left(end, now):
    return f"{length(end - now)} left" if end > now else f"passed {length(now - end)} ago"


def length(span):
    minutes = max(0, int(span.total_seconds())) // 60
    if minutes < 1:
        return "under a minute"
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 24 * 60:
        return f"{minutes // 60}h {minutes % 60}m"
    return f"{minutes // (24 * 60)}d {minutes // 60 % 24}h"
