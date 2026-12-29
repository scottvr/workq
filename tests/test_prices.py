import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from tests.pricing import CHECKED, PAGE, PRICES, PriceWorld
from workq import anthropic, cli, prices
from workq.price_sources import Price, Unrecognized, parse_anthropic
from workq.prices import PriceError

HAIKU = "| Claude Haiku 4.5 | $1 / MTok | $1.25 / MTok | $2 / MTok | $0.10 / MTok | $5 / MTok |"
NEW = "| Claude Opus 9 | $6 / MTok | $7.50 / MTok | $12 / MTok | $0.60 / MTok | $30 / MTok |"
EXPIRED = CHECKED + timedelta(days=30)


def edited(old, new, page=PAGE):
    """The page with one place changed."""
    assert old in page, old
    return page.replace(old, new, 1)


def haiku(**amounts):
    rates = {**PRICES["claude-haiku-4-5"].rates(0),
             **{name: Decimal(amount) for name, amount in amounts.items()}}
    return Price({0: rates}, {})


class ShippedTest(unittest.TestCase):
    def test_every_model_the_adapter_knows_has_a_shipped_price(self):
        with tempfile.TemporaryDirectory() as empty:
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": empty}):
                table = prices.load()
        self.assertEqual(table.entries.keys(), {"anthropic", "openai"})
        self.assertLessEqual(anthropic.MODELS.keys(), table.entries["anthropic"].keys())
        for entries in table.entries.values():
            for entry in entries.values():
                self.assertTrue(entry.source.startswith("https://"))
        # A choice in the shipped copy would be ignored, so it must not have one.
        self.assertEqual((table.lifetime, table.extended), (prices.LIFETIME, {}))


class PageTest(unittest.TestCase):
    def test_every_published_amount_is_read(self):
        opus = PRICES["claude-opus-5-6"]
        self.assertEqual(opus.tiers, {0: {
            "input": Decimal(4), "cache_write_5m": Decimal(5), "cache_write_1h": Decimal(8),
            "cache_read": Decimal("0.20"), "output": Decimal(20)}})
        self.assertEqual(opus.multipliers, {"us_only": Decimal("1.1")})

    def test_a_price_that_depends_on_the_prompt_length(self):
        price = PRICES["claude-haiku-5-5"]
        self.assertEqual([price.rates(tokens)["input"] for tokens in (0, 100_000, 100_001)],
                         [Decimal("0.10"), Decimal("0.10"), Decimal("0.50")])

    def test_ids(self):
        self.assertEqual(PRICES["claude-haiku-4-5"], PRICES["claude-haiku-4-5-20251001"])
        self.assertIn("claude-opus-5", PRICES)
        self.assertIn("claude-mythos-5-2", PRICES)  # limited availability
        self.assertNotIn("claude-opus-4-1", PRICES)  # retired

    def test_us_only_inference_costs_more_only_where_it_exists(self):
        self.assertEqual(PRICES["claude-haiku-4-5"].multipliers, {})
        self.assertIn("us_only", PRICES["claude-sonnet-4-6"].multipliers)

    def test_windows_line_endings(self):
        self.assertEqual(parse_anthropic(PAGE.replace("\n", "\r\n")), PRICES)

    def test_anything_not_recognized_is_refused(self):
        long_row = next(line for line in PAGE.splitlines() if "for prompts over" in line)
        for name, page in {
            "nothing": "",
            "a web page": "<html><body>Pricing</body></html>",
            "a renamed column": edited("| Output tokens |", "| Output |"),
            "columns in another order": edited("5m cache writes | 1h cache writes",
                                               "1h cache writes | 5m cache writes"),
            "another column": edited("Output tokens |\n", "Output tokens | Batch |\n"),
            "a renamed section": edited("## Model pricing", "## Models"),
            "the section twice": PAGE + "\n## Model pricing\n",
            "another currency": edited("All prices are in USD.", "All prices are in EUR."),
            "another unit": edited(HAIKU, HAIKU.replace("$5 / MTok", "$5 / KTok")),
            "no amount": edited(HAIKU, HAIKU.replace("$5 / MTok", "Contact us")),
            "a starting price": edited(HAIKU, HAIKU.replace("$5", "From $5")),
            "a free model": edited(HAIKU, HAIKU.replace("$5", "$0")),
            "a missing cell": edited(HAIKU, HAIKU.replace(" $5 / MTok |", "")),
            "another kind of name": edited(HAIKU, HAIKU.replace("Haiku 4.5", "Haiku Next")),
            "an unknown remark": edited(HAIKU, HAIKU.replace("4.5", "4.5 (until March)")),
            "an unknown linked remark": edited(HAIKU, HAIKU.replace("4.5", "4.5 ([beta](x))")),
            "a model twice": edited(HAIKU, f"{HAIKU}\n{HAIKU}"),
            "one prompt length only": edited(long_row + "\n", ""),
            "a lower price for long prompts": edited(long_row, long_row.replace("$2.50", "$0.40")),
            "a note that is missing": edited(HAIKU, HAIKU.replace("$5 / MTok",
                                                                  "$5 / MTok<sup>9</sup>")),
            "a note about a coming increase": edited("will not occur", "will occur"),
            "other terms for US-only inference": edited("incurs a 1.1x multiplier on all token",
                                                        "incurs a 1.1x multiplier on some token"),
        }.items():
            with self.subTest(name), self.assertRaises(Unrecognized):
                parse_anthropic(page)


class PricesTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.world = PriceWorld(self, Path(directory.name).resolve())

    def publish(self, **amounts):
        """Change prices of Claude Haiku 4.5 on the page."""
        cells = [f"${amount:f} / MTok" for amount in haiku(**amounts).rates(0).values()]
        self.world.page = edited(HAIKU, f"| Claude Haiku 4.5 | {' | '.join(cells)} |")

    def price(self, model="claude-haiku-4-5"):
        return prices.load().entries["anthropic"][model].price

    def changes(self, refreshed, model="claude-haiku-4-5"):
        return [(change.kind, change.what, change.old, change.new)
                for change in refreshed.changes if change.model == model]

    def run_command(self, *args, answer=None):
        """Run `workq prices`, in a terminal where a person types `answer` if there is one."""
        out, err = io.StringIO(), io.StringIO()
        stdin = io.StringIO("" if answer is None else answer + "\n")
        stdin.isatty = lambda: answer is not None
        with (mock.patch("sys.stdin", stdin), contextlib.redirect_stdout(out),
              contextlib.redirect_stderr(err)):
            status = cli.main(["prices", *map(str, args)])
        return status, out.getvalue(), err.getvalue()

    # Refreshing

    def test_an_unchanged_page_only_renews_the_date(self):
        self.world.today += timedelta(days=9)
        self.assertEqual(prices.refresh("anthropic").changes, [])
        entry = prices.load().entries["anthropic"]["claude-haiku-4-5"]
        self.assertEqual((entry.price, entry.checked), (haiku(), self.world.today))

    def test_an_increase_applies_at_once(self):
        self.publish(output=6)
        refreshed = prices.refresh("anthropic")
        self.assertEqual(self.changes(refreshed), [("increase", "output", 5, 6)])
        self.assertEqual(self.price(), haiku(output=6))

    def test_a_decrease_waits_for_a_person(self):
        self.publish(output=4)
        refreshed = prices.refresh("anthropic")
        self.assertEqual(self.changes(refreshed), [("decrease", "output", 5, 4)])
        self.assertEqual(self.price(), haiku())
        prices.confirm_decreases(refreshed)
        self.assertEqual(self.price(), haiku(output=4))

    def test_an_increase_applies_while_a_decrease_of_the_same_model_waits(self):
        self.publish(input="1.10", output=4)
        prices.refresh("anthropic")
        self.assertEqual(self.price(), haiku(input="1.10"))

    def test_a_price_kept_above_the_published_one_counts_as_checked(self):
        self.publish(output=4)
        self.world.today = EXPIRED
        prepared = prices.ready("anthropic", "claude-haiku-4-5")
        self.assertEqual(prepared.prices["claude-haiku-4-5"], haiku())
        self.assertIsNone(prices.ready("anthropic", "claude-haiku-4-5").refresh)
        self.assertEqual(self.world.fetched, 1)

    def test_a_decrease_is_not_confirmed_once_the_price_has_moved_again(self):
        self.publish(output=4)
        refreshed = prices.refresh("anthropic")
        self.publish(output=7)
        prices.refresh("anthropic")
        with self.assertRaisesRegex(PriceError, "Refresh again"):
            prices.confirm_decreases(refreshed)
        self.assertEqual(self.price(), haiku(output=7))

    def test_a_new_prompt_length_limit_keeps_the_higher_price_everywhere(self):
        self.world.page = PAGE.replace("100,000", "200,000")
        refreshed = prices.refresh("anthropic")
        self.assertTrue(refreshed.decreases)
        self.assertEqual(self.price("claude-haiku-5-5"), PRICES["claude-haiku-5-5"])
        self.world.page = PAGE.replace("100,000", "50,000")
        self.assertEqual(prices.refresh("anthropic").decreases, [])
        self.assertEqual(self.price("claude-haiku-5-5").rates(50_001)["input"], Decimal("0.50"))

    def test_the_multiplier_for_us_only_inference_can_go_up(self):
        self.world.page = edited("incurs a 1.1x", "incurs a 1.2x")
        prices.refresh("anthropic")
        self.assertEqual(self.price("claude-opus-5-6").multipliers, {"us_only": Decimal("1.2")})

    def test_a_new_model_gets_a_price(self):
        self.world.page = edited(HAIKU, f"{HAIKU}\n{NEW}")
        refreshed = prices.refresh("anthropic")
        self.assertEqual([(change.kind, change.model) for change in refreshed.changes],
                         [("new", "claude-opus-9")])
        self.assertEqual(self.price("claude-opus-9").rates(0)["output"], 30)

    def test_a_model_that_is_no_longer_listed_keeps_its_price_until_it_expires(self):
        self.world.page = edited(HAIKU + "\n", "")
        self.world.today = EXPIRED - timedelta(days=1)
        self.assertEqual(self.changes(prices.refresh("anthropic")), [("unlisted", "", None, None)])
        self.assertEqual(prices.ready("anthropic", "claude-haiku-4-5").prices["claude-haiku-4-5"],
                         haiku())
        self.world.today = EXPIRED
        with self.assertRaisesRegex(PriceError, "no longer lists it"):
            prices.ready("anthropic", "claude-haiku-4-5")
        self.assertNotIn("claude-haiku-4-5",
                         prices.ready("anthropic", "claude-opus-5-6").prices)

    def test_a_failed_refresh_keeps_the_old_table(self):
        self.publish(output=6)
        prices.refresh("anthropic")
        before = prices.default_path().read_bytes()
        for page in (OSError("no network"), Unrecognized("HTTP 404 instead of the page"),
                     edited("| Output tokens |", "| Output |")):
            with self.subTest(page=str(page)[:30]):
                self.world.page = page
                with self.assertRaises(PriceError):
                    prices.refresh("anthropic")
                self.assertEqual(prices.default_path().read_bytes(), before)

    # Before a task

    def test_prices_that_have_not_expired_are_not_checked(self):
        self.world.today = EXPIRED - timedelta(days=1)
        self.assertEqual(prices.ready("anthropic", "claude-haiku-4-5"), prices.Ready(PRICES))
        self.assertEqual(self.world.fetched, 0)

    def test_expired_prices_are_refreshed(self):
        self.world.today = EXPIRED
        self.publish(output=6)
        prepared = prices.ready("anthropic", "claude-haiku-4-5")
        self.assertEqual(prepared.prices["claude-haiku-4-5"], haiku(output=6))
        self.assertEqual(self.changes(prepared.refresh), [("increase", "output", 5, 6)])

    def test_when_a_refresh_fails_expired_prices_are_refused_until_one_works(self):
        self.world.today = EXPIRED
        self.world.page = OSError("no network")
        with self.assertRaisesRegex(PriceError, "no network.*workq prices refresh"):
            prices.ready("anthropic", "claude-haiku-4-5")
        self.world.page = PAGE
        self.assertEqual(prices.ready("anthropic", "claude-haiku-4-5").prices, PRICES)

    def test_an_extension_allows_expired_prices_until_it_ends(self):
        self.world.today = EXPIRED
        self.world.page = OSError("no network")
        self.assertEqual(self.run_command("extend", 5)[0], 0)
        self.assertEqual(prices.ready("anthropic", "claude-haiku-4-5").prices, PRICES)
        self.world.today += timedelta(days=5)
        with self.assertRaises(PriceError):
            prices.ready("anthropic", "claude-haiku-4-5")

    def test_a_refresh_ends_an_extension(self):
        prices.extend(300)
        prices.refresh("anthropic")
        self.world.today = EXPIRED
        self.world.page = OSError("no network")
        with self.assertRaises(PriceError):
            prices.ready("anthropic", "claude-haiku-4-5")

    def test_the_contributor_can_change_how_long_prices_last(self):
        self.assertEqual(self.run_command("lifetime", 7)[0], 0)
        self.world.today += timedelta(days=7)
        prices.ready("anthropic", "claude-haiku-4-5")
        self.assertEqual(self.world.fetched, 1)
        self.assertEqual(prices.load().lifetime, 7)  # a refresh keeps the choice

    def test_a_price_from_the_future_counts_as_expired(self):
        self.world.today -= timedelta(days=2)
        prices.ready("anthropic", "claude-haiku-4-5")
        self.assertEqual(self.world.fetched, 1)

    def test_a_provider_without_prices_has_nothing_to_check(self):
        self.world.today = EXPIRED
        self.assertEqual(prices.ready("local", "llama"), prices.Ready({}))
        self.assertEqual(self.world.fetched, 0)

    # The files

    def test_the_price_checked_last_applies(self):
        self.publish(output=6)
        prices.refresh("anthropic")
        self.assertEqual(self.price(), haiku(output=6))  # its own, on the same day
        shipped = json.loads(self.world.shipped.read_text())
        shipped["prices"]["anthropic"]["claude-haiku-4-5"]["checked"] = str(EXPIRED)
        self.world.shipped.write_text(json.dumps(shipped))
        self.assertEqual(self.price(), haiku(output=6))  # the shipped one is from the future
        self.world.today = EXPIRED
        self.assertEqual(self.price(), haiku())

    def test_a_file_that_cannot_be_read_stops_paid_calls(self):
        prices.refresh("anthropic")
        good = prices.default_path().read_text()
        for text in ("", "[]", good[:-20], good.replace('"format": 1', '"format": 2'),
                     good.replace('"output": "5"', '"output": 5'),
                     good.replace('"output": "5"', '"output": "NaN"'),
                     good.replace('"output": "5"', '"output": "-5"'),
                     good.replace('"output": "5"', '"output": "five"')):
            with self.subTest(text[:30]):
                self.assertNotEqual(text, good)
                prices.default_path().write_text(text)
                with self.assertRaisesRegex(PriceError, "cannot read the prices"):
                    prices.ready("anthropic", "claude-haiku-4-5")
                self.assertEqual(self.run_command()[0], 1)
                self.assertEqual(self.run_command("refresh")[0], 1)
                self.assertEqual(prices.default_path().read_text(), text)

    # The command

    def test_it_shows_the_table_and_its_age(self):
        self.world.today += timedelta(days=12)
        status, out, _ = self.run_command()
        self.assertEqual(status, 0)
        self.assertIn("source: https://platform.claude.com/", out)
        row = next(line.split() for line in out.splitlines() if "claude-opus-5-6" in line)
        self.assertEqual(row, ["claude-opus-5-6", "4", "5", "8", "0.20", "20", "x1.1",
                               "2026-12-29", "12d", "2027-01-28"])
        self.assertIn("claude-haiku-5-5 (over 100000 tokens)  0.50", out)
        self.world.today = EXPIRED
        self.assertIn("EXPIRED", self.run_command()[1])
        self.assertEqual(self.world.fetched, 0)

    def test_a_decrease_is_applied_only_when_a_person_says_yes(self):
        self.publish(output=4)
        for answer, output in ((None, 5), ("", 5), ("n", 5), ("y", 4)):
            with self.subTest(answer):
                status, out, _ = self.run_command("refresh", answer=answer)
                self.assertEqual(status, 0)
                self.assertIn("claude-haiku-4-5: output 5 -> 4 (lower, not applied)", out)
                self.assertEqual(self.price(), haiku(output=output))
        self.assertIn("no changes", self.run_command("refresh")[1])

    def test_a_refresh_shows_increases_and_new_models(self):
        self.publish(output=6)
        self.world.page = edited("| Claude Haiku 4.5 |", f"{NEW}\n| Claude Haiku 4.5 |",
                                 self.world.page)
        out = self.run_command("refresh")[1]
        self.assertIn("claude-haiku-4-5: output 5 -> 6 (applied)", out)
        self.assertIn("claude-opus-9: new: input $6", out)

    def test_a_failed_refresh_says_so(self):
        self.world.page = OSError("no network")
        status, _, err = self.run_command("refresh")
        self.assertEqual(status, 1)
        self.assertIn("no network", err)
        self.assertIn("The old prices are kept", err)

    def test_days_must_make_sense(self):
        for action in ("extend", "lifetime"):
            for days in (0, 10**9):
                with self.subTest(action, days=days):
                    status, _, err = self.run_command(action, days)
                    self.assertEqual(status, 1)
                    self.assertIn("number of days", err)
        self.assertFalse(prices.default_path().exists())


if __name__ == "__main__":
    unittest.main()
