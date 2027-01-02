"""`workq tidy`: move finished tasks out of TASKS.md in a repo without an open sprint."""
import sys

from workq import leads
from workq.claims import Queue
from workq.commands import reporting_errors
from workq.completed import tidy
from workq.github import PullRequests
from workq.sprints import check_no_sprint
from workq.visibility import say


def register(subparsers):
    parser = subparsers.add_parser(
        "tidy", help="move finished tasks to COMPLETED.md, as the maintainer",
        description="Open a pull request to the default branch that moves finished tasks from "
                    "TASKS.md to COMPLETED.md. Merging it is up to you. While a sprint is open, "
                    "use `workq sprint close`, which does the same. Run it in a clone of the repo. "
                    "If it fails, run it again to finish.")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None
    parser.workq_lead_only = True


@reporting_errors
def run(args):
    queue, pulls = Queue("."), PullRequests(".")
    leads.require(queue, "workq tidy")

    def check(snapshot, default):
        check_no_sprint(queue, pulls, snapshot, default, _note)
    result = tidy(queue, pulls, check, _note)
    if result.already_open:
        say(f"PR {result.pr} already moves finished tasks. Merge or close it, then run this "
              "again for any that finished later")
    elif result.pr:
        say(f"PR {result.pr} moves these finished tasks: "
              f"{', '.join(task.id for task in result.moved)}")
    else:
        say("no finished tasks to move")
    return 0


def _note(message):
    say(message, file=sys.stderr, flush=True)
