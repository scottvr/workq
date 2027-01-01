"""Read the prices that providers publish.

`SOURCES` has one entry for each provider: where its prices are, and a function that turns what is
there into a Price for each model ID. A reader accepts only what it fully recognizes and raises
Unrecognized for anything else, because a price that was misread could break the spending caps.

**Anthropic.** These were checked on 2026-12-29 for prices meant for programs, and have none:

- The Models API lists models and their limits, without prices:
  https://platform.claude.com/docs/en/api/models/list
- The Usage and Cost Analytics API reports what an organization was billed, not what a model costs:
  https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api
- https://claude.com/pricing is a web page, and its structured data has no token prices.

So the reader uses the Markdown form of the documentation's pricing page. That has every price the
adapter needs, but names models as people do. The IDs come from the documented format, `claude-`
name, major and minor version, with a dated ID as well for models before 4.6:
https://platform.claude.com/docs/en/about-claude/models/model-ids-and-versions

**OpenAI.** Checked on 2026-12-29 for prices meant for programs. The Models API gives only an ID,
a date and an owner (https://developers.openai.com/api/reference/resources/models/methods/list), and
the index at https://developers.openai.com/llms.txt lists nothing else. So the reader uses the
Markdown form of the pricing page. It takes the Standard prices of the flagship
models and nothing else on that page. A dash means that there is no such price. A model without one
for cached input charges it as input, and models before GPT-5.6 have "no additional cache-write
charge": https://developers.openai.com/api/docs/guides/prompt-caching

**Bifrost.** Its catalog is JSON meant for programs, and is where a gateway gets its own prices:
https://docs.getbifrost.ai/architecture/framework/model-catalog. It has thousands of models from
many providers, so only those a contributor asked for are read. A model is named as in a request,
`provider/model`. An entry has fields for many things the adapter never asks for, and they are
skipped by name. One that could be about money and is not known here makes the reader refuse the
model, and so does a note about its price. Where an entry gives more than one amount for a rate, as
it does for a price that is about to change, the highest applies.
"""
import http.client
import json
import re
from dataclasses import dataclass
from decimal import Decimal, getcontext
from typing import Callable
from urllib.parse import urlsplit

TIMEOUT = 30  # seconds without any data
_MOST_BYTES = 20_000_000


class Unrecognized(Exception):
    """What the provider published could not be read, or not all of it was understood."""


@dataclass(frozen=True)
class Price:
    """What one model costs.

    `tiers` maps a prompt length in tokens to the rates for prompts longer than that, in USD per
    million tokens. The first is 0. `multipliers` apply to every rate when an option is used. The
    names of rates and multipliers belong to the provider's adapter.
    """

    tiers: dict
    multipliers: dict

    def __post_init__(self):
        starts = list(self.tiers)
        if not starts or starts[0] != 0 or starts != sorted(starts):
            raise ValueError("the tiers must start at 0 and go up")
        rates = list(self.tiers.values())
        if not rates[0] or any(tier.keys() != rates[0].keys() for tier in rates):
            raise ValueError("every tier must have the same rates")
        amounts = [*self.multipliers.values(), *(rate for tier in rates for rate in tier.values())]
        if not all(isinstance(amount, Decimal) and amount.is_finite() and amount >= 0
                   for amount in amounts):
            raise ValueError("a price must be a number that is not negative")
        # A bound prices the longest prompt possible, so a shorter one must never cost more.
        if any(low[name] > high[name] for low, high in zip(rates, rates[1:]) for name in low):
            raise ValueError("a longer prompt has a lower rate")

    def rates(self, prompt_tokens):
        """The rates for a prompt of this many tokens."""
        return self.tiers[max(start for start in self.tiers if start == 0 or start < prompt_tokens)]


@dataclass(frozen=True)
class Source:
    """Where a provider publishes prices.

    `parse` turns the text at `url` into a dict of Price by model ID. If `asked` is set, there are
    too many to keep, and it also takes the models to look for. It leaves out any that are missing.
    """

    url: str
    parse: Callable
    asked: bool = False


