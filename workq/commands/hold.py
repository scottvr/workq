"""`workq hold`: reserve a task for a worker ID, end a hold, or list holds."""
import sys
from datetime import timedelta

from workq import holds, leads
from workq.claims import Queue
from workq.commands import add_minutes, for_leads, reporting_errors, text
from workq.tasks import shorten
from workq.visibility import say, to_json


def register(subparsers):
    parser = subparsers.add_parser(
        "hold", help="hold a task for a worker, or list holds",
        description="Without arguments, list the active holds. With TASK, hold that unclaimed "
                    "task for the worker IDs NAME and NAME-* for 24 hours or --minutes, or end "
                    "its hold with --end. Hold is an agreement between workers, not a lock.")
    for_leads(
        parser.add_argument("task", nargs="?", type=text, metavar="TASK",
                            help="the task ID, its name in parentheses, or the start of its text"),
        parser.add_argument("--for", dest="for_", type=text, metavar="NAME",
                            help="the worker ID to hold the task for"),
        parser.add_argument("--end", action="store_true", help="end the task's hold"),
        add_minutes(parser, "--minutes", None,
                    "how long to hold it, in minutes (default 1440, one day)"))
    parser.add_argument("--json", action="store_true",
                        help="print the active holds as JSON; not with TASK")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = []
    parser.workq_lead_note = "holding a task or ending a hold"


@reporting_errors
def run(args):
    if args.task is None:
        if args.for_ is not None or args.end or args.minutes is not None:
            raise holds.HoldError("a task is needed with --for, --end or --minutes")
        active = holds.list_holds(Queue("."))
        if args.json:
            print(to_json({"holds": [hold.to_data() for hold in active]}))
        else:
            _list(active)
        return 0
    if args.json:
        raise holds.HoldError("--json only goes with the list of holds, without TASK")
    if args.end and args.for_ is not None:
        raise holds.HoldError("use either --for NAME or --end, not both")
    if args.end and args.minutes is not None:
        raise holds.HoldError("--minutes only goes with --for")
    if not args.end and args.for_ is None:
        raise holds.HoldError("say --for NAME to hold the task, or --end to end its hold")
    leads.require(Queue("."), "workq hold")
    if not args.end:
        minutes = args.minutes if args.minutes is not None else holds.DEFAULT_MINUTES
        hold = holds.add_hold(Queue("."), args.task, args.for_, minutes)
        say(f"held {args.task} for {hold.worker} until "
              f"{hold.expires_at.strftime('%Y-%m-%dT%H:%M:%SZ')}")
        return 0
    hold = holds.end_hold(Queue("."), args.task)
    say(f"ended hold on {hold.task or shorten(hold.text)}")
    return 0


def _list(active):
    if not active:
        say("no holds")
        return
    for hold in active:
        label = hold.task or shorten(hold.text)
        say(f"{label}: held for {hold.worker} until "
              f"{hold.expires_at.strftime('%Y-%m-%dT%H:%M:%SZ')} ({shorten(hold.text)})")
