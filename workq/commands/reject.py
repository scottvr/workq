"""`workq reject`: turn down a worker's pull request, as the maintainer."""
import argparse
import sys

from workq import leads
from workq.claims import Queue
from workq.commands import reporting_errors, text
from workq.github import PullRequests
from workq.rejecting import reject
from workq.visibility import escaped, say


def register(subparsers):
    parser = subparsers.add_parser(
        "reject", help="close a worker's pull request and free its task, as the maintainer",
        description="Put the reason on a worker's pull request, close it without merging, release "
                    "its task, and print the task's record as JSON. Run it in a clone of the repo. "
                    "If it fails, run it again to finish.")
    parser.add_argument("pr", metavar="PR", type=_number, help="the pull request's number")
    parser.add_argument("--reason", required=True, type=text,
                        help="why, for the pull request and the claim record")
    parser.add_argument("--pause", action="store_true",
                        help="pause the task, so that nobody retries until you release it")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None
    parser.workq_lead_only = True


@reporting_errors
def run(args):
    leads.require(Queue("."), "workq reject")
    claim = reject(Queue("."), PullRequests("."), args.pr, args.reason, pause=args.pause,
                   note=lambda message: say(f"workq: {message}", file=sys.stderr))
    print(escaped(claim.to_json()), end="")
    return 0


def _number(value):
    if not (value.isascii() and value.isdecimal() and int(value)):
        raise argparse.ArgumentTypeError("must be a pull request number, such as 12")
    return int(value)