def fetch(url):
    """Return the text at an HTTPS `url`. Raises OSError, HTTPException or Unrecognized."""
    parts = urlsplit(url)
    connection = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=TIMEOUT)
    try:
        connection.request("GET", parts.path, headers={"User-Agent": "workq"})
        response = connection.getresponse()  # does not follow redirects
        body = response.read(_MOST_BYTES + 1)
    finally:
        connection.close()
    if response.status != 200:
        raise Unrecognized(f"HTTP {response.status} instead of the page")
    if len(body) > _MOST_BYTES:
        raise Unrecognized("the page is too long")
    try:
        return body.decode()
    except UnicodeDecodeError as error:
        raise Unrecognized("the page is not UTF-8") from error


_COLUMNS = {"Base input tokens": "input", "5m cache writes": "cache_write_5m",
            "1h cache writes": "cache_write_1h", "Cache hits and refreshes": "cache_read",
            "Output tokens": "output"}
_LINK = r"\(\[([^\]]+)\]\([^()\s]+\)\)"
_MODEL = re.compile(r"Claude ([A-Z][a-z]+) (\d+)(?:\.(\d+))?"
                    rf"(?: {_LINK}| \(for prompts (up to|over) ([\d,]+) tokens\))?")
_AMOUNT = re.compile(r"\$(\d+(?:\.\d+)?) / MTok(?:<sup>(\d+)</sup>)?")
_NOTE = re.compile(r"^\*<sup>(\d+) (.*)</sup>\*$", re.MULTILINE)
# A note could say that a price is about to change or has conditions, so only these are accepted.
_KNOWN_NOTES = (
    r"Cache hits and refreshes on [\w ,.]+ are priced at [\d.]+x the base input price\.",
    r"The \$[\d.]+/\$[\d.]+ per million input/output token pricing for [\w .]+, announced at "
    r"launch as introductory pricing through [\w ,]+, is now the standard price\. The previously "
    r"scheduled increase to \$[\d.]+/\$[\d.]+ per million input/output tokens on [\w ,]+ "
    r"will not occur\.",
)
_US_ONLY = re.compile(
    r"For Claude (\d+)\.(\d+) and later models, specifying US-only inference through the "
    r"`inference_geo` parameter incurs a (\d+(?:\.\d+)?)x multiplier on all token pricing "
    r"categories, including input tokens, output tokens, cache writes, and cache reads\.")
_DATED = {"claude-opus-4-5": "claude-opus-4-5-20251101",
          "claude-haiku-4-5": "claude-haiku-4-5-20251001"}


def parse_anthropic(text):
    """Read the documentation's pricing page. Models it calls retired are left out."""
    text = text.replace("\r\n", "\n")
    section = _section(text, "## Model pricing")
    if "All prices are in USD." not in text:
        raise Unrecognized("the page does not say that prices are in USD")
    us_only = _US_ONLY.findall(_section(text, "### Data residency pricing"))
    if len(us_only) != 1:
        raise Unrecognized("the price of US-only inference is not where it was")
    major, minor, multiplier = us_only[0]
    us_only_from = int(major), int(minor)
    notes = dict(_NOTE.findall(section))
    tiers, versions = {}, {}
    for name, *cells in _rows(section, ["Model", *_COLUMNS]):
        match = _MODEL.fullmatch(name)
        if match is None:
            raise Unrecognized(f"unknown kind of model: {name!r}")
        family, major, minor, remark, side, length = match.groups()
        if remark is not None and remark.startswith("retired"):
            continue
        if remark not in (None, "limited availability"):
            raise Unrecognized(f"unknown remark on a model: {name!r}")
        rates = {rate: _amount(cell, notes) for rate, cell in zip(_COLUMNS.values(), cells)}
        model = "-".join(["claude", family.lower(), major, *([minor] if minor else [])])
        versions[model] = int(major), int(minor or 0)
        start = None if side is None else (side, int(length.replace(",", "")))
        if start in tiers.setdefault(model, {}):
            raise Unrecognized(f"{name!r} is listed twice")
        tiers[model][start] = rates
    prices = {}
    for model, found in tiers.items():
        multipliers = {"us_only": Decimal(multiplier)} if versions[model] >= us_only_from else {}
        try:
            prices[model] = Price(_by_length(model, found), multipliers)
        except ValueError as error:
            raise Unrecognized(f"{model}: {error}") from error
        if model in _DATED:
            prices[_DATED[model]] = prices[model]
    if not prices:
        raise Unrecognized("the page lists no models")
    return prices


