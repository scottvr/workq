"""`workq sprint`: list sprints, and open and close one, as the maintainer."""
import sys

from workq import leads
from workq.claims import TIME_FORMAT, Queue
from workq.commands import reporting_errors, text
from workq.github import PullRequests, Repo
from workq.sprints import (close_sprint, deliver_sprint, end_sprint, list_sprints, open_sprint,
                           sync_sprint)
from workq.status import BLOCKED, WAITING
from workq.table import print_table
from workq.visibility import say, to_json

UNFINISHED = 3


def register(subparsers):
    parser = subparsers.add_parser(
        "sprint", help="show sprints, or open or close one, as the maintainer",
        description="A sprint is a batch of tasks that reaches the default branch as one pull "
                    "request. Without an action, show the open sprint with how many of its tasks "
                    "are in each state, a closing one with what it is waiting for, and past ones "
                    "with their pull requests, the latest opened first. That changes nothing. If "
                    "pull requests cannot be checked, it shows the rest and exits with status 1. "
                    "Run these in a clone of the repo. If an action fails, run it again to finish.")
    parser.add_argument("--reverse", action="store_true", help="show the oldest past sprint first")
    form = parser.add_mutually_exclusive_group()
    form.add_argument("--json", action="store_true", help="print the same facts as JSON")
    form.add_argument("--table", action="store_true",
                      help="print one line per sprint, cut to the width of a terminal")
    parser.set_defaults(run=run_list, parser=parser, action=None)
    parser.workq_mutates = False
    parser.workq_glance = ["--table"]
    actions = parser.add_subparsers(title="actions", metavar="ACTION", dest="action")
    opening = actions.add_parser(
        "open", help="start a sprint and send new work to it",
        description="Create sprint/NAME from the default branch, protect it the same way, and make "
                    "it the target of new claims. While the pull request that delivers the last "
                    "sprint is still open, the new one starts at that request's head instead. "
                    "This needs admin access on GitHub, which "
                    "only the project's lead needs and a worker does not.")
    opening.add_argument("name", metavar="NAME", help="a name no sprint has used before")
    opening.set_defaults(run=run_open)
    opening.workq_mutates = True
    opening.workq_lead_only = True
    closing = actions.add_parser(
        "close", help="stop new work and open the sprint's pull request",
        description="Stop new claims, then list what is still claimed or submitted and exit with "
                    f"status {UNFINISHED}. Once nothing is, merge the default branch and the "
                    "sprint on a branch named sprint-close/NAME, run the tests there, and open the "
                    "pull request to the default branch. Merging it is up to you: use a merge "
                    "commit, not a squash.")
    closing.add_argument("--test", required=True, type=text, metavar="COMMAND",
                         help="the shell command that runs the repo's tests. It runs on this "
                              "machine, in a temporary checkout, with sh or, on Windows, cmd.exe")
    closing.set_defaults(run=run_close)
    closing.workq_mutates = True
    closing.workq_lead_only = True
    delivery = actions.add_parser(
        "deliver", help="preview or merge a closed sprint and sync the next one",
        description="Show the delivery and where it goes. With --yes, wait for checks, merge "
                    "with a merge commit and verify its files against the delivery head. If the "
                    "next sprint is open, bring the default branch into it the same way. "
                    "Allow up to an hour per pull request. Run again after a failure.")
    delivery.add_argument("--yes", action="store_true", help="carry out the delivery")
    delivery.set_defaults(run=run_deliver)
    delivery.workq_mutates = True
    delivery.workq_lead_only = True
    syncing = actions.add_parser(
        "sync", help="bring the default branch into the open sprint",
        description="Open a pull request that brings the default branch into the open sprint, "
                    "with any late fixes of the last delivery. It is needed when `workq sprint` "
                    "says so. Merge it with a merge commit. If the last delivery was squashed, "
                    "the pull request makes up for that. Running it again while the pull request "
                    "is open changes nothing.")
    syncing.set_defaults(run=run_sync)
    syncing.workq_mutates = True
    syncing.workq_lead_only = True
    ending = actions.add_parser(
        "end", help="make the default branch the target again",
        description="Make the default branch the target for new claims again after a sprint has "
                    "closed and been delivered. Refuses while a sprint is open or while its work "
                    "has not been delivered, and says what to do first. Running it again changes "
                    "nothing.")
    ending.workq_mutates = True
    ending.workq_lead_only = True
    ending.set_defaults(run=run_end)


@reporting_errors
def run_list(args):
    sprints = list_sprints(Queue("."), PullRequests("."), reverse=args.reverse)
    if args.json:
        print(to_json(sprints.to_data()))
    elif args.table:
        _show_table(sprints)
    else:
        _show_sprints(sprints)
    if sprints.github_error:
        say(f"workq: pull requests were not all checked: {sprints.github_error}",
              file=sys.stderr)
        return 1
    return 0


@reporting_errors
def run_open(args):
    _refuse_list_options(args)
    leads.require(Queue("."), "workq sprint open")
    branch = open_sprint(Queue("."), PullRequests("."), Repo("."), args.name, _note)
    say(f"new work goes to {branch}; publish its tasks in TASKS.md there")
    return 0


