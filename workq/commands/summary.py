"""`workq summary`: count finished tasks and attempts by worker or model."""
import argparse
import json
import sys
from datetime import datetime

from workq.claims import Queue
from workq.commands import reporting_errors
from workq.github import PullRequests
from workq.summary import build_summary
from workq.table import print_table
from workq.visibility import say


def register(subparsers):
    parser = subparsers.add_parser(
        "summary", help="show who finished what",
        description="Count the finished tasks in COMPLETED.md for each worker, with the number "
                    "of attempts, how many were released, rejected or expired, and the median time "
                    "from claim to submission. Also show how many finished tasks were accepted "
                    "without changes and the median number of review rounds. A review round is "
                    "feedback from somebody who may write to the repo and did not open the pull "
                    "request, followed by a new commit before the merge; approval without a later "
                    "commit is not a round. If feedback comes from the author's GitHub login, the "
                    "rounds are unknown: those tasks are counted as unknown and left out of the "
                    "other numbers, never counted as zero. --by model groups by the Model: line of "
                    "each pull request, counting missing or unreadable ones as unknown; workers "
                    "name their model themselves and nobody checks it. --sprint NAME and --since "
                    "DATE limit it. It reads COMPLETED.md, the claim records, the history of "
                    "work-queue and the finished pull requests' GitHub history; changes nothing; "
                    "and leaves out costs, because the queue does not record them yet. These "
                    "numbers cannot tell everything: tasks differ in difficulty, and times also "
                    "measure the machine. If GitHub cannot be reached, everything that does not "
                    "need it is still shown and it exits with status 1.")
    parser.add_argument("--by", choices=("worker", "model"), default="worker",
                        help="group by worker (default) or by the model in each pull request")
    parser.add_argument("--sprint", metavar="NAME", help="only finished tasks from this sprint")
    parser.add_argument("--since", type=_date, metavar="DATE",
                        help="only finished tasks merged on or after DATE (YYYY-MM-DD)")
    form = parser.add_mutually_exclusive_group()
    form.add_argument("--json", action="store_true", help="print the same facts as JSON")
    form.add_argument("--table", action="store_true",
                      help="print the rows under a header, cut to the width of a terminal")
    parser.set_defaults(run=run)
    parser.workq_mutates = False
    parser.workq_glance = ["--table"]


@reporting_errors
def run(args):
    summary = build_summary(Queue("."), PullRequests("."), by=args.by, sprint=args.sprint,
                            since=args.since)
    if args.json:
        print(json.dumps(summary.to_data(), indent=2, ensure_ascii=False))
    else:
        _render(summary, table=args.table)
    if summary.github_error:
        say(f"workq: pull requests were not all checked: {summary.github_error}",
              file=sys.stderr)
        return 1
    return 0


def _render(summary, *, table):
    key = "MODEL" if summary.by == "model" else "WORKER"
    header = (key, "FINISHED", "ATTEMPTS", "RELEASED", "REJECTED", "EXPIRED", "MEDIAN",
              "NO CHANGES", "MEDIAN ROUNDS", "UNKNOWN ROUNDS")
    rows = [(row.name, str(row.finished), str(row.attempts), str(row.released),
             str(row.rejected), str(row.expired), _duration(row.median_seconds()),
             str(row.accepted_without_changes), _rounds(row), str(row.unknown_review_rounds))
            for row in summary.rows]
    if not rows:
        say("no finished tasks")
    elif table:
        print_table(header, rows, cut=(key,))
    else:
        widths = [max(map(len, column)) for column in zip(header, *rows)]
        for line in [header, *rows]:
            say("  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip())
    if summary.model_note:
        say(f"note: {summary.model_note}")


def _rounds(row):
    value = row.median_review_rounds()
    if value is not None:
        return f"{value:g}"
    return "unknown" if row.unknown_review_rounds else "-"


def _duration(seconds):
    if seconds is None:
        return "-"
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s" if secs else f"{minutes}m"
    return f"{secs}s"


def _date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a date, as YYYY-MM-DD") from error