def _section(text, heading):
    """The text under a heading, up to the next one of any level."""
    parts = re.split(rf"^{re.escape(heading)}\n", text, flags=re.MULTILINE)
    if len(parts) != 2:
        raise Unrecognized(f"there is not exactly one heading {heading!r}")
    return re.split(r"^#+ ", parts[1], maxsplit=1, flags=re.MULTILINE)[0]


def _rows(section, header):
    """The cells of each row of the only table in a section, which must have this header."""
    lines = [line for line in section.splitlines() if line.lstrip().startswith("|")]
    rows = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in lines]
    if len(rows) < 3 or rows[0] != header:
        raise Unrecognized("the columns of the price table have changed")
    if not all(re.fullmatch(r":?-+:?", cell) for cell in rows[1]):
        raise Unrecognized("the price table has no line under its header")
    for row in rows[1:]:
        if len(row) != len(header):
            raise Unrecognized(f"a row has {len(row)} cells and not {len(header)}: {row[0]!r}")
    return rows[2:]


def _amount(cell, notes):
    match = _AMOUNT.fullmatch(cell)
    if match is None or not Decimal(match[1]):
        raise Unrecognized(f"not a price: {cell!r}")
    if match[2] is not None:
        note = notes.get(match[2], "")
        if not any(re.fullmatch(known, note) for known in _KNOWN_NOTES):
            raise Unrecognized(f"the price {cell!r} has an unknown note: {note!r}")
    return Decimal(match[1])


def _by_length(model, found):
    """Tiers from the rates of a model's rows, by None or by (side, prompt length)."""
    if list(found) == [None]:
        return {0: found[None]}
    lengths = {start[1] for start in found if start is not None}
    if len(found) != 2 or len(lengths) != 1 or None in found:
        raise Unrecognized(f"{model} has prices for some prompt lengths and not for others")
    length = lengths.pop()
    return {0: found["up to", length], length: found["over", length]}


_OPENAI_SHORT = ["Short context input", "Short context output", "Short context cached input",
                 "Short context 30m write", "Short context 12h write"]
_OPENAI_LONG = [name.replace("Short", "Long") for name in _OPENAI_SHORT]
_OPENAI_PLAIN = ["Input", "Output", "Cached input"]
_OPENAI_RATES = ("input", "output", "cached_input", "cache_write")
_OPENAI_MODEL = re.compile(r"(gpt-[a-z0-9.-]+)(?: \(<(\d+)K context length\))?")
_OPENAI_LONG_RULE = re.compile(
    r"^For models and service tiers with \*\*Long\*\* rates, use \*\*Short\*\* for requests with "
    r"up to ([\d,]+) input tokens, including cached input\. Above ([\d,]+) input tokens, Long "
    r"rates apply to all input and output tokens in that request\.$", re.MULTILINE)
_OPENAI_REGIONAL = re.compile(
    r"^Regional processing \(data residency\) adds (\d+)% for models released on or after "
    r"[A-Z][a-z]+ \d+, \d{4}\. FedRAMP adds \d+%\. For \S+ \w+, the total premium is \d+% when "
    r"both apply\. \[Private Inference\]\(\S+\) \(alpha\) adds \d+% to standard token rates and uses "
    r"confidential computing to help protect prompts and responses during processing\.$",
    re.MULTILINE)
