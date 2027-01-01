import contextlib
import io
import json
import os
import socket
import tempfile
import threading
import unittest
from datetime import timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tests.pricing import PRICES, PriceWorld
from workq import anthropic, cli
from workq.anthropic import ADDED_TOKENS, AnthropicAdapter, ApiError
from workq.backend import Backend, BoundExceeded, CallFailed, CannotBound, Unsettled
from workq.ledger import Ledger, OverCap
from workq.price_sources import Price

KEY = "sk-ant-not-a-real-key"
HELLO = {"max_tokens": 100, "messages": [{"role": "user", "content": "Hi"}]}


def reply(model="claude-haiku-4-5", **usage):
    usage = {"input_tokens": 8, "output_tokens": 5, "cache_creation_input_tokens": 0,
             "cache_read_input_tokens": 0, "server_tool_use": None, "service_tier": "standard",
             **usage}
    return {"type": "message", "id": "msg_1", "role": "assistant", "model": model,
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "usage": usage}


def error(kind, message):
    return {"type": "error", "error": {"type": kind, "message": message}, "request_id": "req_1"}


class ServerTest(unittest.TestCase):
    """A local stand-in for the API. It lists requests in `received`, and gives `answer`.

    `answer` is a status and a body, or a function that returns them for a request's body.
    """

    def setUp(self):
        self.received = received = []
        self.answer = (200, reply())
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["content-length"]))
                received.append((self.path, dict(self.headers), json.loads(body)))
                if test.answer is None:  # hang up without a reply
                    return
                answer = test.answer
                status, answer = answer(received[-1][2]) if callable(answer) else answer
                self.send_response(status)
                if status == 307:
                    self.send_header("location", "/elsewhere")
                self.end_headers()
                self.wfile.write(answer if isinstance(answer, bytes)
                                 else json.dumps(answer).encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)

    def adapter(self, model="claude-haiku-4-5", **kwargs):
        return AnthropicAdapter(model, KEY, PRICES,
                                **{"base_url": self.url, "timeout": 10, **kwargs})

    def call(self, adapter, request=HELLO):
        self.ledger = Ledger(self.state / "ledger.sqlite3")
        return Backend(adapter, self.ledger, repo="o/r", task="wq-1", attempt="at-1", base="abc",
                       daily_cap=100, task_cap=100).call(request)


