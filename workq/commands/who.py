"""`workq who`: show who is in the queue and what each of them is working on."""
import argparse
import sys
from datetime import timedelta

from workq.claims import Queue
from workq.commands import reporting_errors
from workq.commands.status import length
from workq.github import PullRequests
from workq.tasks import shorten
from workq.visibility import say, to_json
from workq.who import CHANGES_REQUESTED, RECENT, WORKING, who_is_here

_DONE = {"claimed": "claimed {task}", "renewed": "renewed {task}",
         "submitted": "submitted {task} as PR {pr}",
         "answered": "answered the changes requested to PR {pr} ({task})",
         "paused": "paused {task}", "released": "released {task}",
         "changes-requested": "requested changes to PR {pr} ({task})",
         "rejected": "rejected PR {pr} ({task})",
         "handed-over": "handed over PR {pr} ({task})"}


def register(subparsers):
    hours = int(RECENT.total_seconds() // 3600)
    parser = subparsers.add_parser(
        "who", help="show who is in the queue and what each is working on",
        description="List everyone who changed the queue recently, the latest first, with the "
                    "worker ID, the GitHub login behind it if it is known, what they did last and "
                    "when. A worker that holds a task is listed however long ago that was, with "
                    "the task and whether it is being worked on, waits for review or has changes "
                    "requested. Somebody who changed the queue other than as a worker, such as a "
                    "maintainer who requested changes or opened a sprint, is listed without a "
                    "worker ID. A worker that only waits for a task is not listed, because the "
                    "queue does not know about it. Worker IDs are not checked against GitHub: the "
                    "login is that of whoever opened the worker's latest pull request or, without "
                    "one, of the author of its last change. Run it in a clone of the repo. It "
                    "changes nothing. If GitHub cannot be reached, it shows the rest and exits "
                    "with status 1.")
    parser.add_argument("--hours", type=_hours, default=hours, metavar="N",
                        help="how many hours back to look (default %(default)s)")
    parser.add_argument("--reverse", action="store_true",
                        help="list whoever did something longest ago first")
    parser.add_argument("--json", action="store_true", help="print the same facts as JSON")
    parser.set_defaults(run=run)
    parser.workq_mutates = False
    parser.workq_glance = []
    parser.workq_overview = 2


@reporting_errors
def run(args):
    found = who_is_here(Queue("."), PullRequests("."), recent=timedelta(hours=args.hours),
                        reverse=args.reverse)
    if args.json:
        print(to_json(found.to_data()))
    else:
        _show(found, args.hours)
    if found.github_error:
        say(f"workq: pull requests and logins were not all checked: {found.github_error}",
            file=sys.stderr)
        return 1
    return 0


def _show(found, hours):
    if not found.people:
        say(f"nobody changed the queue in the last {hours} hours, and no worker holds a task")
    for person in found.people:
        login = f"GitHub login {person.login or 'unknown'}"
        who = (f"{person.worker} ({login})" if person.worker
               else f"{person.name} ({login}, not as a worker)")
        last = person.last
        done = _DONE.get(last.kind, "{message}").format(task=last.task, pr=last.pr,
                                                        message=last.message)
        say(f"{who}: {done}, {length(found.checked_at - last.time)} ago")
        for held in person.holds:
            say(f"  {_state(held, found.checked_at)}: {held.claim.task} {shorten(held.claim.text)}")


def _state(held, now):
    claim = held.claim
    if held.state == WORKING:
        late = f", but the claim expired {length(now - claim.expires_at)} ago"
        return "working on it" + (late if held.expired else "")
    state = "changes requested" if held.state == CHANGES_REQUESTED else "waiting for review"
    return f"{state}, PR {claim.pr}" + (", which was closed without merging" if held.closed else "")


def _hours(value):
    if not value.isdecimal() or not 0 < int(value) <= 24 * 365:
        raise argparse.ArgumentTypeError("must be a whole number of hours, from 1 to a year")
    return int(value)
