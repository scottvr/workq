"""`workq merge`: merge a worker's pull request after checking it."""
import argparse
import re
import sys

from workq import leads, merging
from workq.claims import Queue
from workq.commands import add_wait_arguments, reporting_errors, wait_minutes
from workq.github import PullRequests
from workq.visibility import say

WARNING = ("With --test COMMAND, runs COMMAND in the merged temporary checkout. This runs the "
           "pull request's code on this machine.")


def register(subparsers):
    parser = subparsers.add_parser(
        "merge", help="merge a worker's pull request after checking it",
        description="Squash-merge pull request PR into its target, only if its head is still "
                    "the commit SHA. With --merge-commit, make a merge commit instead, which "
                    "keeps the branch's history, such as that of a long-lived branch brought in; "
                    "refuse if the repo does not allow merge commits. "
                    "Refuse, with the reason, if a check failed or is pending, "
                    "the branch conflicts with its target, no claim record names the pull "
                    "request, or TASKS.md changes anything but the task's own box, steps and "
                    "ID. Also refuse if the target has moved since the checks ran, unless "
                    f"--test COMMAND passes on the merged result and the target has not moved "
                    f"again meanwhile. Skipped checks count as passed, and a repo without checks "
                    f"is told so, not refused. A worker's workq that is older than the task "
                    f"asks for, or unknown, gives a warning only. With --wait, first wait until every "
                    f"check is done, and say what is waited for. It then goes on as without it, "
                    f"and stops at once if a check fails, the head changes or the branch "
                    f"conflicts. {WARNING}")
    parser.add_argument("pull", metavar="PR", type=_number, help="the pull request's number")
    parser.add_argument("--commit", required=True, type=_commit, metavar="SHA",
                        help="the exact head commit SHA you tested")
    parser.add_argument("--test", metavar="COMMAND",
                        help="run COMMAND on the merged result; this runs the pull request's "
                             "code on this machine")
    parser.add_argument("--merge-commit", action="store_true",
                        help="keep the branch's history with a merge commit, instead of "
                             "squashing; the checks are the same")
    add_wait_arguments(parser, "wait until the checks are done, then merge")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None
    parser.workq_lead_only = True


def _number(value):
    if not (value.isascii() and value.isdecimal() and int(value)):
        raise argparse.ArgumentTypeError("must be a pull request number, such as 12")
    return int(value)


def _commit(value):
    if not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", value):
        raise argparse.ArgumentTypeError("must be a full commit SHA")
    return value.lower()


@reporting_errors
def run(args):
    minutes = wait_minutes(args)
    leads.require(Queue("."), "workq merge")
    target = merging.merge(
        Queue("."), PullRequests("."), args.pull, args.commit, test_command=args.test,
        merge_commit=args.merge_commit, wait=minutes,
        note=lambda message: say(f"workq: {message}", file=sys.stderr))
    say(f"Merged PR {args.pull} into {target} at {args.commit}")
    return 0
