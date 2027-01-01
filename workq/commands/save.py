"""`workq save`: save work in progress on an attempt's branch."""
import sys

from workq import versioning
from workq.commands import reporting_errors, text
from workq.saving import save_work
from workq.visibility import escaped, say


def register(subparsers):
    parser = subparsers.add_parser(
        "save", help="save work in progress on the attempt's branch",
        description="Commit all changes that are not ignored, including new files, push the "
                    "attempt's branch without force, and renew the claim if less than half its "
                    "lease remains. It refuses obvious secrets, such as .env files or private "
                    "keys, without committing or pushing. Run it in the attempt's checkout; it "
                    "can be run again after a failure.")
    parser.add_argument("-m", dest="message", required=True, type=text, metavar="MESSAGE",
                        help="the commit message")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None


@reporting_errors
def run(args):
    claim = save_work(".", args.message, worker_version=versioning.current_version(),
                      note=lambda message: say(f"workq: {message}", file=sys.stderr))
    print(escaped(claim.to_json()), end="")
    return 0
