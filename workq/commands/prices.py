"""Show what models cost, and keep those prices current."""
import argparse
import sys
from decimal import Decimal, InvalidOperation

from workq import prices
from workq.price_sources import SOURCES
from workq.prices import PriceError
from workq.visibility import to_json


def register(subparsers):
    parser = subparsers.add_parser(
        "prices", help="show or refresh what models cost",
        description="Show the price of each model in USD per million tokens, where it came from, "
                    "and how long ago it was checked. Expired prices are refreshed before a new "
                    "task. If that fails, paid calls are refused.")
    parser.add_argument("--json", action="store_true", help="print the same facts as JSON")
    parser.set_defaults(run=run_list)
    parser.workq_mutates = False
    parser.workq_glance = []
    actions = parser.add_subparsers(title="actions", metavar="ACTION")
    refresh = actions.add_parser(
        "refresh", help="read the published prices and show what changed",
        description="Read the prices that providers publish and show what changed. Increases and "
                    "new models apply at once. Decreases apply when you confirm them, which needs "
                    "a terminal.")
    refresh.set_defaults(run=run_refresh)
    refresh.workq_mutates = True
    catalogs = ", ".join(name for name, source in SOURCES.items() if source.asked)
    add = actions.add_parser(
        "add", help="keep the published price of a model from a large catalog",
        description="Look up a model in a provider's catalog and keep its price from now on. This "
                    f"is for catalogs too large to keep whole: {catalogs}. It refreshes the "
                    "prices you already have from it as well.")
    _add_model(add, "bifrost")
    add.set_defaults(run=run_add)
    add.workq_mutates = True
    by_hand = actions.add_parser(
        "set", help="set the price of a model by hand",
        description="Set the price of a model yourself, for a gateway with prices of its own or a "
                    "free local model. Refreshing never changes it. It expires like any other, "
                    "and then you have to set it again. If it is too low, your spending caps can "
                    "be passed.")
    _add_model(by_hand, "local")
    for name, help in (("input", "input"), ("output", "output, including reasoning"),
                       ("cached-input", "input read from a cache (default: the same as input)"),
                       ("cache-write", "input written to a cache. Without it, a reply that "
                                       "reports any cannot be settled")):
        by_hand.add_argument(f"--{name}", type=_usd, metavar="USD", help=help,
                             required=name in ("input", "output"))
    by_hand.set_defaults(run=run_set)
    by_hand.workq_mutates = True
    remove = actions.add_parser(
        "remove", help="forget a price that you added or set",
        description="Forget a price that you added or set yourself. If workq ships a price for "
                    "the model, that applies again.")
    _add_model(remove, "bifrost")
    remove.set_defaults(run=run_remove)
    remove.workq_mutates = True
    extend = actions.add_parser(
        "extend", help="keep using the present prices without checking them",
        description="Use the present prices for this many days from today, even if they expire. "
                    "If a price has gone up since, your spending caps can be passed.")
    extend.add_argument("days", type=int, metavar="DAYS")
    extend.set_defaults(run=run_extend)
    extend.workq_mutates = True
    lifetime = actions.add_parser(
        "lifetime", help="change how long prices last",
        description="Change how many days after a check prices expire. The default is "
                    f"{prices.LIFETIME}.")
    lifetime.add_argument("days", type=int, metavar="DAYS")
    lifetime.set_defaults(run=run_lifetime)
    lifetime.workq_mutates = True


def run_list(args):
    try:
        table = prices.load()
    except PriceError as error:
        return _fail(error)
    day = prices.today()
    if args.json:
        print(to_json(table.to_data(day)))
        return 0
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
    try:
        providers = prices.refreshable()
    except PriceError as error:
        return _fail(error)
    return max(_refresh(prices.refresh, provider) for provider in providers)


def run_add(args):
    return _refresh(prices.add, args.provider, args.model)


def _refresh(change, *args):
    """Call `change`, which returns a Refresh, and show it. Ask a person about lower prices."""
    try:
        refreshed = change(*args)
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
        return _fail(f"{error}. The old prices are kept.")
    except EOFError:
        print("\nkept the higher prices")
    return 0


def run_set(args):
    rates = {"input": args.input, "output": args.output, "cached_input": args.cached_input,
             "cache_write": args.cache_write}
    try:
        prices.set_by_hand(args.provider, args.model,
                           {name: rate for name, rate in rates.items() if rate is not None})
    except (PriceError, ValueError) as error:
        return _fail(error)
    print(f"the price of {args.model} from {args.provider} is set")
    return 0


def run_remove(args):
    try:
        shipped = prices.remove(args.provider, args.model)
    except PriceError as error:
        return _fail(error)
    print(f"your price of {args.model} from {args.provider} is gone"
          + (", and the one that workq ships applies" if shipped else ""))
    return 0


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


def _add_model(parser, example):
    parser.add_argument("provider", metavar="PROVIDER",
                        help=f"whose price list it is on, such as {example}")
    parser.add_argument("model", metavar="MODEL", help="the model, named as in a request")


def _usd(value):
    """An argument in USD per million tokens."""
    try:
        amount = Decimal(value)
    except InvalidOperation:
        amount = Decimal("NaN")
    if not amount.is_finite() or amount < 0:
        raise argparse.ArgumentTypeError(f"not an amount in USD per million tokens: {value!r}")
    return amount


def _fail(message):
    print(f"workq prices: {message}", file=sys.stderr)
    return 1
