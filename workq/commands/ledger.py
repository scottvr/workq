"""List the calls whose cost is unknown, and settle them from the provider's records."""
import sys

from workq.ledger import Ledger, LedgerError


def register(subparsers):
    parser = subparsers.add_parser(
        "ledger", help="list or settle calls whose cost is unknown",
        description="List the open reservations: calls whose cost is unknown. Each counts in full "
                    "under the daily and per-task caps until it is settled. A call that a worker "
                    "is making right now is listed too.")
    parser.set_defaults(run=run_list)
    actions = parser.add_subparsers(title="actions", metavar="ACTION")
    settle = actions.add_parser(
        "settle", help="record what a call cost",
        description="Close an open reservation at what the provider's own records say it cost. "
                    "This cannot be undone. Make sure that no worker is still making the call.")
    settle.add_argument("id", type=int, metavar="ID", help="the reservation, as listed")
    settle.add_argument("usd", metavar="USD", help="what the call cost, 0 if it was not billed")
    settle.set_defaults(run=run_settle)


def run_list(args):
    ledger = Ledger()
    try:
        reservations = ledger.unsettled()
    except LedgerError as error:
        return _fail(error)
    print(f"ledger: {ledger.path}")
    if not reservations:
        print("no open reservations")
        return 0
    rows = [("ID", "RESERVED (UTC)", "BOUND", "MODEL", "REPO", "TASK", "ATTEMPT")]
    rows += [(str(item.id), f"{item.reserved_at:%Y-%m-%d %H:%M:%S}", f"${item.bound:f}",
              f"{item.provider}/{item.model}", item.repo, item.task, item.attempt)
             for item in reservations]
    widths = [max(map(len, column)) for column in zip(*rows)]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
    print(f"total: ${sum(item.bound for item in reservations):f}")
    return 0


def run_settle(args):
    ledger = Ledger()
    try:
        held = {item.id: item for item in ledger.unsettled()}.get(args.id)
        ledger.settle(args.id, args.usd)
    except (LedgerError, ValueError) as error:
        return _fail(error)
    except OverflowError:  # an ID too large for SQLite
        return _fail(f"there is no reservation {args.id}")
    if held is None:
        print(f"reservation {args.id} was already settled at that cost")
    else:
        print(f"settled reservation {args.id} at ${args.usd}, bound ${held.bound:f}")
    return 0


def _fail(message):
    print(f"workq ledger: {message}", file=sys.stderr)
    return 1
