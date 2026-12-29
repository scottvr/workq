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
"""
import http.client
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable
from urllib.parse import urlsplit

TIMEOUT = 30  # seconds without any data
_MOST_BYTES = 5_000_000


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
    url: str
    parse: Callable  # from the text at `url` to a dict of Price by model ID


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


SOURCES = {
    "anthropic": Source("https://platform.claude.com/docs/en/about-claude/pricing.md",
                        parse_anthropic),
}
