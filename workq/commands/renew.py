"""`workq renew`: keep a claim."""
from datetime import timedelta

from workq import versioning
from workq.claims import DEFAULT_LEASE, Queue, retrying
from workq.commands import add_minutes, reporting_errors
from workq.visibility import escaped


def register(subparsers):
    parser = subparsers.add_parser(
        "renew", help="keep a task you have claimed",
        description="Extend your lease from now, up to the attempt's deadline, and print the "
                    "record as JSON. If this fails because the task is no longer yours, stop work.")
    parser.add_argument("task", metavar="TASK", help="the task ID, such as wq-3f9a1c2e")
    parser.add_argument("--attempt", required=True, metavar="ID", help="your attempt ID")
    add_minutes(parser, "--lease", DEFAULT_LEASE, "how long the claim lasts from now")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None


@reporting_errors
def run(args):
    version = versioning.current_version()
    claim = retrying(lambda: Queue(".").renew(args.task, args.attempt,
                                              lease=timedelta(minutes=args.lease),
                                              worker_version=version))
    print(escaped(claim.to_json()), end="")
    return 0