# What may stand beside the two tables. Anything else could be a condition on their prices.
_OPENAI_BESIDE = re.compile(
    r"|Fast|<a id=\"[\w-]+\"></a>|For GPT.*, model token rates for \[eligible background requests\]"
    r"\(\S+\) are \d+% below Standard for the \S+ completion window and \d+% below Standard for "
    r"the \S+ completion window\.")


def parse_openai(text):
    """Read the Standard prices of the flagship models from the pricing page.

    The page says which models regional processing costs more for by their release dates, which it
    does not give. So all of them get the multiplier. The surcharges for FedRAMP and for Private
    Inference are left out: both need an arrangement with OpenAI.
    """
    text = text.replace("\r\n", "\n")
    limits = _OPENAI_LONG_RULE.findall(text)
    regional = _OPENAI_REGIONAL.findall(text)
    if len(limits) != 1 or limits[0][0] != limits[0][1]:
        raise Unrecognized("the rule for long prompts is not where it was")
    if len(regional) != 1:
        raise Unrecognized("the price of regional processing is not where it was")
    if len(re.findall(r"^ *Prices per 1M tokens\.\n\s*Standard\n\s*### Standard pricing data\n",
                      text, re.MULTILINE)) != 1:
        raise Unrecognized("the page does not say what the Standard prices are for")
    limit = int(limits[0][0].replace(",", ""))
    multipliers = {"regional": 1 + Decimal(regional[0]) / 100}
    tables = [[]]
    for line in map(str.strip, _section(text, "### Standard pricing data").splitlines()):
        if line.startswith("|"):
            tables[-1].append(line)
        elif not _OPENAI_BESIDE.fullmatch(line):
            raise Unrecognized(f"unknown text beside the Standard prices: {line[:80]!r}")
        elif tables[-1]:
            tables.append([])
    tables = [table for table in tables if table]
    if len(tables) != 2:
        raise Unrecognized(f"there are {len(tables)} tables of Standard prices and not 2")
    prices = {}
    for table, header in zip(tables, (_OPENAI_SHORT + _OPENAI_LONG, _OPENAI_PLAIN)):
        for name, *cells in _rows("\n".join(table), ["Model", *header]):
            match = _OPENAI_MODEL.fullmatch(name)
            if match is None or match[2] is not None and int(match[2]) * 1000 != limit:
                raise Unrecognized(f"unknown kind of model: {name!r}")
            if match[1] in prices:
                raise Unrecognized(f"{match[1]} is listed twice")
            tiers = {0: _openai_rates(match[1], cells[:5])}
            if len(cells) > 5:
                tiers[limit] = _openai_rates(match[1], cells[5:])
            try:
                prices[match[1]] = Price(tiers, multipliers)
            except ValueError as error:
                raise Unrecognized(f"{match[1]}: {error}") from error
    if not prices:
        raise Unrecognized("the page lists no models")
    return prices


def _openai_rates(model, cells):
    # The 12-hour write is not for the Chat Completions API.
    cells = [*cells, "-"][:4]
    if "-" in cells[:2]:
        raise Unrecognized(f"{model} has no price for input or output")
    rates = [cells[0] if cell == "-" else cell for cell in cells]
    if not all(re.fullmatch(r"\$\d+(?:\.\d+)?", rate) and Decimal(rate[1:]) for rate in rates):
        raise Unrecognized(f"not a price for {model}: {cells!r}")
    return {name: Decimal(rate[1:]) for name, rate in zip(_OPENAI_RATES, rates)}


_CATALOG_RATES = {"input_cost_per_token": "input", "output_cost_per_token": "output",
                  # Reasoning is counted as output, so the higher of the two has to do for both.
                  "output_cost_per_reasoning_token": "output",
                  "cache_read_input_token_cost": "cached_input",
                  "input_cost_per_token_cache_hit": "cached_input",
                  "cache_creation_input_token_cost": "cache_write"}
