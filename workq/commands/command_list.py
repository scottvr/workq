"""`workq commands`: list the subcommands, by default as one-line descriptions."""
import sys

from workq import catalog
from workq.commands import reporting_errors
from workq.visibility import to_json


def register(subparsers):
    parser = subparsers.add_parser(
        "commands", help="list every command, and details with --json",
        description="List every subcommand with its one-line description. With --json, also "
                    "print its actions, arguments and options, read from the command parsers: "
                    "name, help, required, takes_value, choices, default and lead_only, plus whether "
                    "each command or action can change anything. lead_only is true for what only "
                    "the repo's leads may use, and lead_note names the part that is theirs of a "
                    "command that is only in part for leads. The text listing marks both. "
                    "A repo without a list of leads keeps nothing to them. For each command, glance is "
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
        print(to_json(data))
    else:
        sys.stdout.write(catalog.format_text(data))
    return 0
