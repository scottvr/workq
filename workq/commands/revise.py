"""`workq revise`: ask a worker for changes to a submitted pull request."""
import argparse

from workq import leads, revising
from workq.claims import Queue
from workq.commands import reporting_errors, text
from workq.visibility import escaped


def register(subparsers):
    parser = subparsers.add_parser(
        "revise", help="ask a worker for changes to a submitted pull request",
        description="Record a request for changes in the claim of PR's submitted attempt and "
                    "comment it on the pull request. The task stays submitted; the worker pushes "
                    "to the same branch and answers with `workq submit --answers ID`. Refuses when "
                    "no claim record names the pull request, or when it is merged or closed. "
                    "Running it again after a failure asks only once.")
    parser.add_argument("pr", type=_number, metavar="PR", help="the pull request number")
    parser.add_argument("--reason", required=True, type=text,
                        help="what the worker should change")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None
    parser.workq_lead_only = True


def _number(value):
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive pull request number") from None
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive pull request number")
    return number


@reporting_errors
def run(args):
    leads.require(Queue("."), "workq revise")
    claim = revising.revise(".", args.pr, args.reason)
    print(escaped(claim.to_json()), end="")
    return 0