_CATALOG_RATE = re.compile(rf"({'|'.join(_CATALOG_RATES)})(?:_above_(\d+)k_tokens)?")
# The endpoint could be in a region. The reply does not say, so the highest of these applies. They are
# not added up, although for some models a FedRAMP endpoint in a region costs both.
_CATALOG_REGIONAL = {"regional_processing_uplift_multiplier_us", "fedramp_uplift_multiplier",
                     "regional_processing_uplift_multiplier_eu", "inference_geo_us_multiplier",
                     "regional_endpoint_uplift_multiplier"}
_MONEY = re.compile(r"cost|pric|multiplier|dbu|fee|peak|discount|surcharge|uplift|bill|free|credit|"
                    r"charge|usd")
# Fields about money for things that the adapter never asks for.
_CATALOG_UNUSED = re.compile("|".join((
    # Service tiers and batches.
    r"(input_cost_per_token|output_cost_per_token|cache_read_input_token_cost|"
    r"cache_creation_input_token_cost)_(\w+_)?(batches|flex|priority|fast|ultrafast|balanced|"
    r"deferred|decisions)(_\w+)?",
    # Longer cache lifetimes.
    r"cache_creation_input_token_cost_above_(1|12)hr(_\w+)?",
    # Input and output other than text.
    r"(input|output|cache_read_input|cache_creation_input)_(\w+_)?(audio|image|video|character|"
    r"pixel)(_\w+)?",
    # Tools that providers run.
    r"(search_context|google_maps_grounding)_cost_per_query|web_search_cost_per_request|"
    r"web_search_billing_unit|search_free_requests|code_interpreter_cost_per_session",
    # Discounts. The catalog's rates are those of the peak hours.
    r"background_completion_window_discount_multiplier_\w+|peak_hours")))
_NOTE_ON_MONEY = re.compile(r"[$%]|\d ?x\b|\b(?:pric|cost|rate|charg|bill|discount|promot|"
                            r"provision|free|fee|tier|introduct|list\b)", re.IGNORECASE)
# Notes that say nothing which the fields do not, or that are about things never asked for.
_KNOWN_CATALOG_NOTE = re.compile(
    r"For prompts over 272K input tokens, OpenAI charges 2x input/cache and 1\.5x output for the "
    r"full request|(Batch|Flex|Fast|Ultrafast|12-hour cache writes|Audio input|Web search|"
    r"Background requests)\b[^.]*(\.\d[^.]*)*|The current Bifrost schema has no dedicated "
    r"Fast-above-272K pricing fields, so the Fast fields here represent short-context Fast pricing|"
    r"\*_ultrafast fields\b.*|Regional processing adds 10%, FedRAMP adds 10%, but the combined "
    r"premium is 10% \(not 20%\) when both apply")


def parse_bifrost(text, models):
    """Read the prices of `models` from Bifrost's catalog, leaving out any that it does not have."""
    try:
        # Decimal keeps every digit. A float could be a little less than what was published.
        data = json.loads(text, parse_float=Decimal, parse_int=Decimal, parse_constant=_no_constant,
                          object_pairs_hook=_no_duplicates)
    except ValueError as error:
        raise Unrecognized(f"the catalog is not JSON that can be read: {error}") from error
    if not isinstance(data, dict) or not data or \
            not all(isinstance(entry, dict) for entry in data.values()):
        raise Unrecognized("the catalog is not a list of models")
    found = {}
    for key, entry in data.items():
        provider = entry.get("provider")
        if not isinstance(provider, str):
            continue
        # The provider is part of some keys and not of others.
        name = f"{provider}/{key.removeprefix(provider + '/')}"
        # An entry for each mode has its own prices, and the adapter uses chat.
        if name in models and entry.get("mode") == "chat":
            if name in found:
                raise Unrecognized(f"the catalog lists {name} twice")
            try:
                found[name] = _catalog_price(entry)
            except (ValueError, TypeError, AttributeError) as error:
                raise Unrecognized(f"{name}: {error}. Its price can be set by hand") from error
    return found


