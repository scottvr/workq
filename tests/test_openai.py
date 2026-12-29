import contextlib
import io
import json
import os
import socket
import tempfile
import threading
import unittest
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tests.pricing import PriceWorld
from workq import cli, openai, prices
from workq.backend import Backend, BoundExceeded, CallFailed, CannotBound, Unsettled
from workq.ledger import Ledger, OverCap
from workq.openai import ADDED_TOKENS, OpenAIAdapter
from workq.price_sources import Price

KEY = "sk-not-a-real-key"
LUNA = "openai/gpt-6-luna"
HELLO = {"max_completion_tokens": 100, "messages": [{"role": "user", "content": "Hi"}]}


def price(input, output, cached=None, write=None, long=None, regional=None):
    rates = {"input": input, "output": output, "cached_input": cached, "cache_write": write}
    rates = {name: Decimal(rate) for name, rate in rates.items() if rate is not None}
    tiers = {0: rates}
    if long is not None:
        tiers[long] = {name: rate * 2 for name, rate in rates.items()}
    return Price(tiers, {} if regional is None else {"regional": Decimal(regional)})


# Round numbers, not the real prices.
PRICES = {
    LUNA: price(1, 5, "0.1", "1.25", long=20_000),
    "openai/gpt-4o-mini": price(2, 10, "0.2"),
    "anthropic/claude-haiku-4-5": price(3, 15, "0.3", "3.75"),
    "openrouter/openai/gpt-6-luna": price(4, 20),
}


def completion(model="gpt-6-luna", prompt=1000, output=100, cached=0, written=0, message=None,
               **fields):
    """A reply with OpenAI's names. `fields` replace or add to its own."""
    return {"id": "chatcmpl-1", "object": "chat.completion", "model": model,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": message or {"role": "assistant", "content": "ok",
                                                "refusal": None, "annotations": []}}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": output,
                      "total_tokens": prompt + output,
                      "prompt_tokens_details": {"cached_tokens": cached,
                                                "cache_write_tokens": written, "audio_tokens": 0},
                      "completion_tokens_details": {"reasoning_tokens": 0}},
            "service_tier": "default", **fields}


def usage(**fields):
    return {**completion()["usage"], **fields}


def routed(provider, model, **fields):
    return {"routing_info": {"provider": provider, "model": model, **fields}}


class EndpointTest(unittest.TestCase):
    """A stand-in for an endpoint. It lists requests in `received`, and gives `answer`.

    `answer` is a body, a status and a body, or None to hang up without a reply. `headers` go with
    every reply.
    """

    def setUp(self):
        self.received = received = []
        self.answer, self.headers = completion(), {}
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["content-length"]))
                received.append((self.path, dict(self.headers), json.loads(body)))
                if test.answer is None:
                    return
                answer = test.answer
                status, answer = answer if isinstance(answer, tuple) else (200, answer)
                self.send_response(status)
                for name, value in test.headers.items():
                    self.send_header(name, value)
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
        self.url = f"http://127.0.0.1:{server.server_port}/v1"
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        self.ledger = Ledger(self.state / "ledger.sqlite3")

    def adapter(self, model=LUNA, key=KEY, prices=PRICES, **kwargs):
        return OpenAIAdapter(model, key, prices, **{"provider": "bifrost", "base_url": self.url,
                                                    "timeout": 10, **kwargs})

    def call(self, adapter=None, request=HELLO, cap=100):
        return Backend(adapter or self.adapter(), self.ledger, repo="o/r", task="wq-1",
                       attempt="at-1", base="abc", daily_cap=cap, task_cap=cap).call(request)

    # These two skip the ledger, which waits for the disk. `Backend` settles what `send` returns
    # and leaves the reservation open for any exception but CallFailed.

    def cost(self, answer, **kwargs):
        self.answer = answer
        return self.adapter(**kwargs).send(HELLO).cost

    def assert_no_cost(self, answer, message, **kwargs):
        self.answer = answer
        with self.assertRaisesRegex(Exception, message) as caught:
            self.adapter(**kwargs).send(HELLO)
        self.assertNotIsInstance(caught.exception, CallFailed)
        self.assertNotIn(KEY, repr(caught.exception))


