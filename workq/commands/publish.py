"""`workq publish`: add unchecked boxes to TASKS.md on the target branch by pull request."""
import sys

from workq import leads, publishing
from workq.claims import Queue
from workq.commands import add_wait_arguments, for_leads, reporting_errors, text, wait_minutes
from workq.visibility import say


def register(subparsers):
    parser = subparsers.add_parser(
        "publish", help="add unchecked boxes from a file to the target branch by pull request",
        description="Add the unchecked task boxes in FILE, or in standard input for `-`, to "
                    "TASKS.md on the current target branch through a pull request. Each box goes "
                    "under the heading above it in FILE, or under --section NAME; missing headings "
                    "are added at the end. Everything is checked first and any refusal is reported "
                    "with its line. If the default branch has .workq/templates/task.md, every box must "
                    "fill in the labelled lines it requires, and --form prints an empty task to "
                    "fill in. --dry-run prints the change and stops. --merge also merges the "
                    "pull request if GitHub allows it. --wait merges it too, once every check "
                    "is done, and says what is waited for; it stops at once if a check fails, "
                    "the head changes or the branch conflicts. Running it again carries on with an existing "
                    "pull request and never publishes a task twice.")
    parser.add_argument("file", nargs="?", metavar="FILE",
                        help="a Markdown file of tasks, or - for stdin")
    parser.add_argument("--form", action="store_true",
                        help="print an empty task from the template and change nothing")
    parser.add_argument("--section", metavar="NAME", type=text,
                        help="put every box under this heading instead of its heading in FILE")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the change and stop without publishing anything")
    for_leads(
        parser.add_argument("--merge", action="store_true",
                            help="also merge the pull request if GitHub allows it"),
        *add_wait_arguments(parser, "wait until the checks are done, then merge the pull request"))
    parser.set_defaults(run=run, usage_error=parser.error)
    parser.workq_mutates = True
    parser.workq_glance = None  # --form needs a template in the repo
    parser.workq_lead_note = "publishing, but not --form or --dry-run"


@reporting_errors
def run(args):
    if args.form:
        if (args.file is not None or args.section is not None or args.dry_run or args.merge
                or args.wait or args.timeout):
            args.usage_error("--form takes no FILE or other options")
        sys.stdout.write(publishing.form("."))
        return 0
    if args.file is None:
        args.usage_error("give FILE, or --form")
    minutes = wait_minutes(args)
    if not args.dry_run:
        leads.require(Queue("."), "workq publish",
                      "A worker suggests new tasks with `workq propose FILE`")
    result = publishing.publish(".", args.file, section=args.section, dry_run=args.dry_run,
                                merge=args.merge, wait=minutes,
                                note=lambda message: say(f"workq: {message}", file=sys.stderr))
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