class BoundTest(unittest.TestCase):
    def bound(self, request, model="claude-haiku-4-5"):
        return AnthropicAdapter(model, KEY, PRICES).bound(request)

    def with_content(self, content):
        return {**HELLO, "messages": [{"role": "user", "content": content}]}

    def assert_declined(self, request, model="claude-haiku-4-5"):
        with self.assertRaises(CannotBound):
            self.bound(request, model)

    def test_a_short_request(self):
        body = json.dumps({**HELLO, "model": "claude-haiku-4-5"})
        self.assertEqual(self.bound(HELLO), Decimal(len(body) + ADDED_TOKENS + 5 * 100) / 10**6)

    def test_every_byte_of_text_counts(self):
        more = self.bound(self.with_content("x" * 1100)) - self.bound(self.with_content("x" * 100))
        self.assertEqual(more, Decimal("0.001"))

    def test_characters_that_normalize_to_longer_text(self):
        # U+FDFA is 3 bytes, 6 when escaped, and 33 in compatibility form.
        more = self.bound(self.with_content("\ufdfa" * 1000)) - self.bound(self.with_content(""))
        self.assertGreater(more, Decimal("0.032"))

    def test_input_is_never_more_than_the_context_window(self):
        self.assertEqual(self.bound(self.with_content("x" * 10**6)), Decimal("0.2005"))

    def test_thinking_sent_back_is_bounded_by_the_context_window(self):
        for block in ({"type": "thinking", "thinking": "", "signature": "x"},
                      {"type": "redacted_thinking", "data": "x"}):
            request = {**HELLO, "messages": [*HELLO["messages"],
                                             {"role": "assistant", "content": [block]}]}
            with self.subTest(block["type"]):
                # Priced as written to the cache, which may happen without being asked for.
                self.assertEqual(self.bound(request), Decimal("0.2505"))

    def test_input_that_may_be_written_to_the_cache_costs_more(self):
        full = self.with_content("x" * 10**6)
        text = {"type": "text", "text": "x" * 10**6}
        five, hour = ({"cache_control": {"type": "ephemeral", "ttl": ttl}} for ttl in ("5m", "1h"))
        default = {"cache_control": {"type": "ephemeral"}}
        result = {"type": "tool_result", "tool_use_id": "t", "content": [{**text, **hour}]}
        tool = {"name": "t", "input_schema": {}}
        for request, cost in (({**full, "cache_control": None}, "0.2005"),
                              ({**full, **default}, "0.2505"), ({**full, **five}, "0.2505"),
                              ({**full, **hour}, "0.4005"),
                              ({**full, "tools": [{**tool, **five}]}, "0.2505"),
                              ({**full, "system": [{**text, **hour}]}, "0.4005"),
                              (self.with_content([{**text, **five}]), "0.2505"),
                              (self.with_content([result]), "0.4005"),
                              ({**self.with_content([{**text, **hour}]), **five}, "0.4005")):
            with self.subTest(cost):
                self.assertEqual(self.bound(request), Decimal(cost))

    def test_a_cache_marker_without_a_known_price_is_declined(self):
        thinking = {"type": "thinking", "thinking": "", "signature": "x"}
        for marker in ({}, {"type": "persistent"}, {"type": "ephemeral", "ttl": "24h"}, "ephemeral",
                       {"type": "ephemeral", "ttl": ["5m"]}, {"type": "ephemeral", "scope": "x"}):
            with self.subTest(marker):
                self.assert_declined({**HELLO, "cache_control": marker})
        self.assert_declined(self.with_content(
            [{**thinking, "cache_control": {"type": "ephemeral"}}]))

    def test_a_workspace_may_default_to_us_only_inference(self):
        body = json.dumps({**HELLO, "model": "claude-opus-5-6"})
        self.assertEqual(self.bound(HELLO, "claude-opus-5-6"),
                         (4 * (len(body) + ADDED_TOKENS) + 20 * 100) * Decimal("1.1") / 10**6)

    def test_long_prompts_can_cost_more(self):
        self.assertLess(self.bound(self.with_content("x" * 90_000), "claude-haiku-5-5"),
                        Decimal("0.0111"))
        self.assertGreater(self.bound(self.with_content("x" * 100_000), "claude-haiku-5-5"),
                           Decimal("0.055"))

    def test_a_tool_loop_is_accepted(self):
        call = {"type": "tool_use", "id": "toolu_1", "name": "ls", "input": {"path": "."},
                "caller": {"type": "direct"}}
        self.bound({
            **HELLO, "model": "claude-haiku-4-5", "system": [{"type": "text", "text": "Be brief."}],
            "tools": [{"name": "ls", "description": "List", "input_schema": {"type": "object"}}],
            "tool_choice": {"type": "auto"}, "thinking": {"type": "disabled"},
            "messages": [
                {"role": "user", "content": "List it"},
                {"role": "assistant", "content": [
                    {"type": "text", "text": "Yes", "citations": None}, call]},
                {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": "a.txt"}]}]})

    def test_a_model_without_a_price_is_declined(self):
        self.assert_declined(HELLO, "claude-opus-9")

    def test_a_model_with_a_price_but_unknown_limits_is_declined(self):
        priced = {"claude-opus-9": PRICES["claude-opus-5-6"]}
        with self.assertRaisesRegex(CannotBound, "limits"):
            AnthropicAdapter("claude-opus-9", KEY, priced).bound(HELLO)

    def test_a_price_in_another_form_is_declined(self):
        known = PRICES["claude-haiku-4-5"]
        more = {0: {**known.rates(0), "surcharge": Decimal(1)}}
        for price in (Price(more, {}), Price(known.tiers, {"weekend": Decimal(2)})):
            with self.assertRaisesRegex(CannotBound, "form"):
                AnthropicAdapter("claude-haiku-4-5", KEY, {"claude-haiku-4-5": price}).bound(HELLO)

    def test_a_request_for_another_model_is_declined(self):
        self.assert_declined({**HELLO, "model": "claude-opus-5-6"})

    def test_output_must_be_limited(self):
        for most in (None, 0, True, "100", 64_001):
            with self.subTest(most):
                self.assert_declined({**HELLO, "max_tokens": most})
        self.assert_declined({"messages": HELLO["messages"]})

    def test_features_whose_cost_is_not_covered_are_declined(self):
        for extra in ({"speed": "fast"}, {"stream": True}, {"service_tier": "auto"},
                      {"container": "c"}, {"fallbacks": []}, {"inference_geo": "eu"},
                      {"output_config": {"format": {"type": "json_schema"}}},
                      {"tools": [{"type": "web_search_20260318", "name": "web_search"}]},
                      {"tools": [{"name": "t", "input_schema": {}, "strict": True}]}):
            with self.subTest(extra):
                self.assert_declined({**HELLO, **extra})

    def test_content_that_is_not_text_is_declined(self):
        image = {"type": "image", "source": {"type": "base64", "data": "x"}}
        for block in (image, {"type": "document"}, {"type": "text", "text": "x", "new": 1}, "text",
                      {"type": ["text"]}, {"type": "tool_result", "content": [image]}):
            with self.subTest(block):
                self.assert_declined(self.with_content([block]))


class SendTest(ServerTest):
    def test_the_request_and_its_cost(self):
        answer = self.call(self.adapter())
        ((path, headers, body),) = self.received
        self.assertEqual(path, "/v1/messages")
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(headers["anthropic-version"], "2026-10-21")
        self.assertEqual(body, {**HELLO, "model": "claude-haiku-4-5"})
        self.assertEqual(answer.output, reply())
        self.assertEqual(answer.cost, Decimal("0.000033"))
        self.assertEqual(self.ledger.unsettled(), [])

    def test_us_only_inference_costs_more(self):
        for geo, cost in (("global", "0.000132"), ("us", "0.0001452"), (None, "0.0001452")):
            self.answer = 200, reply("claude-opus-5-6", inference_geo=geo)
            with self.subTest(geo):
                self.assertEqual(self.call(self.adapter("claude-opus-5-6")).cost, Decimal(cost))

    def test_a_long_prompt_is_charged_at_the_higher_prices(self):
        for tokens, cost in ((100_000, "0.0100025"), (100_001, "0.0500130")):
            self.answer = 200, reply("claude-haiku-5-5", input_tokens=tokens,
                                     inference_geo="global")
            with self.subTest(tokens):
                self.assertEqual(self.adapter("claude-haiku-5-5").send(HELLO).cost, Decimal(cost))

    def test_cache_writes_and_reads_have_their_own_prices(self):
        usage = {"input_tokens": 1000, "output_tokens": 0, "cache_read_input_tokens": 10_000,
                 "cache_creation_input_tokens": 3000, "inference_geo": "global",
                 "cache_creation": {"ephemeral_5m_input_tokens": 2000,
                                    "ephemeral_1h_input_tokens": 1000}}
        # Input counts as 1000 + 1.25 * 2000 + 2 * 1000 = 5500 tokens, and then the reads.
        for model, geo, cost in (("claude-haiku-4-5", "global", "0.0065"),
                                 ("claude-opus-5-6", "global", "0.024"),
                                 ("claude-opus-5-6", "us", "0.0264"),
                                 ("claude-fable-5-1", "global", "0.0575"),
                                 ("claude-fable-5", "global", "0.065")):
            self.answer = 200, reply(model, **{**usage, "inference_geo": geo})
            with self.subTest(model, geo=geo):
                self.assertEqual(self.adapter(model).send(HELLO).cost, Decimal(cost))

    def test_cached_input_counts_towards_a_long_prompt(self):
        for read, cost in ((99_000, "0.00109"), (99_001, "0.00545005")):
            self.answer = 200, reply("claude-haiku-5-5", input_tokens=1000, output_tokens=0,
                                     cache_read_input_tokens=read, inference_geo="global")
            with self.subTest(read):
                self.assertEqual(self.adapter("claude-haiku-5-5").send(HELLO).cost, Decimal(cost))

    def test_cache_writes_of_unknown_lifetime_are_left_unsettled(self):
        for written in (None, {}, {"ephemeral_5m_input_tokens": 9},
                        {"ephemeral_5m_input_tokens": "10"}):
            self.answer = 200, reply(cache_creation_input_tokens=10, cache_creation=written)
            with self.subTest(written), self.assertRaises(Unsettled) as caught:
                self.call(self.adapter())
            self.assertIsInstance(caught.exception.__cause__, ApiError)

    def test_an_alias_may_be_answered_by_its_dated_model(self):
        self.answer = 200, reply("claude-haiku-4-5-20251001")
        self.call(self.adapter())

    def test_a_charge_that_was_not_asked_for_is_left_unsettled(self):
        for change in ({"server_tool_use": {"web_search_requests": 1}}, {"speed": "fast"},
                       {"service_tier": "priority"}, {"model": "claude-opus-5-6"},
                       {"input_tokens": None}, {"output_tokens": -1}):
            self.answer = 200, reply(**change)
            with self.subTest(change), self.assertRaises(Unsettled) as caught:
                self.call(self.adapter())
            self.assertIsInstance(caught.exception.__cause__, ApiError)

    def test_an_input_larger_than_its_bound_is_reported(self):
        self.answer = 200, reply(input_tokens=6000)
        with self.assertRaises(BoundExceeded):
            self.call(self.adapter())
        self.assertEqual(self.ledger.unsettled(), [])

    def test_other_errors_are_sent_once_and_left_unsettled(self):
        for status in (307, 400, 401, 429, 500, 529):
            self.received.clear()
            self.answer = status, error("some_error", f"no {KEY}")
            with self.subTest(status), self.assertRaises(Unsettled) as caught:
                self.call(self.adapter())
            self.assertEqual(len(self.received), 1)
            self.assertIn(f"HTTP {status}: some_error: no [API key] (req_1)",
                          str(caught.exception))

    def test_an_answer_that_makes_no_sense_is_left_unsettled(self):
        for answer in (b"", b"<html>", {}, None):
            self.received.clear()
            self.answer = answer if answer is None else (200, answer)
            with self.subTest(answer), self.assertRaises(Unsettled):
                self.call(self.adapter())
            self.assertEqual(len(self.received), 1)

    def test_a_timeout_is_left_unsettled(self):
        with socket.create_server(("127.0.0.1", 0)) as silent:
            url = f"http://127.0.0.1:{silent.getsockname()[1]}"
            with self.assertRaises(Unsettled) as caught:
                self.call(self.adapter(base_url=url, timeout=0.1))
        self.assertIsInstance(caught.exception.__cause__, TimeoutError)

    def test_a_request_that_never_reached_the_api_is_free(self):
        self.answer = 413, error("request_too_large", "too large")
        with self.assertRaises(CallFailed):
            self.call(self.adapter())
        with socket.create_server(("127.0.0.1", 0)) as closed:
            url = f"http://127.0.0.1:{closed.getsockname()[1]}"
        with self.assertRaises(CallFailed) as caught:
            self.call(self.adapter(base_url=url))
        self.assertEqual(caught.exception.cost, 0)
        self.assertEqual(self.ledger.unsettled(), [])


class ThinkingTest(ServerTest):
    """Thinking sent back is bounded by what the reply it came from was billed."""

    def replied(self, adapter, *blocks, output_tokens=1000):
        """Have the adapter return these blocks, and return them as an assistant message."""
        answer = reply(output_tokens=output_tokens)
        answer["content"] = list(blocks)
        self.answer = 200, answer
        return {"role": "assistant", "content": adapter.send(HELLO).output["content"]}

    def tokens(self, adapter, *messages):
        """The input tokens in a bound, over those of the same request without its thinking."""
        def bound(messages):
            request = {**HELLO, "messages": [*HELLO["messages"], *messages]}
            return adapter.bound({**request, "cache_control": {"type": "ephemeral"}})
        bare = [{**message, "content": [{"type": "text"} if "text" not in block else block
                                        for block in message["content"]]} for message in messages]
        return (bound(messages) - bound(bare)) * 10**6 / Decimal("1.25")

    def thinking(self, signature, text=""):
        return {"type": "thinking", "thinking": text, "signature": signature}

    def test_a_reply_counts_once_however_many_blocks_and_bytes_it_has(self):
        adapter = self.adapter()
        message = self.replied(adapter, self.thinking("a" * 9000, "summary"), self.thinking("b"),
                               {"type": "redacted_thinking", "data": "c" * 9000})
        extra = self.tokens(adapter, message)
        self.assertGreaterEqual(extra, 1000)
        self.assertLess(extra, 1050)  # what is left of the blocks' JSON

    def test_replies_and_repeated_blocks_add_up(self):
        adapter = self.adapter()
        first = self.replied(adapter, self.thinking("a"), self.thinking("b"))
        second = self.replied(adapter, self.thinking("c"), output_tokens=5000)
        self.assertGreaterEqual(self.tokens(adapter, first, second), 6000)
        self.assertGreaterEqual(self.tokens(adapter, first, first, second), 7000)

    def test_the_same_block_in_two_replies_counts_as_the_longer(self):
        for lengths in ((1000, 5000), (5000, 1000)):
            adapter = self.adapter()
            for length in lengths:
                message = self.replied(adapter, self.thinking("a"), output_tokens=length)
            with self.subTest(lengths):
                self.assertGreaterEqual(self.tokens(adapter, message), 5000)

    def test_thinking_that_cannot_be_traced_is_bounded_by_the_context_window(self):
        adapter = self.adapter()
        known = self.replied(adapter, self.thinking("a"), self.thinking("", "unsigned"))
        block = known["content"][0]
        for name, sender, blocks in (
                ("another adapter", self.adapter(), [block]),
                ("changed", adapter, [{**block, "thinking": "more"}]),
                ("one unknown", adapter, [block, self.thinking("z")]),
                ("unsigned", adapter, [known["content"][1]])):
            request = {**HELLO, "messages": [*HELLO["messages"],
                                             {"role": "assistant", "content": blocks}]}
            with self.subTest(name):
                self.assertEqual(sender.bound(request), Decimal("0.2505"))

    def test_a_tool_loop_fits_a_small_cap(self):
        model, thought, turns = "claude-opus-5-6", 2000, 6
        cached = 0

        def answer(body):
            # Bill what the API would: the full thinking, which the request shows only encrypted.
            nonlocal cached
            turn = sum(message["role"] == "assistant" for message in body["messages"])
            shown = json.dumps(body["messages"], default=str)
            signatures = sum(len(block["signature"]) for message in body["messages"]
                             if isinstance(message["content"], list)
                             for block in message["content"] if block["type"] == "thinking")
            prompt = 1000 + (len(shown) - signatures) // 4 + thought * turn
            read, cached = cached, prompt
            message = reply(model, input_tokens=0, output_tokens=thought + 200,
                            cache_read_input_tokens=read, cache_creation_input_tokens=prompt - read,
                            cache_creation={"ephemeral_5m_input_tokens": prompt - read,
                                            "ephemeral_1h_input_tokens": 0},
                            output_tokens_details={"thinking_tokens": thought})
            message["content"] = [
                self.thinking(f"{turn}" * thought * 5),
                {"type": "tool_use", "id": f"toolu_{turn}", "name": "read", "input": {"n": turn},
                 "caller": {"type": "direct"}}]
            message["stop_reason"] = "tool_use"
            return 200, message

        def backend(attempt):
            return Backend(self.adapter(model), ledger, repo="o/r", task="wq-1", attempt=attempt,
                           base="abc", daily_cap=100, task_cap="0.75")

        self.answer = answer
        ledger = Ledger(self.state / "ledger.sqlite3")
        worker = backend("at-1")
        request = {"max_tokens": 4000, "cache_control": {"type": "ephemeral"},
                   "tools": [{"name": "read", "input_schema": {"type": "object"}}],
                   "messages": [{"role": "user", "content": "Read them all."}]}
        spent = 0
        for turn in range(turns):
            bound = worker.adapter.bound(request)
            done = worker.call(request)
            spent += done.cost
            # The bound would have held if the cache had expired and all of it was written again.
            prompt = done.usage["cache_read_input_tokens"] + done.usage[
                "cache_creation_input_tokens"]
            self.assertGreaterEqual(bound, (prompt * 5 + 4000 * 20) * Decimal("1.1") / 10**6)
            request["messages"] += [
                {"role": "assistant", "content": done.output["content"]},
                {"role": "user", "content": [{"type": "tool_result", "content": "line\n" * 100,
                                              "tool_use_id": f"toolu_{turn}"}]}]
        self.assertEqual(len(self.received), turns)
        self.assertEqual(ledger.unsettled(), [])
        self.assertLess(spent, Decimal("0.75"))
        # The same history costs a whole context window to an adapter that did not see it.
        with self.assertRaises(OverCap):
            backend("at-2").call(request)
        self.assertEqual(len(self.received), turns)


class KeyTest(unittest.TestCase):
    def test_a_malformed_key_is_refused_without_repeating_it(self):
        for key in (None, "", "sk-ant-secret\n", "sk ant secret"):
            with self.subTest(key), self.assertRaises(ValueError) as caught:
                AnthropicAdapter("claude-haiku-4-5", key, PRICES)
            self.assertNotIn("secret", str(caught.exception))

    def test_the_key_is_not_sent_in_the_clear(self):
        with self.assertRaises(ValueError):
            AnthropicAdapter("claude-haiku-4-5", KEY, PRICES, base_url="http://example.com")


class CheckBackendTest(ServerTest):
    def setUp(self):
        super().setUp()
        self.world = PriceWorld(self, self.state)

    def run_command(self, *args, key=KEY):
        out, err = io.StringIO(), io.StringIO()
        env = {"XDG_STATE_HOME": str(self.state), "ANTHROPIC_API_KEY": key}
        with (mock.patch.dict(os.environ, env), mock.patch.object(anthropic, "BASE_URL", self.url),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            status = cli.main(["check-backend", *args])
        for text in (out.getvalue(), err.getvalue()):
            self.assertNotIn(KEY, text)
        for path in self.state.rglob("*"):
            if path.is_file():
                self.assertNotIn(KEY.encode(), path.read_bytes())
        return status, out.getvalue(), err.getvalue()

    def check(self, model="claude-haiku-4-5", daily="1", task="1", **kwargs):
        return self.run_command("--model", model, "--daily-usd", daily, "--per-task-usd", task,
                                **kwargs)

    def test_it_prints_the_bound_usage_and_cost(self):
        status, out, _ = self.check()
        self.assertEqual(status, 0)
        self.assertRegex(out, r"bound:  \$0\.005\d+\n")
        self.assertIn("'output_tokens': 5", out)
        self.assertIn("cost:   $0.000033\n", out)
        self.assertEqual(len(self.received), 1)
        self.assertEqual(Ledger(self.state / "workq" / "ledger.sqlite3").unsettled(), [])

    def test_nothing_is_sent_without_a_key_a_price_or_room_under_the_caps(self):
        for kwargs in ({"key": ""}, {"key": "not\na key"}, {"model": "claude-opus-9"},
                       {"daily": "0.001"}, {"task": "0.001"}, {"daily": "lots"}):
            with self.subTest(kwargs):
                status, _, err = self.check(**kwargs)
                self.assertEqual(status, 1)
                self.assertIn("workq check-backend: ", err)
        self.assertEqual(self.received, [])

    def test_expired_prices_are_refreshed_before_the_call(self):
        self.world.today += timedelta(days=30)
        status, out, _ = self.check()
        self.assertEqual((status, self.world.fetched, len(self.received)), (0, 1, 1))
        self.assertIn("no changes", out)

    def test_nothing_is_sent_when_expired_prices_cannot_be_refreshed(self):
        self.world.today += timedelta(days=30)
        self.world.page = OSError("no network")
        status, _, err = self.check()
        self.assertEqual((status, self.received), (1, []))
        for text in ("nothing was sent", "no network", "workq prices refresh",
                     "workq prices extend"):
            self.assertIn(text, err)

    def test_the_model_and_caps_have_no_defaults(self):
        given = ["--model", "claude-haiku-4-5", "--daily-usd", "1", "--per-task-usd", "1"]
        for index in (0, 2, 4):
            with self.subTest(given[index]), self.assertRaises(SystemExit):
                self.run_command(*given[:index], *given[index + 2:])
        self.assertEqual(self.received, [])

    def test_earlier_checks_count_towards_the_task_cap(self):
        self.answer = 500, error("api_error", f"broken {KEY}")
        status, _, err = self.check(task="0.008")
        self.assertEqual(status, 1)
        self.assertIn("might have been billed", err)
        self.assertIn("nothing was sent", self.check(task="0.008")[2])
        self.assertEqual(len(self.received), 1)

    def test_a_cost_above_the_bound_is_shown_and_fails(self):
        self.answer = 200, reply(input_tokens=50_000)
        status, out, err = self.check()
        self.assertEqual(status, 1)
        self.assertIn("cost:   $0.050025\n", out)
        self.assertIn("more than its bound", err)


if __name__ == "__main__":
    unittest.main()
