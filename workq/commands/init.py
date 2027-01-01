"""`workq init`: set up a repo, as the maintainer."""
import sys

from workq.claims import Queue
from workq.commands import reporting_errors
from workq.github import PullRequests, Repo
from workq.setting_up import plan_setup


def register(subparsers):
    parser = subparsers.add_parser(
        "init", help="set up a repo for workq, as the maintainer",
        description="Add the starter files, create the work-queue branch, and protect it and the "
                    "default branch. It checks what is missing, shows what it will do, and asks "
                    "before doing it. It overwrites no file and changes no existing protection. "
                    "If the default branch is protected, the files go into a pull request, and "
                    "merging it is up to you. Run it in a clone of the repo. This needs admin "
                    "access on GitHub, which only the project's lead needs and a worker does not. "
                    "If it fails, run it again to finish.")
    parser.add_argument("--yes", action="store_true", help="go ahead without asking")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None


@reporting_errors
def run(args):
    plan = plan_setup(Queue("."), PullRequests("."), Repo("."))
    for text in plan.done:
        print(f"already done: {text}")
    for text in plan.notes:
        print(f"note: {text}")
    if plan.steps:
        print("to do:")
        for number, step in enumerate(plan.steps, 1):
            print(f"  {number}. {step.text}")
        if not args.yes and not _agreed():
            print("nothing was changed")
            return 1
        for number, step in enumerate(plan.steps, 1):
            told = step.run()
            print(f"done: {number}" + (f". {told}" if told else ""), flush=True)
    if plan.pr:
        print(f"Merge PR {plan.pr} to finish. Workers find no tasks until then")
    else:
        print(f"This repo is set up. Workers take their tasks from TASKS.md on {plan.default}")
    return 0


def _agreed():
    if sys.stdin.isatty():
        try:
            return input("Go ahead? [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:  # Windows says that NUL is a terminal
            print()
    print("workq: to go ahead without a terminal, add --yes", file=sys.stderr)
    return False
