"""`workq handover`: let another worker continue a submitted task, as the maintainer."""
import sys

from workq import leads
from workq.claims import Queue
from workq.commands import reporting_errors, text
from workq.commands.reject import _number
from workq.github import PullRequests
from workq.handing_over import hand_over
from workq.visibility import escaped, say


def register(subparsers):
    parser = subparsers.add_parser(
        "handover", help="let another worker continue a submitted task, as the maintainer",
        description="Put the reason on a worker's pull request, free its task for an attempt that "
                    "continues the work, and print the task's record as JSON. The pull request "
                    "stays open until `workq submit` of the next attempt has opened its own. It "
                    "does not count as a rejection. Run it in a clone of the repo. If it fails, "
                    "run it again to finish.")
    parser.add_argument("pr", metavar="PR", type=_number, help="the pull request's number")
    parser.add_argument("--reason", required=True, type=text,
                        help="why, for the pull request and the claim record")
    parser.add_argument("--for", dest="worker", metavar="ID", type=text,
                        help="hold the task for this worker ID for 24 hours")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None
    parser.workq_lead_only = True


@reporting_errors
def run(args):
    queue = Queue(".")
    leads.require(queue, "workq handover")
    claim = hand_over(queue, PullRequests("."), args.pr, args.reason, by=leads.login(),
                      worker=args.worker,
                      note=lambda message: say(f"workq: {message}", file=sys.stderr))
    print(escaped(claim.to_json()), end="")
    return 0
