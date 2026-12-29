"""Prices for tests, from saved excerpts of what providers publish and never from the network."""
import os
from datetime import date
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from workq import price_sources, prices

PAGE = Path(__file__).with_name("anthropic_pricing.md").read_text(encoding="utf-8")
PRICES = price_sources.parse_anthropic(PAGE)
OPENAI_PAGE = Path(__file__).with_name("openai_pricing.md").read_text(encoding="utf-8")
CATALOG = Path(__file__).with_name("bifrost_datasheet.json").read_text(encoding="utf-8")
CHECKED = date(2026, 12, 29)
EMPTY_TABLE = '{"format": 1, "lifetime_days": 30, "extended_until": {}, "prices": {}}'


class PriceWorld:
    """A state directory, a clock and what providers publish, for one test.

    `page` is Anthropic's, `openai_page` OpenAI's and `catalog` Bifrost's. Each is a text, or an
    exception to raise. `fetched` counts the reads. The shipped table has the prices of the two
    saved pages, checked on CHECKED.
    """

    def __init__(self, test, directory):
        self.today, self.page, self.fetched = CHECKED, PAGE, 0
        self.openai_page, self.catalog = OPENAI_PAGE, CATALOG
        self.shipped = Path(directory) / "shipped.json"
        self.shipped.write_text(EMPTY_TABLE)
        for patch in (mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(directory)}),
                      mock.patch.object(prices, "SHIPPED", self.shipped),
                      mock.patch.object(prices, "today", lambda: self.today),
                      mock.patch.object(price_sources, "fetch", self._fetch)):
            patch.start()
            test.addCleanup(patch.stop)
        prices.refresh("anthropic")
        prices.refresh("openai")
        os.replace(prices.default_path(), self.shipped)
        self.fetched = 0

    def _fetch(self, url):
        self.fetched += 1
        page = {"platform.claude.com": self.page, "developers.openai.com": self.openai_page,
                "getbifrost.ai": self.catalog}[urlsplit(url).hostname]
        if isinstance(page, Exception):
            raise page
        return page
