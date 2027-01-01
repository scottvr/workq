"""`workq submit`: deliver a finished task as a pull request."""
import sys

from workq import versioning
from workq.commands import reporting_errors
from workq.submitting import NotReady, submit_task
from workq.visibility import escaped, say


def register(subparsers):
    parser = subparsers.add_parser(
        "submit", help="open the pull request for a task you have finished",
        description="Check the task's box, push the attempt's branch, open its pull request, "
                    "record it, and print the record as JSON. Commit your work first, with every "
                    "step checked, and run this in the attempt's checkout. If it fails, fix the "
                    "cause and run it again: it picks up where it stopped. If the maintainer has "
                    "asked for changes, it prints the request and stops, unless --answers names "
                    "that request.")
    parser.add_argument("task", metavar="TASK", help="the task ID, such as wq-3f9a1c2e")
    parser.add_argument("--attempt", required=True, metavar="ID", help="your attempt ID")
    parser.add_argument("--description", default="-", metavar="FILE",
                        help="what the pull request should say, in Markdown, from a file outside "
                             "the checkout (default: standard input). The IDs are added to it")
    parser.add_argument("--answers", metavar="ID",
                        help="the change request you have dealt with, such as rv-9b94a850, to "
                             "mark it answered")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None


@reporting_errors
def run(args):
    claim = submit_task(".", args.task, args.attempt,
                        lambda: _read(args.description), answers=args.answers,
                        worker_version=versioning.current_version(),
                        note=lambda message: say(f"workq: {message}", file=sys.stderr))
    print(escaped(claim.to_json()), end="")
    return 0


def _read(path):
    try:
        if path == "-":
            return sys.stdin.read()
        with open(path, encoding="utf-8") as file:
            return file.read()
    except (OSError, ValueError) as error:
        raise NotReady(f"cannot read the description: {error}") from error
