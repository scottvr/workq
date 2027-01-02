"""One module per subcommand. `workq.cli` finds them by listing this package.

A command module defines `register(subparsers)`. It adds its own parser and calls
`parser.set_defaults(run=function)`, where `function(args)` returns an exit status.
"""
import argparse
import functools
import sys

from workq import check_wait, leads, versioning
from workq.claims import MAINTAINER, ClaimsError, LostRace, Queue, retrying
from workq.github import GitHubError
from workq.visibility import escaped, say


def reporting_errors(run):
    """Make a command's `run` print a refusal or failure and return 1, without a traceback."""
    @functools.wraps(run)
    def wrapped(*args):
        try:
            return run(*args)
        except (ClaimsError, GitHubError) as error:
            say(f"workq: {error}", file=sys.stderr)
            return 1
    return wrapped


def add_minutes(parser, option, default, help):
    """Add an option for a length of time, in minutes. Without a default it is None if not given."""
    if default is not None:
        default = int(default.total_seconds() // 60)
        help += " (default %(default)s)"
    return parser.add_argument(option, type=_minutes, metavar="MINUTES", default=default, help=help)


def add_wait_arguments(parser, help):
    """Add `--wait`, which waits for checks, and `--timeout`, which says for how long at most.

    Returns what was added.
    """
    return (parser.add_argument("--wait", action="store_true", help=help),
            add_minutes(parser, "--timeout", None, "with --wait, how long to wait at most (default "
                        f"{check_wait.MINUTES})"))


def wait_minutes(args):
    """Return how many minutes `--wait` may take, or None without it."""
    if args.timeout and not args.wait:
        raise ClaimsError("--timeout needs --wait")
    return (args.timeout or check_wait.MINUTES) if args.wait else None


def for_leads(*actions):
    """Say in the command catalog that only leads may use these arguments and options.

    A command or action that is for leads as a whole sets `workq_lead_only` on its parser, and one
    that is only in part for leads says in `workq_lead_note` which part. This only describes what
    `leads.require` does. It checks nothing.
    """
    for action in actions:
        action.workq_lead_only = True


def add_stop_arguments(parser):
    """Add the arguments that `stop` needs."""
    parser.description = (f"{parser.prog.split()[-1].capitalize()} a task and print its record as "
                          "JSON. Run it in a clone of the repo.")
    parser.add_argument("task", metavar="TASK", help="the task ID, such as wq-3f9a1c2e")
    who = parser.add_mutually_exclusive_group(required=True)
    who.add_argument("--attempt", metavar="ID", help="your attempt ID, if you hold the task")
    for_leads(who.add_argument("--maintainer", action="store_true",
                               help="act as the maintainer, who may change any record"))
    parser.workq_lead_note = "--maintainer"
    parser.add_argument("--reason", required=True, type=text, help="why, in one sentence")


@reporting_errors
def stop(args, change):
    """Pause or release a task with `change`, a method of Queue."""
    if args.maintainer:
        queue = Queue(".")
        name = change.__name__
        leads.require(queue, f"workq {name} --maintainer",
                      f"A worker gives up its own task with `workq {name} TASK --attempt ID "
                      "--reason WHY`")
        seen = queue.load().claims.get(args.task)

        def attempt():
            try:
                return change(args.task, MAINTAINER, args.reason)
            except LostRace:
                # Nothing else protects a worker that has claimed or submitted it since.
                if queue.load().claims.get(args.task) != seen:
                    raise ClaimsError(f"{args.task} has just changed; look at it again") from None
                raise
    else:
        version = versioning.current_version()

        def attempt():
            return change(args.task, args.attempt, args.reason, worker_version=version)
    print(escaped(retrying(attempt).to_json()), end="")
    return 0


def text(value):
    """An argument that must say something."""
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be empty")
    return value.strip()


def _minutes(value):
    if not value.isdecimal() or not 0 < int(value) <= 60 * 24 * 365:
        raise argparse.ArgumentTypeError("must be a whole number of minutes, from 1 to a year")
    return int(value)
