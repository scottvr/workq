"""OpenAI's pricing page, Bifrost's catalog, and prices that a contributor adds or sets."""
import contextlib
import io
import json
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from tests.pricing import CATALOG, CHECKED, OPENAI_PAGE, PriceWorld
from workq import cli, openai, prices
from workq.price_sources import Unrecognized, parse_bifrost, parse_openai
from workq.prices import PriceError

EXPIRED = CHECKED + timedelta(days=30)
LUNA = "openai/gpt-6-luna"
MINI = "| gpt-4o-mini | $0.15 | $0.60 | $0.075 |"


def edited(old, new, page=OPENAI_PAGE):
    assert old in page, old
    return page.replace(old, new, 1)


def rates(input, output, cached_input=None, cache_write=None):
    given = {"input": input, "output": output, "cached_input": cached_input,
             "cache_write": cache_write}
    return {name: Decimal(rate) for name, rate in given.items() if rate is not None}


def catalog(key="gpt-6-luna", **fields):
    """The saved catalog with fields of one entry changed, or removed where they are None."""
    data = json.loads(CATALOG)
    data[key].update(fields)
    data[key] = {name: value for name, value in data[key].items() if value is not None}
    return json.dumps(data)


def small(**fields):
    """A catalog with one short entry, openai/small."""
    return json.dumps({"small": {"provider": "openai", "mode": "chat", "input_cost_per_token": 1e-6,
                                 "output_cost_per_token": 2e-6, **fields}})


class OpenAIPageTest(unittest.TestCase):
    def test_every_standard_price_is_read(self):
        found = parse_openai(OPENAI_PAGE)
        self.assertEqual(list(found), ["gpt-6.2-sol", "gpt-6-luna", "gpt-5.5", "gpt-5.4-pro",
                                       "gpt-5.4-mini", "gpt-4o-mini"])
        luna = found["gpt-6-luna"]
        self.assertEqual(luna.tiers, {0: rates("0.10", "0.50", "0.01", "0.125"),
                                      272_000: rates("0.20", "0.75", "0.02", "0.25")})
        self.assertEqual(luna.multipliers, {"regional": Decimal("1.1")})
        self.assertEqual(luna.rates(272_000)["input"], Decimal("0.10"))
        self.assertEqual(found["gpt-4o-mini"].tiers, {0: rates("0.15", "0.60", "0.075", "0.15")})

    def test_a_dash_costs_the_same_as_input(self):
        self.assertEqual(parse_openai(OPENAI_PAGE)["gpt-5.4-pro"].rates(0),
                         rates(30, 180, 30, 30))

    def test_windows_line_endings(self):
        self.assertEqual(parse_openai(OPENAI_PAGE.replace("\n", "\r\n")), parse_openai(OPENAI_PAGE))

    def test_anything_not_recognized_is_refused(self):
        for name, page in {
            "nothing": "",
            "a web page": "<html><body>Pricing</body></html>",
            "a renamed column": edited("| Cached input |", "| Cached |"),
            "other columns first": edited("input | Short context output",
                                          "output | Short context input"),
            "no section": edited("### Standard pricing data", "### Prices"),
            "the section twice": OPENAI_PAGE + "\n### Standard pricing data\n",
            "another unit": edited("Prices per 1M tokens.", "Prices per 1K tokens."),
            "another heading": edited("Standard\n", "Fast\n"),
            "another table": edited(MINI, f"{MINI}\n\n| Model | Input | Output | Cached input |\n"
                                          "| --- | --- | --- | --- |\n| gpt-4 | $1 | $1 | $1 |"),
            "a condition": edited(MINI, f"{MINI}\n\nPrices double in January."),
            "no amount": edited(MINI, MINI.replace("$0.60", "Contact us")),
            "no price for output": edited(MINI, MINI.replace("$0.60", "-")),
            "a free model": edited(MINI, MINI.replace("$0.60", "$0.00")),
            "an amount with a note": edited(MINI, MINI.replace("$0.60", "$0.60*")),
            "a missing cell": edited(MINI, MINI.replace(" $0.60 |", "")),
            "another kind of name": edited(MINI, MINI.replace("gpt-4o-mini", "gpt-4o-mini (beta)")),
            "a model twice": edited(MINI, f"{MINI}\n{MINI}"),
            "another length for one model": edited("(<272K", "(<200K"),
            "a rule for long prompts that differs": edited("Above 272,000", "Above 200,000"),
            "no rule for long prompts": edited("use **Short** for", "Short is for"),
            "a lower price for long prompts": edited("$0.20 | $0.75", "$0.01 | $0.75"),
            "another surcharge": edited("FedRAMP adds 10%.", "FedRAMP adds 10%. Mondays add 5%."),
            "other terms for regional processing": edited("adds 10% for models",
                                                           "adds a fee for models"),
        }.items():
            with self.subTest(name), self.assertRaises(Unrecognized):
                parse_openai(page)


