"""`workq propose`: suggest tasks in a GitHub issue without publishing them."""
import argparse
import sys

from workq import proposing
from workq.commands import reporting_errors


def register(subparsers):
    parser = subparsers.add_parser(
        "propose", help="suggest tasks in a GitHub issue, or list and show proposals",
        description="With FILE, or - for standard input, check the unchecked boxes as `workq "
                    "publish` does and open one GitHub issue that holds them. It never changes "
                    "TASKS.md, and running it again reuses the issue instead of opening a second. "
                    "Without FILE, list open proposals with their authors and whether they may "
                    "write to the repo. With --show N, print the boxes of issue N safely so they "
                    "can be edited or passed to `workq publish -`.")
    parser.add_argument("file", nargs="?", metavar="FILE",
                        help="a Markdown file of tasks, or - for stdin")
    parser.add_argument("--show", type=_number, metavar="N",
                        help="print the boxes of proposal issue N")
    parser.set_defaults(run=run)
    parser.workq_mutates = True
    parser.workq_glance = []


def _number(value):
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive issue number") from None
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive issue number")
    return number


@reporting_errors
def run(args):
    if args.show is not None and args.file is not None:
        raise proposing.ProposeError("give either FILE or --show N, not both")
    if args.show is not None:
        issue, may_write = proposing.proposal_issue(".", args.show)
        print(f"proposal #{issue.number} by {proposing.safe_line(issue.author)} "
              f"({proposing.access_label(may_write)})", file=sys.stderr)
        text = proposing.safe_body(proposing.proposal_text(issue))
        sys.stdout.write(text)
        if not text.endswith("\n"):
            sys.stdout.write("\n")
        return 0
    if args.file is None:
        proposals = proposing.list_proposals(".")
        if not proposals:
            print("no open proposals")
            return 0
        for item in proposals:
            print(f"#{item.number}  {item.author} ({proposing.access_label(item.may_write)})  "
                  f"{item.kind}  {item.title}")
        return 0
    result = proposing.propose(".", args.file)
    if result.closed:
        print(f"proposal issue #{result.number} was closed; not opening another")
    elif result.already:
        if result.edited:
            print(f"proposal already open as issue #{result.number}; its text has been edited, "
                  "so it was left alone")
        else:
            print(f"proposal already open as issue #{result.number}")
    elif not result.count:
        print(f"proposed idea as issue #{result.number}")
    else:
        print(f"proposed {result.count} task(s) as issue #{result.number}")
    return 0
