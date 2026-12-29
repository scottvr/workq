"""`workq sprint`: open and close a sprint, as the maintainer."""
import sys

from workq.claims import TIME_FORMAT, Queue
from workq.commands import reporting_errors, text
from workq.github import PullRequests, Repo
from workq.sprints import close_sprint, open_sprint

UNFINISHED = 3


def register(subparsers):
    parser = subparsers.add_parser(
        "sprint", help="open or close a sprint, as the maintainer",
        description="A sprint is a batch of tasks that reaches the default branch as one pull "
                    "request. Run these in a clone of the repo. If one fails, run it again to "
                    "finish.")
    actions = parser.add_subparsers(title="actions", metavar="ACTION", required=True)
    opening = actions.add_parser(
        "open", help="start a sprint and send new work to it",
        description="Create sprint/NAME from the default branch, protect it the same way, and make "
                    "it the target of new claims. This needs admin access on GitHub.")
    opening.add_argument("name", metavar="NAME", help="a name no sprint has used before")
    opening.set_defaults(run=run_open)
    closing = actions.add_parser(
        "close", help="stop new work and open the sprint's pull request",
        description="Stop new claims, then list what is still claimed or submitted and exit with "
                    f"status {UNFINISHED}. Once nothing is, merge the default branch and the "
                    "sprint on a branch named sprint-close/NAME, run the tests there, and open the "
                    "pull request to the default branch. Merging it is up to you.")
    closing.add_argument("--test", required=True, type=text, metavar="COMMAND",
                         help="the shell command that runs the repo's tests. It runs on this "
                              "machine, in a temporary checkout")
    closing.set_defaults(run=run_close)


@reporting_errors
def run_open(args):
    branch = open_sprint(Queue("."), PullRequests("."), Repo("."), args.name, _note)
    print(f"new work goes to {branch}; publish its tasks in TASKS.md there")
    return 0


@reporting_errors
def run_close(args):
    result = close_sprint(Queue("."), PullRequests("."), args.test, _note)
    if result.unfinished:
        print(f"{result.branch} takes no new claims. Run this again when these have finished:")
        for claim in result.unfinished:
            _show(claim)
        return UNFINISHED
    if result.merged:
        print(f"{result.branch} is closed and was merged as PR {result.pr}")
    elif result.pr:
        print(f"{result.branch} is ready to review as PR {result.pr}")
    else:
        print(f"{result.branch} is closed. It has nothing to deliver")
    return 0


def _show(claim):
    if claim.state == "submitted":
        print(f"  {claim.task}: PR {claim.pr} by {claim.worker} is not merged. If it was closed, "
              "release or pause the task")
    elif claim.expired():
        print(f"  {claim.task}: the claim by {claim.worker} has expired. To give up on it, run "
              f"`workq release {claim.task} --maintainer --reason WHY`")
    else:
        print(f"  {claim.task}: claimed by {claim.worker} until "
              f"{claim.expires_at.strftime(TIME_FORMAT)}")


def _note(message):
    print(message, file=sys.stderr, flush=True)
