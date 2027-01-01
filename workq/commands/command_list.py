"""`workq commands`: list the subcommands, by default as one-line descriptions."""
import json
import sys

from workq import catalog
from workq.commands import reporting_errors


def register(subparsers):
    parser = subparsers.add_parser(
        "commands", help="list every command, and details with --json",
        description="List every subcommand with its one-line description. With --json, also "
                    "print its actions, arguments and options, read from the command parsers: "
                    "name, help, required, takes_value, choices and default, plus whether each "
                    "command or action can change anything. For each command, glance is "
                    "the arguments for a quick look that needs nothing else, ends by itself and "
                    "changes nothing, or null, and overview is its place, from 1, among the few "
                    "looks that show how the queue stands, or null. The output includes the workq "
                    "version and the catalog format number. It needs no repo, network or gh, "
                    "and changes nothing.")
    parser.add_argument("--json", action="store_true", help="print the same facts as JSON")
    parser.workq_mutates = False
    parser.workq_glance = []
    parser.set_defaults(run=run)


@reporting_errors
def run(args):
    data = catalog.describe()
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(catalog.format_text(data))
    return 0
