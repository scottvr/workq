"""Prices for tests, from a saved excerpt of Anthropic's pricing page and never from the network."""
import os
from datetime import date
from pathlib import Path
from unittest import mock

from workq import price_sources, prices

PAGE = Path(__file__).with_name("anthropic_pricing.md").read_text(encoding="utf-8")
PRICES = price_sources.parse_anthropic(PAGE)
CHECKED = date(2026, 12, 29)
EMPTY_TABLE = '{"format": 1, "lifetime_days": 30, "extended_until": {}, "prices": {}}'


class PriceWorld:
    """A state directory, a clock and a pricing page for one test.

    `page` is what the provider publishes, or an exception to raise. `fetched` counts the reads.
    The shipped table has the prices of the saved page, checked on CHECKED.
    """

    def __init__(self, test, directory):
        self.today, self.page, self.fetched = CHECKED, PAGE, 0
        self.shipped = Path(directory) / "shipped.json"
        self.shipped.write_text(EMPTY_TABLE)
        for patch in (mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(directory)}),
                      mock.patch.object(prices, "SHIPPED", self.shipped),
                      mock.patch.object(prices, "today", lambda: self.today),
                      mock.patch.object(price_sources, "fetch", self._fetch)):
            patch.start()
            test.addCleanup(patch.stop)
        prices.refresh("anthropic")
        os.replace(prices.default_path(), self.shipped)
        self.fetched = 0

    def _fetch(self, url):
        self.fetched += 1
        if isinstance(self.page, Exception):
            raise self.page
        return self.page
