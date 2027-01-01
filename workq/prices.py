"""Know what each model costs, and stop paid work when that is no longer certain.

The table has a price for each provider and model, with its source and the date it was last checked.
workq ships a copy, `prices.json` next to this file. Refreshed prices and the contributor's choices
are kept in a file of the same format next to the ledger. For each model the price that was checked
last applies, and the contributor's own if both were checked on the same day. A lower price in a
newer shipped copy therefore applies too: the maintainer confirmed it by merging it.

To update the shipped copy, run `workq prices refresh` with XDG_STATE_HOME set to an empty
directory, and replace the copy with the `prices.json` that this writes.

- A price that is too low breaks the spending caps. So a refresh applies increases and new models
  at once, but keeps the old price where the published one is lower, until a person confirms it.
  The price kept counts as checked, since it is not too low.
- A refresh takes everything the provider published, or nothing. A model that is no longer listed
  keeps its price and its date.
- Prices expire some days after they were checked, unless the contributor extends them.
- Some providers publish more prices than anyone needs. For those, `add` names the models to keep,
  and a refresh reads only the ones already in the table.
- A price set by hand always applies, and a refresh leaves it alone. It expires like the others,
  and then has to be set again.

A worker calls `ready` before each task, gives the prices it returns to the adapter, and keeps them
until the task ends. Nothing here is checked during a task. All dates are UTC.
"""
import http.client
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from workq import ledger, price_sources
from workq.price_sources import Price, Unrecognized

FORMAT = 1
LIFETIME = 30  # days
MOST_DAYS = 3650
SHIPPED = Path(__file__).with_name("prices.json")
BY_HAND = "set by hand"  # the source of a price that a contributor gave


class PriceError(Exception):
    """There are no prices that can be relied on. Do not make paid calls."""


@dataclass(frozen=True)
class Entry:
    """A model's price, where it came from, and when that was last checked."""

    price: Price
    source: str
    checked: date

    @property
    def by_hand(self):
        return self.source == BY_HAND


@dataclass
class Table:
    """Entries by provider and model, and the contributor's choices."""

    entries: dict = field(default_factory=dict)
    lifetime: int = LIFETIME  # days
    extended: dict = field(default_factory=dict)  # by provider, the date the prices last until

    def expires(self, provider, model):
        """The first day on which the price can no longer be used."""
        end = self.entries[provider][model].checked + timedelta(days=self.lifetime)
        return max(end, self.extended.get(provider, end))

    def expired(self, provider, model, day):
        if provider in self.extended and day < self.extended[provider]:
            return False
        # A price from the future means that a clock is wrong, and then its age is unknown.
        return not self.entries[provider][model].checked <= day < self.expires(provider, model)

    def to_data(self, day):
        """Return the table on `day` as plain JSON values. Amounts are strings, to stay exact."""
        return {"unit": "USD per million tokens", "lifetime_days": self.lifetime, "providers": [
            {"provider": provider,
             "sources": list(dict.fromkeys(entry.source for entry in entries.values())),
             "extended_until": str(self.extended[provider]) if provider in self.extended else None,
             "models": [
                 {"model": model,
                  "tiers": [{"over_tokens": start,
                             "rates": {name: f"{rate:f}" for name, rate in rates.items()}}
                            for start, rates in entry.price.tiers.items()],
                  "multipliers": {name: f"{value:f}"
                                  for name, value in entry.price.multipliers.items()},
                  "checked": str(entry.checked), "age_days": (day - entry.checked).days,
                  "expires": str(self.expires(provider, model)),
                  "expired": self.expired(provider, model, day)}
                 for model, entry in entries.items()]}
            for provider, entries in self.entries.items()]}


@dataclass(frozen=True)
class Change:
    """One difference between the table and what the provider published.

    `kind` is "increase", "decrease", "new" or "unlisted". `old` and `new` are Decimal or None.
    """

    kind: str
    model: str
    what: str = ""
    old: Decimal | None = None
    new: Decimal | None = None


@dataclass(frozen=True)
class Refresh:
    """What a refresh found. Decreases among the changes have not been applied."""

    provider: str
    changes: list
    published: dict  # Price by model
    applied: dict  # Price by model, as saved

    @property
    def decreases(self):
        return [change for change in self.changes if change.kind == "decrease"]


@dataclass(frozen=True)
class Ready:
    """Prices for one task. `refresh` is the Refresh that was needed first, or None."""

    prices: dict  # Price by model
    refresh: Refresh | None = None


def today():
    return datetime.now(timezone.utc).date()


def default_path():
    """Where refreshed prices live: next to the ledger, outside any repo."""
    return ledger.default_path().with_name("prices.json")


