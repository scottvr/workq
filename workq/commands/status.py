"""`workq status`: show who is working on what, without changing anything."""
import json
import sys

from workq.claims import CONFIG, Queue
from workq.commands import reporting_errors
from workq.github import PullRequests
from workq.status import read_status
from workq.tasks import shorten
from workq.updating import notice as _notice_update


def register(subparsers):
    parser = subparsers.add_parser(
        "status", help="show the state of every unchecked task",
        description="Show whether each unchecked task is available, claimed, awaiting review, "
                    "paused, waiting for tasks that it needs, or blocked until the maintainer "
                    "settles something. Show how many steps of a task are finished. Also show "
                    "unfinished claims on other targets, and pull requests that were opened but "
                    "not recorded. Run it in a clone of the repo. It changes "
                    "nothing. If pull requests cannot be checked, it shows the rest and exits with "
                    "status 1.")
    parser.add_argument("--json", action="store_true", help="print the same facts as JSON")
    parser.set_defaults(run=run)


@reporting_errors
def run(args):
    _notice_update()
    status = read_status(Queue("."), PullRequests("."))
    if args.json:
        print(json.dumps(status.to_data(), indent=2, ensure_ascii=False))
    else:
        _show(status)
    if status.github_error:
        print(f"workq: pull requests were not all checked: {status.github_error}", file=sys.stderr)
        return 1
    return 0


def _show(status):
    if status.target is None:
        print(f"no work is offered: the target in {CONFIG} is null")
    else:
        print(f"target: {status.target} at {status.base[:12]}")
        if not status.tasks:
            print("no unchecked tasks")
    for entry in status.tasks:
        _show_entry(entry, status)
    if status.elsewhere:
        print("\nunfinished on other targets:")
        for entry in status.elsewhere:
            _show_entry(entry, status)
    if status.holds:
        print("\nholds:")
        for hold in status.holds:
            label = hold.task or shorten(hold.text)
            print(f"  {label}: {hold.reason()} ({shorten(hold.text)})")
    if status.problems:
        print("\nfor the maintainer to settle:")
        for problem in status.problems:
            print(f"  {problem}")


def _show_entry(entry, status):
    task, claim, now = entry.task, entry.claim, status.checked_at
    name = claim.task if claim else task.id or "no ID yet"
    print(f"\n{entry.state}: {shorten(task.text)} (line {task.line}, {name})")
    if entry.reason:
        print(f"  {entry.reason}")
    if claim and claim.target not in (None, status.target):
        print(f"  target: {claim.target}")
    if task.steps:
        done = "unknown" if entry.steps_done is None else entry.steps_done
        where = " on the result branch" if entry.steps_on_branch else ""
        print(f"  steps: {done} of {len(task.steps)} finished{where}")
    if entry.unrecorded_pr:
        print(f"  PR {entry.unrecorded_pr} is open but not recorded: running `workq submit` again "
              "will record it")
    if entry.renewed_at is None:
        return
    pushed = (f"{_length(now - entry.branch_changed_at)} ago" if entry.branch_changed_at
              else "no work pushed")
    print(f"  worker: {claim.worker} ({claim.attempt})")
    print(f"  last renewed: {_length(now - entry.renewed_at)} ago")
    print(f"  result branch last changed: {pushed}")
    print(f"  lease: {_left(claim.expires_at, now)}")
    print(f"  deadline: {_left(claim.deadline, now) if claim.deadline else 'none'}")


def _left(end, now):
    return f"{_length(end - now)} left" if end > now else f"passed {_length(now - end)} ago"


def _length(span):
    minutes = max(0, int(span.total_seconds())) // 60
    if minutes < 1:
        return "under a minute"
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 24 * 60:
        return f"{minutes // 60}h {minutes % 60}m"
    return f"{minutes // (24 * 60)}d {minutes // 60 % 24}h"