def _catalog_price(entry):
    """The Price in a catalog entry. Raises ValueError if any of it is not understood."""
    rates, regional = {}, [Decimal(1)]
    _collect(entry, rates, regional)
    base = rates.get(0, {})
    if not base.get("input") or not base.get("output"):
        # The catalog also has 0 for a price that it does not know.
        raise ValueError("it has no price for input or output")
    for name in ("cached_input", "cache_write"):
        if not base.get(name):  # 0 here means no price of its own, not that it is free
            for tier in rates.values():
                tier.pop(name, None)
    tiers = {}
    for start in sorted(rates):
        if start and rates[start].keys() != base.keys():
            raise ValueError(f"it does not have every price for prompts over {start} tokens")
        tiers[start] = {name: rates[start][name].scaleb(6)
                        for name in _OPENAI_RATES if name in rates[start]}
    return Price(tiers, {} if max(regional) == 1 else {"regional": max(regional)})


def _collect(fields, rates, regional):
    """Add what `fields` says about prices, keeping the highest where it says more than one."""
    for name, value in fields.items():
        rate = _CATALOG_RATE.fullmatch(name)
        if value is None or _CATALOG_UNUSED.fullmatch(name):
            continue
        if name in ("metadata", "comment"):
            _check_notes(value)
        elif rate is not None:
            # "Above" can mean from that length on: xAI's rates do.
            start = 0 if rate[2] is None else int(rate[2]) * 1000 - 1
            tier, kind = rates.setdefault(start, {}), _CATALOG_RATES[rate[1]]
            tier[kind] = max(_catalog_amount(name, value), tier.get(kind, Decimal(0)))
        elif name in _CATALOG_REGIONAL:
            regional.append(_catalog_amount(name, value))
        elif name == "off_peak_cost_multiplier":
            if _catalog_amount(name, value) > 1:
                raise ValueError("it costs more outside the peak hours")
        elif name == "provider_specific_entry":
            # "fast" is a service tier, and "us" is for inference that stays in the US.
            if not isinstance(value, dict) or not value.keys() <= {"us", "fast"}:
                raise ValueError(f"unknown field {name} {value!r}")
            regional += [_catalog_amount(name, value["us"])] if "us" in value else []
        elif name == "scheduled_pricing":
            # A change can come before the price is checked again.
            for change in value:
                _collect(change, rates, regional)
        elif _MONEY.search(name):
            raise ValueError(f"unknown field {name}")
        elif isinstance(value, dict):
            _collect(value, rates, regional)


def _catalog_amount(name, value):
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError(f"{name} is not an amount: {value!r}")
    if len(value.as_tuple().digits) > getcontext().prec:
        raise ValueError(f"{name} has more digits than can be kept, so it would be rounded")
    return value


def _check_notes(value):
    if isinstance(value, dict):
        for item in value.values():
            _check_notes(item)
    elif isinstance(value, str):
        for sentence in re.split(r"[.;]\s+", value.strip().rstrip(".")):
            if _NOTE_ON_MONEY.search(sentence) and not _KNOWN_CATALOG_NOTE.fullmatch(sentence):
                raise ValueError(f"it has a note that might change its price: {sentence[:200]!r}")


def _no_constant(name):
    raise ValueError(f"{name} is not a number")


def _no_duplicates(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("a name appears twice in one object")
    return fields


SOURCES = {
    "anthropic": Source("https://platform.claude.com/docs/en/about-claude/pricing.md",
                        parse_anthropic),
    "openai": Source("https://developers.openai.com/api/docs/pricing.md", parse_openai),
    "bifrost": Source("https://getbifrost.ai/datasheet", parse_bifrost, asked=True),
}
