"""`workq review`: gather what a maintainer needs to judge a pull request."""
import json

from workq import reviewing
from workq.commands import reporting_errors
from workq.visibility import say

WARNING = ("With --test COMMAND, runs COMMAND in the merged temporary checkout. This runs the "
           "pull request's code on this machine.")


def register(subparsers):
    parser = subparsers.add_parser(
        "review", help="gather what a maintainer needs to judge a pull request",
        description="Print a pull request's task, worker, attempt, files changed, GitHub check "
                    "results, worker report, whether it still merges cleanly into its target, and "
                    "whether the target has moved since the checks ran. PR may also be a task ID. "
                    "The merge is tried in a temporary checkout, which is removed afterwards. It "
                    "changes nothing on GitHub, in the queue or in the current checkout, and does "
                    f"not merge. {WARNING} It warns when the pull request changes .github/, "
                    "AGENTS.md, CLAUDE.md, or boxes in TASKS.md other than its own, or if the "
                    "worker's workq is older than the task asks for, or unknown. --diff adds "
                    "the whole diff; --json gives the same facts. With --test, one line says whether "
                    "COMMAND passed, its exit status and how long it took, followed by the last "
                    "5 lines of its output, or 40 if it failed. The whole output is kept in a "
                    "file outside the checkout, which the report names, and is in --json. It exits with 1 if a component "
                    "cannot be read, or if --test was given and its command failed or could not "
                    "run because of a conflict.")
    parser.add_argument("pull", metavar="PR",
                        help="a pull request number, or a task ID, such as wq-3f9a1c2e")
    parser.add_argument("--diff", action="store_true", help="include the whole diff")
    parser.add_argument("--test", metavar="COMMAND",
                        help="run COMMAND in the merged temporary checkout; this runs the pull "
                             "request's code on this machine")
    parser.add_argument("--json", action="store_true", help="print the same facts as JSON")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = None


@reporting_errors
def run(args):
    result = reviewing.review(".", args.pull, diff=args.diff, test_command=args.test)
    if args.json:
        print(json.dumps(result.to_data(), indent=2, ensure_ascii=False))
    else:
        say(reviewing.format_review(result))
    failed_test = result.test is not None and result.test.exit_code != 0
    return 1 if result.errors or failed_test else 0