def load():
    """Return the Table that applies now, whether or not its prices have expired."""
    table, own = _read(SHIPPED), _own()
    table.lifetime, table.extended = own.lifetime, own.extended
    day = today()
    for provider, entries in own.entries.items():
        known = table.entries.setdefault(provider, {})
        for model, entry in entries.items():
            # A shipped price from the future says that a clock is wrong, not that it is newer.
            if model not in known or entry.by_hand \
                    or not entry.checked < known[model].checked <= day:
                known[model] = entry
    return table


def ready(provider, model):
    """Return a Ready with prices for a task that will call `model`, or raise PriceError.

    Call it before a task and never during one. If the price of `model` has expired, this refreshes
    the provider's prices first. It never applies a decrease. Prices that have expired are left
    out. So is a model that has none, which the adapter then declines. A provider that is not in
    the table has nothing to check.
    """
    refreshed, table = None, load()
    if model in table.entries.get(provider, {}) and table.expired(provider, model, today()):
        advice = ("Paid calls are refused until `workq prices refresh` works, or until you accept "
                  "the old prices for a time with `workq prices extend DAYS`.")
        expired = f"the price of {provider}/{model} expired on {table.expires(provider, model)}"
        if table.entries[provider][model].by_hand:
            raise PriceError(f"{expired}, and it was set by hand. Paid calls are refused until "
                             "you check it and set it again with `workq prices set`, or accept it "
                             "for a time with `workq prices extend DAYS`.")
        try:
            refreshed = refresh(provider)
        except PriceError as error:
            raise PriceError(f"{expired}, and {error}. {advice}") from error
        table = load()
        if table.expired(provider, model, today()):
            raise PriceError(f"{expired}, and {provider} no longer lists it. {advice}")
    prices = {name: entry.price for name, entry in table.entries.get(provider, {}).items()
              if not table.expired(provider, name, today())}
    return Ready(prices, refreshed)


def add(provider, model):
    """Start to keep the published price of `model`, and refresh the provider's others.

    This is for a provider that publishes too many to keep them all. Return a Refresh.
    """
    source = _source(provider)
    if not source.asked:
        raise PriceError(f"all the models that {provider} publishes are kept already. "
                         "`workq prices refresh` looks for new ones")
    entry = load().entries.get(provider, {}).get(model)
    if entry is not None and entry.by_hand:
        raise PriceError(f"the price of {model} was set by hand. "
                         "Remove it first to use the published one")
    return refresh(provider, model)


def set_by_hand(provider, model, rates):
    """Give a model a price that no refresh changes. `rates` is a dict of Decimal by name."""
    if not provider or not model:
        raise ValueError("the provider and the model need names")
    if provider == "anthropic":
        raise ValueError("Anthropic's prices have parts that cannot be set by hand")
    _save_entries(provider, {model: Entry(Price({0: rates}, {}), BY_HAND, today())})


def remove(provider, model):
    """Forget a contributor's own entry for a model. Return whether a shipped price is left."""
    own = _own()
    if model not in own.entries.get(provider, {}):
        raise PriceError(f"you have no price of your own for {model} from {provider}")
    del own.entries[provider][model]
    if not own.entries[provider]:
        del own.entries[provider]
    _write(own)
    return model in load().entries.get(provider, {})


def refreshable():
    """The providers whose prices a refresh can read, without those where no model was added."""
    entries = load().entries
    return [provider for provider, source in price_sources.SOURCES.items()
            if not source.asked or _published(entries.get(provider, {}))]


def refresh(provider, new_model=None):
    """Read what `provider` publishes and save it, except for decreases. Return a Refresh.

    If that fails, raise PriceError and leave the table as it was. `new_model` is one to look for
    as well, if the provider publishes too many to keep.
    """
    source = _source(provider)
    day = today()
    try:
        text = price_sources.fetch(source.url)
        if source.asked:
            asked = {*_published(load().entries.get(provider, {})), *filter(None, [new_model])}
            published = source.parse(text, asked)
        else:
            published = source.parse(text)
    except (OSError, http.client.HTTPException, Unrecognized) as error:
        raise PriceError(f"the prices at {source.url} could not be used: "
                         f"{error or type(error).__name__}") from error
    if new_model is not None and new_model not in published:
        raise PriceError(f"{source.url} has no price for {new_model}")
    # Loaded after fetching, so that a slower worker with an older page can only see decreases.
    entries = load().entries.get(provider, {})
    known = _published(entries)
    published = {model: price for model, price in published.items()
                 if model in known or model not in entries}
    changes, applied = [], {}
    for model, new in published.items():
        if model not in known:
            changes.append(Change("new", model))
            applied[model] = new
            continue
        found, applied[model] = _merge(model, known[model].price, new)
        changes += found
    changes += [Change("unlisted", model) for model in known if model not in published]
    _save_entries(provider, {model: Entry(price, source.url, day)
                             for model, price in applied.items()}, end_extension=True)
    return Refresh(provider, changes, published, applied)


