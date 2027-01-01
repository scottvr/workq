"""`workq show`: look up finished tasks, or any one task, without changing anything."""
import argparse
import math
import re
import sys

from workq import standing, versioning
from workq import handing_over
from workq.claims import TIME_FORMAT, ClaimsError, Queue
from workq.commands import reporting_errors
from workq.github import PullRequests
from workq.showing import list_finished, show_task
from workq.table import print_table
from workq.tasks import shorten
from workq.visibility import say, to_json


def register(subparsers):
    parser = subparsers.add_parser(
        "show", help="list finished tasks, or show one task in full",
        description="List every finished task, latest first, with its ID, pull request, worker and "
                    "the UTC date it was merged. With an ID, show that task in full, finished or "
                    "not, with every attempt at it, oldest first, and then the repo's standing orders "
                    "if it has any. Anything without a date is at "
                    "the end. Run it in a clone of the repo. It changes nothing. If pull requests "
                    "cannot be checked, it shows the rest and exits with status 1.")
    parser.add_argument("task", metavar="ID", nargs="?", type=_task_id,
                        help="a task ID, such as wq-3f9a1c2e")
    parser.add_argument("--reverse", action="store_true",
                        help="list the oldest finished task first or, with an ID, the latest "
                             "attempt first")
    form = parser.add_mutually_exclusive_group()
    form.add_argument("--json", action="store_true", help="print the same facts as JSON")
    form.add_argument("--table", action="store_true",
                      help="print the list under a header, cut to the width of a terminal")
    parser.set_defaults(run=run, parser=parser)
    parser.workq_mutates = False
    parser.workq_glance = ["--table"]
    parser.workq_overview = 5


@reporting_errors
def run(args):
    if args.task and args.table:
        args.parser.error("--table is for the list and does not go with an ID")
    queue, pulls = Queue("."), PullRequests(".")
    if args.task:
        found = show_task(queue, pulls, args.task, reverse=args.reverse)
    else:
        found = list_finished(queue, pulls, reverse=args.reverse)
    if args.json:
        print(to_json(found.to_data()))
    elif args.task:
        _show_task(queue, found)
        _show_orders(queue)
    elif args.table:
        _show_table(found)
    else:
        _show_list(found)
    if found.github_error:
        missing = "" if args.task else ", so finished tasks without a box are missing"
        say(f"workq: pull requests were not all checked{missing}: {found.github_error}",
              file=sys.stderr)
        return 1
    return 0


def _show_list(listing):
    if not listing.tasks:
        say("no finished tasks")
    for task in listing.tasks:
        say(f"{_date(task.merged_at)}  {_pr(task.pr):10}  {task.id or 'no ID':11}  "
              f"{task.worker or 'worker unknown'}  {shorten(task.text)}")


def _show_table(listing):
    if not listing.tasks:
        say("no finished tasks")
        return
    print_table(("MERGED", "PR", "ID", "WORKER", "TASK"),
                [(f"{task.merged_at:%Y-%m-%d}" if task.merged_at else "-", task.pr or "-",
                  task.id or "-", task.worker or "-", shorten(task.text, math.inf))
                 for task in listing.tasks], cut=("TASK",))


def _show_task(queue, task):
    say(f"{task.id}: {task.state}")
    if task.reason:
        say(f"  {task.reason}")
    latest = max((attempt for attempt in task.attempts if attempt.claim),
                 key=lambda attempt: attempt.claimed_at, default=None)
    continued = handing_over.describe(queue, latest.claim) if latest else None
    if continued:
        say("\n" + continued)
    if task.finished:
        done = task.finished
        say(f"  {_pr(done.pr)}, {_date(done.merged_at)}, {done.worker or 'worker unknown'} "
              f"{versioning.version_text(done.version, claimed=done.version_claimed)}")
    if task.box:
        say(f"  box: {task.box.file} line {task.box.task.line} on {task.box.branch}")
    else:
        say("  box: none")
    if task.heading:
        say(f"  section: {' / '.join(task.heading)}")
    if task.minimum:
        say(f"  needs workq {task.minimum} or later")
    if task.version_warning:
        say(f"  warning: {task.version_warning}")
    steps = task.box.task.steps if task.box else ()
    say(f"\n{task.box.task.own_text if steps else task.text}")
    if steps:
        say("\nsteps:")
    for step in steps:
        say(f"  [{'x' if step.checked else ' '}] {step.text}")
    say("\nattempts:" if task.attempts else "\nno attempts")
    for attempt in task.attempts:
        _show_attempt(attempt)
    if task.unreadable:
        say(f"\nversions of its record that cannot be read: {task.unreadable}")


def _show_orders(queue):
    try:
        orders = standing.load(queue)
    except (ClaimsError, UnicodeDecodeError) as error:
        say(f"workq: warning: cannot read the standing orders in {standing.PATH}: {error}",
              file=sys.stderr)
        return
    if orders is None:
        return
    say(f"\nstanding orders, from {standing.PATH} on {orders.branch}:\n\n{orders.text}",
          flush=True)
    for warning in orders.warnings:
        say(f"workq: warning: {warning}", file=sys.stderr)


def _show_attempt(attempt):
    claim, pull = attempt.claim, attempt.pull
    version = versioning.version_text(versioning.reported_version(claim),
                                      claimed=bool(claim and claim.state == "claimed"))
    say(f"\n  {attempt.id} by {claim.worker if claim else 'an unknown worker'} {version}")
    if claim:
        say(f"    claimed: {attempt.claimed_at.strftime(TIME_FORMAT)}")
        changed = attempt.changed_at.strftime(TIME_FORMAT)
        if attempt.replaced:
            say(f"    last renewed: {changed}, then replaced by another attempt")
        elif claim.state == "claimed":
            say(f"    last renewed: {changed}")
            say(f"    lease ends: {claim.expires_at.strftime(TIME_FORMAT)}")
        else:
            say(f"    {claim.state}: {changed}")
        if claim.reason:
            say(f"    reason: {claim.reason}")
        say(f"    base: {claim.base[:12]}" + (f" on {claim.target}" if claim.target else ""))
    say(f"    branch: {attempt.branch}")
    if pull:
        when = f" {_date(pull.merged_at)}" if pull.merged_at else ""
        say(f"    PR {pull.number}: {pull.state}{when}")
    elif claim and claim.pr:
        say(f"    PR {claim.pr}")


def _pr(number):
    return f"PR {number}" if number else "PR unknown"


def _date(time):
    return time.strftime("%Y-%m-%d") if time else "no date   "


def _task_id(value):
    if not re.fullmatch(r"wq-[0-9a-f]{8}", value):
        raise argparse.ArgumentTypeError("must look like wq-3f9a1c2e")
    return value
