"""`workq check-setup`: show what a worker needs to start, without changing anything."""
import json

from workq import checking
from workq.commands import reporting_errors


def register(subparsers):
    parser = subparsers.add_parser(
        "check-setup", help="check that this machine and clone are ready for workq",
        description="Run every check from the start of docs/BOOTSTRAP.md: Git and Python "
                    "versions, a Git name and email, gh and its login, whether Git can use that "
                    "login, write access to the repository, and whether the clone is set up for "
                    "workq. Print one line per check, with the command or step that fixes "
                    "anything missing. Nothing is changed locally or on GitHub, and no token is "
                    "printed. Exit with 0 if a worker can start, or 1 if not. --json prints the "
                    "same facts as JSON.")
    parser.add_argument("--json", action="store_true", help="print the same facts as JSON")
    parser.set_defaults(run=run)
    parser.workq_mutates = False
    parser.workq_glance = []


@reporting_errors
def run(args):
    checks = checking.check_setup(".")
    if args.json:
        print(json.dumps(checking.to_data(checks), indent=2, ensure_ascii=False))
    else:
        for check in checks:
            print(check.line())
    return 0 if all(check.ok for check in checks) else 1