def confirm_decreases(refreshed):
    """Apply the decreases that a refresh found. Call this only when a person has agreed to them."""
    known = load().entries.get(refreshed.provider, {})
    lower = {}
    for model in {change.model for change in refreshed.decreases}:
        if known[model].price != refreshed.applied[model]:
            raise PriceError(f"the price of {model} has changed since. Refresh again.")
        lower[model] = Entry(refreshed.published[model], known[model].source, known[model].checked)
    _save_entries(refreshed.provider, lower)


def extend(days):
    """Let the prices in the table be used for `days` from today. Return the date they expire.

    This ends when a refresh works, or when the prices that were extended are replaced.
    """
    until = today() + timedelta(days=_days(days))
    own = _own()
    own.extended = dict.fromkeys(load().entries, until)
    _write(own)
    return until


def set_lifetime(days):
    """Change how many days after a check prices expire."""
    own = _own()
    own.lifetime = _days(days)
    _write(own)


def _source(provider):
    source = price_sources.SOURCES.get(provider)
    if source is None:
        raise PriceError(f"workq cannot read the prices of {provider}")
    return source


def _published(entries):
    """The entries that did not come from the contributor."""
    return {model: entry for model, entry in entries.items() if not entry.by_hand}


def _merge(model, old, new):
    """Compare two prices. Return the Changes, and a Price with the higher of each amount."""
    changes = []

    def higher(before, after, where=""):
        kept = {}
        for name in [*after, *(name for name in before if name not in after)]:
            amounts = before.get(name), after.get(name)
            kept[name] = max(amount for amount in amounts if amount is not None)
            if amounts[0] != amounts[1]:
                kind = "increase" if kept[name] == amounts[1] else "decrease"
                changes.append(Change(kind, model, name + where, *amounts))
        return kept

    tiers = {}
    for start in sorted({*old.tiers, *new.tiers}):
        where = f" over {start} tokens" if start else ""
        rates = higher(old.rates(start + 1), new.rates(start + 1), where)
        if not tiers or rates != tiers[max(tiers)]:
            tiers[start] = rates
    return changes, Price(tiers, higher(old.multipliers, new.multipliers))


def _days(days):
    if type(days) is not int or not 1 <= days <= MOST_DAYS:
        raise ValueError(f"the number of days must be from 1 to {MOST_DAYS}, not {days}")
    return days


def _own():
    path = default_path()
    try:
        return _read(path)
    except FileNotFoundError:
        return Table()


def _save_entries(provider, entries, *, end_extension=False):
    own = _own()
    own.entries.setdefault(provider, {}).update(entries)
    if end_extension:
        own.extended.pop(provider, None)
    _write(own)


def _read(path):
    """Read a table. A file that is not fully understood is an error, never an empty table."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["format"] != FORMAT:
            raise ValueError(f"it has format {data['format']!r}, but this workq reads {FORMAT}")
        entries = {provider: {model: _entry(value) for model, value in models.items()}
                   for provider, models in data["prices"].items()}
        extended = {provider: date.fromisoformat(until)
                    for provider, until in data["extended_until"].items()}
        return Table(entries, _days(data["lifetime_days"]), extended)
    except FileNotFoundError:
        raise
    except (OSError, ValueError, LookupError, TypeError, AttributeError, InvalidOperation) as error:
        raise PriceError(f"cannot read the prices in {path}: {error!r}") from error


def _entry(value):
    tiers = {int(start): _amounts(rates) for start, rates in value["usd_per_mtok"].items()}
    return Entry(Price(tiers, _amounts(value["multipliers"])), value["source"],
                 date.fromisoformat(value["checked"]))


def _amounts(values):
    if not all(isinstance(value, str) for value in values.values()):
        raise ValueError("amounts must be strings, since JSON numbers can be rounded")
    return {name: Decimal(value) for name, value in values.items()}


def _write(table):
    data = {
        "format": FORMAT,
        "lifetime_days": table.lifetime,
        "extended_until": {name: str(until) for name, until in table.extended.items()},
        "prices": {provider: {model: {
            "source": entry.source,
            "checked": str(entry.checked),
            "usd_per_mtok": {str(start): _strings(rates)
                             for start, rates in entry.price.tiers.items()},
            "multipliers": _strings(entry.price.multipliers),
        } for model, entry in entries.items()} for provider, entries in table.entries.items()},
    }
    path = default_path()
    temporary = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Written aside and renamed, so that no worker ever reads half a table.
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False,
                                         prefix=".prices-") as file:
            temporary = file.name
            file.write(json.dumps(data, indent=2) + "\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except OSError as error:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
        raise PriceError(f"cannot write the prices to {path}: {error}") from error


def _strings(amounts):
    return {name: f"{amount:f}" for name, amount in amounts.items()}
