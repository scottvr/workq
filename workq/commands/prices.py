"""Show what models cost, and keep those prices current."""
import sys

from workq import prices
from workq.price_sources import SOURCES
from workq.prices import PriceError


def register(subparsers):
    parser = subparsers.add_parser(
        "prices", help="show or refresh what models cost",
        description="Show the price of each model in USD per million tokens, where it came from, "
                    "and how long ago it was checked. Expired prices are refreshed before a new "
                    "task. If that fails, paid calls are refused.")
    parser.set_defaults(run=run_list)
    actions = parser.add_subparsers(title="actions", metavar="ACTION")
    refresh = actions.add_parser(
        "refresh", help="read the published prices and show what changed",
        description="Read the prices that providers publish and show what changed. Increases and "
                    "new models apply at once. Decreases apply when you confirm them, which needs "
                    "a terminal.")
    refresh.set_defaults(run=run_refresh)
    extend = actions.add_parser(
        "extend", help="keep using the present prices without checking them",
        description="Use the present prices for this many days from today, even if they expire. "
                    "If a price has gone up since, your spending caps can be passed.")
    extend.add_argument("days", type=int, metavar="DAYS")
    extend.set_defaults(run=run_extend)
    lifetime = actions.add_parser(
        "lifetime", help="change how long prices last",
        description="Change how many days after a check prices expire. The default is "
                    f"{prices.LIFETIME}.")
    lifetime.add_argument("days", type=int, metavar="DAYS")
    lifetime.set_defaults(run=run_lifetime)


def run_list(args):
    try:
        table = prices.load()
    except PriceError as error:
        return _fail(error)
    day = prices.today()
    print(f"USD per million tokens. Prices expire {table.lifetime} days after they are checked.")
    for provider, entries in table.entries.items():
        print(f"\n{provider}")
        for source in dict.fromkeys(entry.source for entry in entries.values()):
            print(f"  source: {source}")
        if provider in table.extended:
            print(f"  extended without a check until {table.extended[provider]}")
        names = list(dict.fromkeys(name for entry in entries.values()
                                   for name in (*entry.price.rates(0), *entry.price.multipliers)))
        rows = [("MODEL", *names, "CHECKED", "AGE", "EXPIRES")]
        for model, entry in entries.items():
            checked = (str(entry.checked), f"{(day - entry.checked).days}d",
                       "EXPIRED" if table.expired(provider, model, day)
                       else str(table.expires(provider, model)))
            for start, rates in entry.price.tiers.items():
                label = f"{model} (over {start} tokens)" if start else model
                multipliers = {name: f"x{value:f}"
                               for name, value in entry.price.multipliers.items()}
                amounts = {**{name: f"{rate:f}" for name, rate in rates.items()}, **multipliers}
                rows.append((label, *(amounts.get(name, "-") for name in names), *checked))
        widths = [max(map(len, column)) for column in zip(*rows)]
        for row in rows:
            print("  " + "  ".join(map(str.ljust, row, widths)).rstrip())
    return 0


def run_refresh(args):
    status = 0
    for provider in SOURCES:
        try:
            refreshed = prices.refresh(provider)
            show_changes(refreshed)
            if refreshed.decreases and sys.stdin.isatty():
                answer = input("Use the lower prices? If they are wrong, your spending caps can "
                               "be passed. [y/N] ")
                if answer.strip().lower() in ("y", "yes"):
                    prices.confirm_decreases(refreshed)
                    print("the lower prices apply now")
                else:
                    print("kept the higher prices")
        except PriceError as error:
            status = _fail(f"{error}. The old prices are kept.")
        except EOFError:
            print("\nkept the higher prices")
    return status


def run_extend(args):
    try:
        until = prices.extend(args.days)
    except (PriceError, ValueError) as error:
        return _fail(error)
    print(f"the present prices can be used until {until}, or until a refresh works")
    return 0


def run_lifetime(args):
    try:
        prices.set_lifetime(args.days)
    except (PriceError, ValueError) as error:
        return _fail(error)
    print(f"prices now expire {args.days} days after they are checked")
    return 0


def show_changes(refreshed):
    """Print what a refresh changed, and what it left for a person to confirm."""
    print(f"{refreshed.provider}: checked {len(refreshed.published)} models")
    if not refreshed.changes:
        print("  no changes")
    for change in refreshed.changes:
        if change.kind == "new":
            rates = refreshed.applied[change.model].rates(0)
            text = "new: " + ", ".join(f"{name} ${rate:f}" for name, rate in rates.items())
        elif change.kind == "unlisted":
            text = "no longer listed, so its price was not checked"
        else:
            old, new = ("none" if amount is None else f"{amount:f}"
                        for amount in (change.old, change.new))
            text = f"{change.what} {old} -> {new}"
            text += " (applied)" if change.kind == "increase" else " (lower, not applied)"
        print(f"  {change.model}: {text}")
    if refreshed.decreases:
        print("Lower prices apply only when a person confirms them, by running "
              "`workq prices refresh` in a terminal.")


def _fail(message):
    print(f"workq prices: {message}", file=sys.stderr)
    return 1
