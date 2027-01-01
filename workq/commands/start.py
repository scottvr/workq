"""`workq start`: claim a task, or resume the one held, and give it a checkout."""
import os
import sys

from workq import handing_over, starting
from workq.claims import ClaimsError, Queue
from workq.commands import claim, reporting_errors
from workq.visibility import escaped, say


def register(subparsers):
    parser = subparsers.add_parser(
        "start", help="claim or resume a task and make its checkout",
        description="Claim a task, or resume the one you hold, by the same rules as `workq claim`, "
                    "and make its checkout in .workers/ID/attempts/ATTEMPT, on the attempt's "
                    "branch, at the work saved there or else at the claimed base. Print that "
                    "folder, and nothing else, on standard output; the claim record and the repo's "
                    "standing orders go to standard error. Run it in your clone of the repo. Run "
                    "again, it finds the same checkout and changes nothing in it. If the checkout "
                    "cannot be made, the claim stays: fix the cause and run it again. It exits as "
                    "`workq claim` does when nothing can be claimed.")
    claim.add_arguments(parser)
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None


@reporting_errors
def run(args):
    # Refuse what would stop the checkout before a task is taken.
    Queue(".").check_clone()
    root = starting.project_root(".")
    starting.check_place(root, args.worker)

    def show(record):
        print(escaped(record.to_json()), end="", file=sys.stderr, flush=True)

    def check_out(queue, record):
        stays = f"the claim on {record.task} stays; run the same command again to carry on"
        try:
            continued = handing_over.describe(queue, record)
            if continued:
                say(continued, file=sys.stderr, flush=True)
            claim.show_orders(queue)
            folder = starting.make_checkout(queue, root, record, note=_note)
        except (ClaimsError, OSError) as error:
            _note(f"workq: {error}\nworkq: {stays}")
            return 1
        except KeyboardInterrupt:
            _note(f"stopped: {stays}")
            return claim.INTERRUPTED
        _print_folder(folder)
        return 0

    return claim.take(args, show, check_out)


def _print_folder(folder):
    """Print the folder as it is, for a script to use, unlike what is written for a person."""
    try:
        print(folder, flush=True)
    except UnicodeEncodeError:  # the output's encoding cannot say it, so give the system's bytes
        sys.stdout.buffer.write(os.fsencode(folder) + b"\n")
        sys.stdout.buffer.flush()


def _note(message):
    say(message, file=sys.stderr)