@reporting_errors
def run_close(args):
    _refuse_list_options(args)
    leads.require(Queue("."), "workq sprint close")
    result = close_sprint(Queue("."), PullRequests("."), args.test, _note)
    if result.unfinished:
        say(f"{result.branch} takes no new claims. Run this again when these have finished:")
        for claim in result.unfinished:
            _show(claim)
        say("Once it is delivered, run `workq sprint end` to make the default branch the "
              "target again.")
        return UNFINISHED
    if result.merged:
        say(f"{result.branch} is closed and was merged as PR {result.pr}")
    elif result.pr:
        say(f"{result.branch} is ready to review as PR {result.pr}")
    else:
        say(f"{result.branch} is closed. It has nothing to deliver")
    say("Run `workq sprint end` to make the default branch the target again.")
    return 0


@reporting_errors
def run_deliver(args):
    _refuse_list_options(args)
    queue = Queue(".")
    leads.require(queue, "workq sprint deliver")
    deliver_sprint(queue, PullRequests("."), args.yes, say, _note)
    return 0


@reporting_errors
def run_sync(args):
    _refuse_list_options(args)
    leads.require(Queue("."), "workq sprint sync")
    number = sync_sprint(Queue("."), PullRequests("."), _note)
    if number:
        say(f"PR {number} brings the default branch into the open sprint")
    return 0


@reporting_errors
def run_end(args):
    _refuse_list_options(args)
    leads.require(Queue("."), "workq sprint end")
    branch = end_sprint(Queue("."), PullRequests("."), _note)
    say(f"new work goes to {branch}")
    return 0


def _refuse_list_options(args):
    if args.reverse or args.json or args.table:
        args.parser.error(f"--reverse, --json and --table do not go with {args.action}")


def _show_open(sprints):
    if sprints.open:
        say(f"open: {_opened(sprints.open)}")
        say(f"  {_counts(sprints.open)}")
    elif not (sprints.closing or sprints.past):
        say("there has never been a sprint")
    elif sprints.target and not sprints.target.startswith("sprint/") and not sprints.closing:
        say(f"no sprint is open; new work goes to {sprints.target} (the default branch)")
    else:
        say("no sprint is open")


def _show_sprints(sprints):
    _show_open(sprints)
    if sprints.closing:
        say(f"\nclosing: {_opened(sprints.closing)}")
        _show_waiting(sprints.closing.waiting)
    for sprint in sprints.delivering:
        say(f"\ndelivering: {_opened(sprint)}: {_pulls(sprint, sprints)}")
        say("  waiting for it to be merged, with a merge commit, or closed")
    _show_advice(sprints)
    if sprints.past:
        say("\npast:")
        for sprint in sprints.past:
            say(f"  {_opened(sprint)}: {_pulls(sprint, sprints)}")


def _show_table(sprints):
    rows = [(state, sprint.branch, f"{sprint.opened_at:%Y-%m-%d}", _pulls(sprint, sprints))
            for state, some in (("open", [sprints.open]), ("closing", [sprints.closing]),
                                ("delivering", sprints.delivering),
                                ("past", sprints.past))
            for sprint in some if sprint]
    if not sprints.open:
        _show_open(sprints)
        if not rows:
            return
        say()
    print_table(("STATE", "SPRINT", "OPENED", "PULL REQUESTS"), rows, cut=("PULL REQUESTS",))
    if sprints.open:
        say(f"\n{sprints.open.branch}: {_counts(sprints.open)}")
    if sprints.closing:
        say(f"\n{sprints.closing.branch}:")
        _show_waiting(sprints.closing.waiting)
    _show_advice(sprints)


def _show_advice(sprints):
    if sprints.advice:
        say()
    for line in sprints.advice:
        say(f"to do: {line}")


def _counts(sprint):
    # Every task is in one of these. Few sprints have waiting or blocked ones.
    return ", ".join(f"{count} {state}" for state, count in sprint.tasks.items()
                     if count or state not in (WAITING, BLOCKED))


def _pulls(sprint, sprints):
    return ", ".join(map(_pull, sprint.pulls)) or (
        "pull request unknown" if sprints.github_error else "no pull request")


def _show_waiting(waiting):
    if waiting is None:
        say("  what it is waiting for is unknown")
    elif waiting.unfinished:
        say("  waiting for these to finish, then for `workq sprint close` to be run again:")
        for claim in waiting.unfinished:
            _show(claim)
    elif waiting.pr:
        say(f"  waiting for PR {waiting.pr} to be merged or closed")
    else:
        say("  waiting for `workq sprint close` to be run again, to open its pull request")


def _opened(sprint):
    return f"{sprint.branch}, opened {sprint.opened_at:%Y-%m-%d}"


def _pull(pull):
    if pull.state == "closed":
        return f"PR {pull.number} closed without merging"
    return f"PR {pull.number} {pull.state}" + (f" {pull.merged_at:%Y-%m-%d}" if pull.merged_at
                                               else "")


def _show(claim):
    if claim.state == "submitted":
        say(f"  {claim.task}: PR {claim.pr} by {claim.worker} is not merged. If it was closed, "
              "release or pause the task")
    elif claim.expired():
        say(f"  {claim.task}: the claim by {claim.worker} has expired. To give up on it, run "
              f"`workq release {claim.task} --maintainer --reason WHY`")
    else:
        say(f"  {claim.task}: claimed by {claim.worker} until "
              f"{claim.expires_at.strftime(TIME_FORMAT)}")


def _note(message):
    say(message, file=sys.stderr, flush=True)