class BoundTest(unittest.TestCase):
    def bound(self, request, model=LUNA, prices=PRICES, **kwargs):
        return OpenAIAdapter(model, KEY, prices, **kwargs).bound(request)

    def with_content(self, content):
        return {**HELLO, "messages": [{"role": "user", "content": content}]}

    def test_a_short_request_is_priced_as_a_cache_write(self):
        body = json.dumps({**HELLO, "model": LUNA, "service_tier": "default"})
        self.assertEqual(self.bound(HELLO), ((len(body) + ADDED_TOKENS) * Decimal("1.25")
                                             + 100 * 5) / 10**6)

    def test_every_byte_of_text_counts(self):
        for text, tokens in (("x", 1), ("é", 6), ("\ufdfa", 33)):
            with self.subTest(text):
                more = (self.bound(self.with_content(text * 1100), "openai/gpt-4o-mini")
                        - self.bound(self.with_content(text * 100), "openai/gpt-4o-mini"))
                self.assertGreaterEqual(more, Decimal(1000 * tokens * 2) / 10**6 * Decimal("0.9"))

    def test_there_is_no_upper_limit_on_input(self):
        # A context window would be one, but a gateway can use a model with a larger one.
        self.assertGreater(self.bound(self.with_content("x" * 10**7)), 25)

    def test_a_long_prompt_has_the_rates_for_long_prompts(self):
        self.assertGreater(self.bound(self.with_content("x" * 20_000)),
                           Decimal(20_000 * 2 * Decimal("1.25") + 100 * 10) / 10**6)

    def test_cached_input_that_costs_more_than_other_input_sets_the_bound(self):
        dear = {LUNA: price(1, 5, 7)}
        self.assertGreater(self.bound(HELLO, prices=dear), Decimal(ADDED_TOKENS * 7) / 10**6)

    def test_regional_processing_is_included_unless_the_host_rules_it_out(self):
        prices = {LUNA: price(1, 5, regional="1.2")}
        plain = self.bound(HELLO, prices=prices)
        self.assertEqual(plain, self.bound(HELLO, prices={LUNA: price(1, 5)}))
        for url in ("https://eu.api.openai.com/v1", "http://localhost:8080/v1"):
            with self.subTest(url):
                self.assertEqual(self.bound(HELLO, prices=prices, base_url=url),
                                 plain * Decimal("1.2"))

    def test_a_free_model_is_bounded_at_nothing(self):
        self.assertEqual(self.bound(HELLO, prices={LUNA: price(0, 0)}), 0)

    def test_a_tool_loop_can_be_sent_back(self):
        call = {"index": 0, "id": "call_1", "type": "function",
                "function": {"name": "run", "arguments": "{}"}}
        tool = {"type": "function", "function": {"name": "run", "description": "Run it.",
                                                 "parameters": {"type": "object"}, "strict": True}}
        breakpoint = {"mode": "explicit", "ttl": "30m"}
        part = {"type": "text", "text": "Hi", "prompt_cache_breakpoint": breakpoint}
        self.assertGreater(self.bound({
            **HELLO, "tools": [tool], "tool_choice": "auto", "reasoning_effort": "low",
            "service_tier": "default", "prompt_cache_options": {"mode": "explicit"},
            "messages": [{"role": "developer", "content": "Be brief."},
                         {"role": "user", "content": [part]},
                         {"role": "assistant", "content": None, "tool_calls": [call],
                          "refusal": None, "annotations": [], "reasoning": None},
                         {"role": "tool", "tool_call_id": "call_1", "content": "done"}]}), 0)

    def test_anything_without_a_known_cost_is_declined(self):
        user = HELLO["messages"][0]
        for name, change in {
            "no output limit": {"max_completion_tokens": None},
            "an output limit that a gateway raises": {"max_completion_tokens": 15},
            "a limit that is not a number": {"max_completion_tokens": True},
            "the old output limit": {"max_tokens": 100},
            "two choices": {"n": 2},
            "a stream": {"stream": True},
            "predicted output": {"prediction": {"type": "content", "content": "x"}},
            "web search": {"web_search_options": {}},
            "other models": {"fallbacks": ["openai/gpt-6-astra"]},
            "Bifrost's reasoning options": {"reasoning": {"mode": "pro"}},
            "a tier": {"service_tier": "fast"},
            "the project's tier": {"service_tier": "auto"},
            "another model": {"model": "openai/gpt-4o-mini"},
            "a lasting cache": {"prompt_cache_options": {"ttl": "12h"}},
            "a hosted tool": {"tools": [{"type": "web_search"}]},
            "a tool with a cache marker": {"tools": [{"type": "function", "function": {},
                                                      "cache_control": {}}]},
            "no messages": {"messages": None},
            "a message that is not one": {"messages": ["Hi"]},
            "an image": {"messages": [{**user, "content": [{"type": "image_url"}]}]},
            "a part that is not one": {"messages": [{**user, "content": ["Hi"]}]},
            "a part that lasts": {"messages": [{**user, "content": [
                {"type": "text", "text": "", "prompt_cache_breakpoint": {"ttl": "12h"}}]}]},
            "a cache marker": {"messages": [{**user, "content": [
                {"type": "text", "text": "", "cache_control": {"type": "ephemeral"}}]}]},
            "reasoning": {"messages": [user, {"role": "assistant", "content": "",
                                              "reasoning": "x"}]},
            "encrypted reasoning": {"messages": [user, {
                "role": "assistant", "content": "",
                "reasoning_details": [{"type": "reasoning.encrypted", "data": "x"}]}]},
        }.items():
            with self.subTest(name), self.assertRaises(CannotBound):
                self.bound({**HELLO, **change})

    def test_a_model_without_a_usable_price_is_declined(self):
        for prices in ({}, {LUNA: Price({0: {"input": Decimal(1)}}, {})},
                       {LUNA: Price({0: {**PRICES[LUNA].rates(0), "audio": Decimal(1)}}, {})},
                       {LUNA: Price(PRICES[LUNA].tiers, {"us_only": Decimal(2)})}):
            with self.subTest(prices), self.assertRaises(CannotBound):
                self.bound(HELLO, prices=prices)