class CatalogTest(unittest.TestCase):
    def one(self, text, model="openai/small"):
        return parse_bifrost(text, {model})[model]

    def test_only_the_models_asked_for_are_read(self):
        found = parse_bifrost(CATALOG, {LUNA, "anthropic/claude-haiku-5-5", "openai/gpt-9"})
        self.assertEqual(found.keys(), {LUNA, "anthropic/claude-haiku-5-5"})
        # "Above 272k" is read as from there on, the earlier of its two meanings.
        self.assertEqual(found[LUNA].tiers, {0: rates("0.10", "0.50", "0.01", "0.125"),
                                             271_999: rates("0.20", "0.75", "0.02", "0.25")})
        self.assertEqual(found[LUNA].multipliers, {"regional": Decimal("1.1")})
        self.assertEqual(found["anthropic/claude-haiku-5-5"].tiers, {
            0: rates("0.10", "0.50", "0.01", "0.125"),
            99_999: rates("0.50", "2.50", "0.05", "0.625")})

    def test_the_prices_of_the_two_sources_agree(self):
        page = parse_openai(OPENAI_PAGE)
        for model in ("gpt-6-luna", "gpt-6.2-sol"):
            self.assertEqual(self.one(CATALOG, f"openai/{model}").rates(0), page[model].rates(0))

    def test_no_digit_is_lost(self):
        # A float would make this 0.30 or less.
        self.assertEqual(self.one(small(input_cost_per_token=0)[:-2].replace(
            '"input_cost_per_token": 0', '"input_cost_per_token": 3.00000000000000000001E-7')
            + "}}").rates(0)["input"], Decimal("0.300000000000000000001"))
        with self.assertRaisesRegex(Unrecognized, "rounded"):
            self.one(small().replace("2e-06", "2." + "0" * 40 + "1e-06"))

    def test_the_highest_amount_applies(self):
        for fields, expected in (
                ({"output_cost_per_reasoning_token": 9e-6}, rates(1, 9)),
                ({"cache_read_input_token_cost": 1e-7, "input_cost_per_token_cache_hit": 3e-7},
                 rates(1, 2, "0.3")),
                ({"scheduled_pricing": [{"effective_at": "2027-01-01T08:00:00Z", "source": "x",
                                         "input_cost_per_token": 4e-6,
                                         "output_cost_per_token": 1e-6}]}, rates(4, 2)),
                ({"openai_chat_model_config": {"output_cost_per_token": 5e-6}}, rates(1, 5))):
            with self.subTest(fields):
                self.assertEqual(self.one(small(**fields)).tiers, {0: expected})

    def test_the_highest_regional_surcharge_applies(self):
        self.assertEqual(self.one(small()).multipliers, {})
        self.assertEqual(self.one(small(
            fedramp_uplift_multiplier=1.1, regional_processing_uplift_multiplier_eu=1.2,
            provider_specific_entry={"us": 1.1, "fast": 6})).multipliers,
            {"regional": Decimal("1.2")})

    def test_a_cache_price_of_nothing_is_not_a_price(self):
        self.assertEqual(self.one(small(cache_read_input_token_cost=0,
                                        cache_creation_input_token_cost=0)).tiers, {0: rates(1, 2)})

    def test_prices_for_what_is_never_asked_for_are_skipped(self):
        self.assertEqual(self.one(small(
            input_cost_per_token_priority=9, output_cost_per_token_above_272k_tokens_flex=9,
            cache_creation_input_token_cost_above_12hr=9, input_cost_per_audio_token=9,
            search_context_cost_per_query={"search_context_size_low": 9},
            off_peak_cost_multiplier=0.5, peak_hours={"timezone": "UTC"}, supports_vision=True,
            cache_read_input_token_cost=None,
            metadata={"notes": "Released in May. Fast is 2x Standard."})).tiers, {0: rates(1, 2)})

    def test_a_model_that_is_not_fully_understood_is_refused(self):
        for name, fields in {
            "no output": {"output_cost_per_token": None},
            "a price of nothing": {"input_cost_per_token": 0},
            "a negative price": {"input_cost_per_token": -1e-6},
            "a price in words": {"input_cost_per_token": "1e-6"},
            "a fee for each request": {"input_cost_per_request": 0.01},
            "an unknown kind of price": {"input_cost_per_token_on_sundays": 1e-6},
            "an unknown price inside": {"openai_provider_config": {"setup_fee": 1}},
            "tiers in another form": {"tiered_pricing": [{"range": [0, 1000]}]},
            "a long prompt with one price only": {"input_cost_per_token_above_200k_tokens": 2e-6},
            "a lower price for long prompts": {"input_cost_per_token_above_200k_tokens": 1e-7,
                                               "output_cost_per_token_above_200k_tokens": 1e-7},
            "a higher price at night": {"off_peak_cost_multiplier": 1.5},
            "another option": {"provider_specific_entry": {"moon": 1.1}},
            "scheduled prices in another form": {"scheduled_pricing": {"input_cost_per_token": 1}},
            "scheduled prices that are words": {"scheduled_pricing": ["soon"]},
            "scheduled prices that are a number": {"scheduled_pricing": 1},
            "a note on a promotion": {"comment": "These are promotional rates."},
            "a guess": {"metadata": {"notes": "Released in May. PROVISIONAL: same as last year."}},
        }.items():
            with self.subTest(name), \
                    self.assertRaisesRegex(Unrecognized, "openai/small: .*by hand"):
                self.one(small(**fields))
        # It does not matter to anyone who has not asked for that model.
        self.assertEqual(parse_bifrost(small(setup_fee=1), {LUNA}), {})

    def test_the_mode_and_provider_must_match(self):
        self.assertEqual(parse_bifrost(small(mode="responses"), {"openai/small"}), {})
        self.assertEqual(parse_bifrost(small(provider="azure"), {"openai/small"}), {})

    def test_what_is_not_a_catalog_is_refused(self):
        twice = {"small": json.loads(small())["small"]}
        twice["openai/small"] = twice["small"]
        for text in ("", "<html>", "[]", "{}", '{"a": 1}', json.dumps(twice),
                     small().replace("1e-06", "NaN"), small()[:-1] + ', "small": {}}',
                     small().replace('"mode"', '"input_cost_per_token": 0, "mode"')):
            with self.subTest(text[:40]), self.assertRaises(Unrecognized):
                parse_bifrost(text, {"openai/small"})


class OwnPricesTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.world = PriceWorld(self, Path(directory.name).resolve())

    def run_command(self, *args, answer=None):
        out, err = io.StringIO(), io.StringIO()
        stdin = io.StringIO("" if answer is None else answer + "\n")
        stdin.isatty = lambda: answer is not None
        with (mock.patch("sys.stdin", stdin), contextlib.redirect_stdout(out),
              contextlib.redirect_stderr(err)):
            status = cli.main(["prices", *map(str, args)])
        return status, out.getvalue(), err.getvalue()

    def price(self, provider="bifrost", model=LUNA):
        return prices.load().entries[provider][model].price

    def test_only_added_models_are_kept_and_refreshed(self):
        self.assertEqual(self.run_command("refresh")[0], 0)
        self.assertEqual(self.world.fetched, 2)  # nothing was added, so the catalog was not read
        status, out, _ = self.run_command("add", "bifrost", LUNA)
        self.assertEqual(status, 0)
        self.assertIn(f"{LUNA}: new: ", out)
        self.assertEqual(prices.load().entries["bifrost"].keys(), {LUNA})
        self.world.catalog = catalog(output_cost_per_token=6e-7)
        self.assertIn("output 0.5 -> 0.6 (applied)", self.run_command("refresh")[1])
        self.assertEqual(self.world.fetched, 6)
        self.assertEqual(self.price().rates(0)["output"], Decimal("0.6"))

    def test_a_lower_price_in_the_catalog_waits_for_a_person(self):
        prices.add("bifrost", LUNA)
        self.world.catalog = catalog(output_cost_per_token=4e-7)
        for answer, output in ((None, "0.5"), ("n", "0.5"), ("y", "0.4")):
            self.assertEqual(self.run_command("refresh", answer=answer)[0], 0)
            self.assertEqual(self.price().rates(0)["output"], Decimal(output))

    def test_an_expired_price_from_the_catalog_is_refreshed_before_a_task(self):
        prices.add("bifrost", LUNA)
        self.world.today = EXPIRED
        self.world.catalog = catalog(output_cost_per_token=6e-7)
        ready = prices.ready("bifrost", LUNA)
        self.assertEqual(ready.prices[LUNA].rates(0)["output"], Decimal("0.6"))
        self.world.today += timedelta(days=30)
        self.world.catalog = catalog(setup_fee=1)
        with self.assertRaisesRegex(PriceError, "setup_fee"):
            prices.ready("bifrost", LUNA)

    def test_a_model_that_cannot_be_added_changes_nothing(self):
        for provider, model, message in (("bifrost", "openai/gpt-9", "no price for openai/gpt-9"),
                                         ("openai", "gpt-6-luna", "kept already"),
                                         ("local", "llama", "cannot read the prices of local")):
            with self.subTest(provider):
                status, _, err = self.run_command("add", provider, model)
                self.assertEqual(status, 1)
                self.assertIn(message, err)
        self.assertFalse(prices.default_path().exists())

    def test_a_price_set_by_hand(self):
        self.assertEqual(self.run_command("set", "local", "llama", "--input", 0,
                                          "--output", 0)[0], 0)
        self.assertEqual(self.run_command("set", "gateway", "x/y", "--input", "1.50", "--output", 6,
                                          "--cached-input", "0.15", "--cache-write", 2)[0], 0)
        self.assertEqual(prices.ready("local", "llama").prices["llama"].tiers, {0: rates(0, 0)})
        self.assertEqual(self.price("gateway", "x/y").tiers, {0: rates("1.50", 6, "0.15", 2)})
        out = self.run_command()[1]
        self.assertIn("source: set by hand", out)
        # What the adapter needs is what the command asks for.
        for provider, model in (("local", "llama"), ("gateway", "x/y")):
            names = self.price(provider, model).rates(0).keys()
            self.assertLessEqual(openai.RATES, names)
            self.assertLessEqual(names, openai.RATES | openai.OPTIONAL_RATES)

    def test_a_price_set_by_hand_wins_until_it_is_removed(self):
        prices.add("bifrost", LUNA)
        for provider, model in (("bifrost", LUNA), ("openai", "gpt-6-luna")):
            with self.subTest(provider):
                self.assertEqual(self.run_command("set", provider, model, "--input", "0.01",
                                                  "--output", "0.02")[0], 0)
                self.assertEqual(self.run_command("refresh", answer="y")[0], 0)
                self.assertEqual(self.price(provider, model).tiers, {0: rates("0.01", "0.02")})
        # A newer shipped price does not replace it either.
        shipped = json.loads(self.world.shipped.read_text())
        self.world.today += timedelta(days=2)
        shipped["prices"]["openai"]["gpt-6-luna"]["checked"] = str(self.world.today)
        self.world.shipped.write_text(json.dumps(shipped))
        self.assertEqual(self.price("openai", "gpt-6-luna").tiers, {0: rates("0.01", "0.02")})
        self.assertIn("set by hand", self.run_command("add", "bifrost", LUNA)[2])
        self.assertIn("ships applies", self.run_command("remove", "openai", "gpt-6-luna")[1])
        self.assertEqual(self.price("openai", "gpt-6-luna").rates(0)["input"], Decimal("0.10"))
        self.assertEqual(self.run_command("remove", "bifrost", LUNA)[0], 0)
        self.assertNotIn("bifrost", prices.load().entries)
        self.assertEqual(self.run_command("remove", "bifrost", LUNA)[0], 1)

    def test_a_price_set_by_hand_expires_and_is_not_refreshed(self):
        self.run_command("set", "openai", "gpt-6-luna", "--input", 1, "--output", 2)
        self.world.today, self.world.fetched = EXPIRED, 0
        with self.assertRaisesRegex(PriceError, "set by hand.*workq prices set.*extend"):
            prices.ready("openai", "gpt-6-luna")
        self.assertEqual(self.world.fetched, 0)
        prices.extend(5)
        self.assertIn("gpt-6-luna", prices.ready("openai", "gpt-6-luna").prices)

    def test_amounts_and_names_must_make_sense(self):
        for amount in ("-1", "NaN", "much", "Infinity"):
            with self.subTest(amount), self.assertRaises(SystemExit):
                self.run_command("set", "local", "llama", "--input", amount, "--output", "1")
        self.assertEqual(self.run_command("set", "local", "", "--input", 1, "--output", 1)[0], 1)
        self.assertEqual(self.run_command("set", "anthropic", "claude-haiku-4-5", "--input", 1,
                                          "--output", 1)[0], 1)
        with self.assertRaises(SystemExit):
            self.run_command("set", "local", "llama", "--input", "1")
        self.assertFalse(prices.default_path().exists())

    def test_one_source_that_fails_does_not_stop_the_others(self):
        self.world.page = OSError("no network")
        self.world.openai_page = edited(MINI, MINI.replace("$0.60", "$0.70"))
        status, out, err = self.run_command("refresh")
        self.assertEqual(status, 1)
        self.assertIn("no network", err)
        self.assertIn("gpt-4o-mini: output 0.60 -> 0.70 (applied)", out)


if __name__ == "__main__":
    unittest.main()
