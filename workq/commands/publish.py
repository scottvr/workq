"""`workq publish`: add unchecked boxes to TASKS.md on the target branch by pull request."""
import sys

from workq import publishing
from workq.commands import reporting_errors, text


def register(subparsers):
    parser = subparsers.add_parser(
        "publish", help="add unchecked boxes from a file to the target branch by pull request",
        description="Add the unchecked task boxes in FILE, or in standard input for `-`, to "
                    "TASKS.md on the current target branch through a pull request. Each box goes "
                    "under the heading above it in FILE, or under --section NAME; missing headings "
                    "are added at the end. Everything is checked first and any refusal is reported "
                    "with its line. --dry-run prints the change and stops. --merge also merges the "
                    "pull request if GitHub allows it. Running it again carries on with an existing "
                    "pull request and never publishes a task twice.")
    parser.add_argument("file", metavar="FILE", help="a Markdown file of tasks, or - for stdin")
    parser.add_argument("--section", metavar="NAME", type=text,
                        help="put every box under this heading instead of its heading in FILE")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the change and stop without publishing anything")
    parser.add_argument("--merge", action="store_true",
                        help="also merge the pull request if GitHub allows it")
    parser.set_defaults(run=run)
    parser.workq_mutates = True


@reporting_errors
def run(args):
    result = publishing.publish(".", args.file, section=args.section, dry_run=args.dry_run,
                                merge=args.merge)
    if args.dry_run:
        sys.stdout.write(result.diff or "")
        return 0
    if result.merged:
        if result.already:
            print(f"already published in PR {result.pr} ({result.branch}); it is merged")
        else:
            print(f"published {result.count} task(s) as PR {result.pr} from {result.branch} and "
                  "merged it")
    elif result.already:
        print(f"PR {result.pr} for {result.branch} is already open")
    else:
        print(f"published {result.count} task(s) as PR {result.pr} from {result.branch}")
    return 0