class SendTest(EndpointTest):
    def test_a_normal_reply(self):
        reply = self.call()
        self.assertEqual(reply.output["choices"][0]["message"]["content"], "ok")
        self.assertEqual(reply.usage, self.answer["usage"])
        self.assertEqual(reply.cost, Decimal("0.0015"))
        (path, headers, body), = self.received
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(body, {**HELLO, "model": LUNA, "service_tier": "default"})
        self.assertEqual(self.ledger.unsettled(), [])

    def test_bifrost_is_told_to_add_nothing(self):
        self.call()
        self.call(self.adapter(provider="other"))
        sent, other = (received[1] for received in self.received)
        self.assertEqual(sent["x-bf-mcp-include-clients"], "workq-none")
        self.assertEqual(sent["x-bf-mcp-include-tools"], "workq-none")
        self.assertEqual(sent["x-bf-prompt-cache-auto-inject"], "false")
        self.assertFalse([name for name in other if name.startswith("x-bf-")])

    def test_an_endpoint_that_needs_no_key_gets_none(self):
        self.call(self.adapter(key=None))
        self.assertNotIn("Authorization", self.received[0][1])

    def test_a_tool_loop(self):
        asked = {"role": "assistant", "content": None, "refusal": None, "annotations": [],
                 "tool_calls": [{"id": "call_1", "type": "function",
                                 "function": {"name": "run", "arguments": "{}"}}]}
        self.answer = completion(message=asked)
        request = {**HELLO, "tools": [{"type": "function", "function": {"name": "run"}}]}
        message = self.call(request=request).output["choices"][0]["message"]
        self.assertEqual(message, asked)
        self.call(request={**request, "messages": [
            *HELLO["messages"], message,
            {"role": "tool", "tool_call_id": "call_1", "content": "done"}]})
        self.assertEqual(self.received[1][2]["messages"][1], asked)

    # What the tokens cost

    def test_cached_input_and_cache_writes_have_their_own_rates(self):
        self.assertEqual(self.cost(completion(cached=600, written=300)),
                         (100 + 600 * Decimal("0.1") + 300 * Decimal("1.25") + 500) / 10**6)

    def test_bifrost_has_other_names_for_the_same_counts(self):
        details = {"cached_read_tokens": 600, "cached_write_tokens": 300}
        self.assertEqual(self.cost(completion(usage=usage(prompt_tokens_details=details))),
                         self.cost(completion(cached=600, written=300)))

    def test_what_is_not_reported_is_read_as_the_dearest(self):
        written = (1000 * Decimal("1.25") + 500) / 10**6
        for details in (None, {}, {"cached_tokens": 0}):
            with self.subTest(details):
                self.assertEqual(self.cost(completion(usage=usage(prompt_tokens_details=details))),
                                 written)
        # This model has no price for a write, so there is none to assume.
        self.assertEqual(self.cost(completion("gpt-4o-mini", usage=usage(prompt_tokens_details={})),
                                   model="openai/gpt-4o-mini"), Decimal("0.003"))

    def test_bifrost_counts_cache_writes_by_lifetime(self):
        # The form that Bifrost gives them in, with zeros for what it does not know.
        details = {"cached_read_tokens": 0, "cached_write_tokens": 300, "cached_tokens": 0,
                   "cache_write_tokens": 300, "cached_write_token_details": {
                       "cached_write_tokens_5m": 100, "cached_write_tokens_30m": 200,
                       "cached_write_tokens_1h": 0, "cached_write_tokens_12h": 0}}
        self.assertEqual(self.cost(completion(usage=usage(prompt_tokens_details=details))),
                         self.cost(completion(written=300)))
        details["cached_write_token_details"]["cached_write_tokens_1h"] = 1
        self.assert_no_cost(completion(usage=usage(prompt_tokens_details=details)),
                            "cached_write_tokens_1h")

    def test_the_key_is_not_repeated_from_a_reply(self):
        for answer in (completion(service_tier=KEY), completion(KEY),
                       completion(usage=usage(completion_tokens=KEY)),
                       completion(usage=usage(prompt_tokens_details={KEY: 1}))):
            self.assert_no_cost(answer, r"\[API key\]")

    def test_a_long_prompt_costs_more_from_the_first_token(self):
        long = {**HELLO, "messages": [{"role": "user", "content": "x" * 25_000}]}
        for prompt, times in ((20_000, 1), (20_001, 2)):
            self.answer = completion(prompt=prompt)
            with self.subTest(prompt):
                self.assertEqual(self.adapter().send(long).cost,
                                 Decimal((prompt + 500) * times) / 10**6)

    def test_reasoning_is_part_of_the_output(self):
        details = {"reasoning_tokens": 80}
        self.assertEqual(self.cost(completion(usage=usage(completion_tokens_details=details))),
                         Decimal("0.0015"))

    def test_reasoning_that_is_only_in_the_total_counts(self):
        self.assertEqual(self.cost(completion(usage=usage(completion_tokens=20,
                                                          total_tokens=1100))), Decimal("0.0015"))

    def test_counts_without_a_price_leave_the_reservation_open(self):
        for name, answer in {
            "audio in": completion(usage=usage(prompt_tokens_details={"audio_tokens": 1})),
            "a lasting write": completion(usage=usage(prompt_tokens_details={
                "cache_write_tokens": 2, "cache_write_tokens_details": {"ttl_12h_tokens": 2}})),
            "citations": completion(usage=usage(completion_tokens_details={"citation_tokens": 1})),
            "searches": completion(usage=usage(tool_usage={"web_search": {"num_requests": 1}})),
            "calls by the gateway": completion(extra_fields={"routing_metadata": {"calls": [{}]}}),
            "another tier": completion(service_tier="priority"),
            "more cached than sent": completion(cached=900, written=200),
            "more reasoning than output": completion(usage=usage(
                completion_tokens_details={"reasoning_tokens": 101})),
            "a negative count": completion(output=-1),
            "a count that is not a number": completion(usage=usage(prompt_tokens="1000")),
            "no usage": completion(usage=None),
            "no completion": [],
            "no JSON": b"<html>",
        }.items():
            with self.subTest(name):
                self.assert_no_cost(answer, "the reply")
        self.assert_no_cost(completion("gpt-4o-mini", written=1), "cache writes",
                              model="openai/gpt-4o-mini")

    def test_a_reported_cost_is_recorded_and_the_higher_one_settles(self):
        for reported, cost in ((0, "0.0015"), (0.0014, "0.0015"), (0.0016, "0.0016"),
                               ({"total_cost": 0.0016}, "0.0016"), ({}, "0.0015")):
            with self.subTest(reported):
                self.answer = completion(usage=usage(cost=reported))
                reply = self.adapter().send(HELLO)
                self.assertEqual((reply.cost, reply.usage["cost"]), (Decimal(cost), reported))
        for reported in (-1, "much", [], float("nan")):
            with self.subTest(reported):
                self.assert_no_cost(completion(usage=usage(cost=reported)), "not an amount")

    def test_a_cost_above_the_bound_is_recorded_and_raised(self):
        self.answer = completion(usage=usage(cost=3))
        with self.assertRaises(BoundExceeded) as caught:
            self.call()
        self.assertEqual(caught.exception.cost, 3)
        self.assertEqual(self.ledger.unsettled(), [])

    def test_a_regional_surcharge_is_settled_too(self):
        prices = {LUNA: price(1, 5, regional="1.1")}
        self.assertEqual(self.cost(completion(), prices=prices), Decimal("0.00165"))

    # Which model it was

    def test_other_names_for_the_model_that_was_asked_for(self):
        for answer in (completion(LUNA), completion("gpt-6-luna-2026-10-01"),
                       completion("gpt-6-luna-20261001"),
                       completion(extra_fields=routed("openai", "gpt-6-luna")),
                       completion(extra_fields=routed("openai", LUNA))):
            with self.subTest(answer):
                self.assertEqual(self.cost(answer), Decimal("0.0015"))
        self.assertEqual(self.cost(completion(LUNA, extra_fields=routed("openrouter", LUNA)),
                                   model="openrouter/openai/gpt-6-luna"), Decimal("0.006"))

    def test_another_model_with_a_known_price_is_settled_at_that_price(self):
        self.assertEqual(self.cost(completion("gpt-4o-mini")), Decimal("0.003"))
        self.assertEqual(self.cost(completion("claude-haiku-4-5", extra_fields=routed(
            "anthropic", "claude-haiku-4-5", is_fallback=True))), Decimal("0.0045"))

    def test_a_reply_without_a_known_price_keeps_its_reservation(self):
        self.answer = completion("gpt-6-astra")
        with self.assertRaisesRegex(Unsettled, "gpt-6-astra, which has no known price") as caught:
            self.call()
        self.assertEqual([open.id for open in self.ledger.unsettled()],
                         [caught.exception.reservation.id])
        self.assertEqual(caught.exception.reservation.model, LUNA)

    def test_the_dearest_model_that_a_reply_names_applies(self):
        self.assertEqual(self.cost(completion(extra_fields=routed(
            "openai", "gpt-6-luna", server_side_fallback_model="gpt-4o-mini"))), Decimal("0.003"))

    def test_a_model_without_a_known_price_leaves_the_reservation_open(self):
        for answer in (completion("gpt-6-luna-pro"), completion("gpt-4o-mini-2024-07-18"),
                       completion(None), completion(""),
                       completion(extra_fields=routed("azure", "gpt-6-luna")),
                       completion(LUNA, extra_fields=routed("openrouter", LUNA),
                                  usage=usage(cost=0.0001)) | {"model": "x"},
                       completion(extra_fields=routed("openai", "gpt-6-luna", resolved_key_alias={
                           "model_id": "gpt-6-astra"})),
                       completion(extra_fields={"provider": "openai",
                                                "resolved_model_used": "gpt-6-astra"})):
            with self.subTest(answer):
                self.assert_no_cost(answer, "no known price|does not name")

    def test_the_headers_can_name_the_model_too(self):
        self.headers = {"x-bifrost-routing-info-provider": "azure",
                        "x-bifrost-routing-info-model": "gpt-6-luna"}
        self.assert_no_cost(completion(), "gpt-6-luna from azure")

    def test_an_endpoint_whose_models_have_plain_names(self):
        prices = {"llama": price(0, 0), "gpt-6-luna": price(1, 5)}
        self.assertEqual(self.cost(completion("llama"), model="llama", prices=prices), 0)
        self.assertEqual(self.cost(completion(), model="gpt-6-luna", prices=prices),
                         Decimal("0.0015"))
        self.assert_no_cost(completion("llama-2.gguf"), "llama-2.gguf", model="llama",
                              prices=prices)

    # Failures

    def test_an_error_that_may_have_been_billed_leaves_the_reservation_open(self):
        for status in (400, 401, 429, 500, 502):
            with self.subTest(status):
                self.assert_no_cost((status, {"error": {"type": "bad", "code": None,
                                                          "message": f"broken {KEY}"}}),
                                      rf"HTTP {status}: bad: broken \[API key\]")
        self.assert_no_cost((500, KEY.encode()), r"HTTP 500: \[API key\]")
        self.assert_no_cost((302, b""), "HTTP 302")
        count = len(self.received)
        self.assert_no_cost(None, "without response")
        self.assertEqual(len(self.received), count + 1)  # and nothing was sent twice

    def test_a_timeout_leaves_the_reservation_open(self):
        with socket.create_server(("127.0.0.1", 0)) as silent:
            url = f"http://127.0.0.1:{silent.getsockname()[1]}/v1"
            with self.assertRaisesRegex(Unsettled, "timed out|TimeoutError"):
                self.call(self.adapter(base_url=url, timeout=0.05))
        self.assertEqual(len(self.ledger.unsettled()), 1)

    def test_a_failure_to_connect_is_free(self):
        with socket.create_server(("127.0.0.1", 0)) as server:
            port = server.getsockname()[1]
        with self.assertRaises(CallFailed) as caught:
            self.call(self.adapter(base_url=f"http://127.0.0.1:{port}/v1"))
        self.assertEqual((caught.exception.cost, self.ledger.unsettled()), (0, []))

    def test_nothing_is_sent_past_a_cap(self):
        with self.assertRaises(OverCap):
            self.call(cap="0.001")
        self.assertEqual(self.received, [])


class AddressTest(unittest.TestCase):
    def test_a_malformed_key_is_refused_without_repeating_it(self):
        for key in ("", "sk-secret\n", "sk secret"):
            with self.subTest(key), self.assertRaises(ValueError) as caught:
                OpenAIAdapter(LUNA, key, PRICES)
            self.assertNotIn("secret", str(caught.exception))

    def test_only_this_machine_may_be_called_without_https(self):
        for url in ("http://localhost:8080/v1", "http://127.0.0.1/v1", "http://[::1]:1/v1",
                    "https://gateway.example/v1"):
            OpenAIAdapter(LUNA, KEY, PRICES, base_url=url)
        for url in ("http://gateway.example/v1", "http://localhost.example/v1", "localhost:8080",
                    "ftp://localhost/v1", "", "https://me:secret@gateway.example/v1",
                    "https://gateway.example/v1?key=secret"):
            with self.subTest(url), self.assertRaises(ValueError) as caught:
                OpenAIAdapter(LUNA, KEY, PRICES, base_url=url)
            self.assertNotIn("secret", str(caught.exception))


class CheckBackendTest(EndpointTest):
    def setUp(self):
        super().setUp()
        self.world = PriceWorld(self, self.state)

    def check(self, provider, model, *args, **env):
        out, err = io.StringIO(), io.StringIO()
        env = {"OPENAI_API_KEY": "", "ANTHROPIC_API_KEY": "", **env}
        with (mock.patch.dict(os.environ, env), mock.patch.object(openai, "BASE_URL", self.url),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            status = cli.main(["check-backend", "--provider", provider, "--model", model,
                               "--daily-usd", "1", "--per-task-usd", "1", *args])
        for text in (out.getvalue(), err.getvalue()):
            self.assertNotIn(KEY, text)
        for path in self.state.rglob("*"):
            if path.is_file():
                self.assertNotIn(KEY.encode(), path.read_bytes())
        return status, out.getvalue(), err.getvalue()

    def test_openai(self):
        status, out, _ = self.check("openai", "gpt-6-luna", OPENAI_API_KEY=KEY)
        self.assertEqual(status, 0)
        self.assertRegex(out, r"bound:  \$0\.000\d+\n")
        # 1000 at $0.10 and 100 at $0.50, plus 10% because the stand-in is not api.openai.com.
        self.assertIn("cost:   $0.000165", out)
        self.assertEqual(self.received[0][1]["Authorization"], f"Bearer {KEY}")

    def test_a_gateway_gets_a_key_only_if_one_is_named(self):
        prices.add("bifrost", LUNA)
        for args, sent in (((), None), (("--key-env", "GATEWAY_KEY"), f"Bearer {KEY}")):
            with self.subTest(args):
                status, out, _ = self.check("bifrost", LUNA, "--base-url", self.url, *args,
                                            OPENAI_API_KEY="sk-other", GATEWAY_KEY=KEY)
                self.assertEqual(status, 0)
                self.assertEqual(self.received[-1][1].get("Authorization"), sent)

    def test_a_free_local_model(self):
        prices.set_by_hand("local", "llama", {"input": Decimal(0), "output": Decimal(0)})
        self.answer = completion("llama")
        status, out, _ = self.check("local", "llama", "--base-url", self.url)
        self.assertEqual(status, 0)
        self.assertRegex(out, r"cost:   \$0(\.0+)?\n")

    def test_nothing_is_sent_without_what_it_needs(self):
        for provider, model, args, message in (
                ("openai", "gpt-6-luna", (), "OPENAI_API_KEY"),
                ("bifrost", LUNA, (), "--base-url"),
                ("bifrost", LUNA, ("--base-url", self.url), "no known price"),
                ("bifrost", LUNA, ("--base-url", self.url, "--key-env", "NOT_SET"), "NOT_SET"),
                ("bifrost", LUNA, ("--base-url", "http://gateway.example/v1"), "HTTPS"),
                ("anthropic", "claude-haiku-4-5", ("--base-url", self.url), "--provider")):
            with self.subTest(message):
                status, _, err = self.check(provider, model, *args)
                self.assertEqual(status, 1)
                self.assertIn(message, err)
        self.assertEqual(self.received, [])


if __name__ == "__main__":
    unittest.main()
