import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from unittest import mock

from workq.backend import (Backend, BoundExceeded, CallFailed, CannotBound, FakeAdapter, Reply,
                           Unsettled)
from workq.ledger import Ledger, LedgerError, OverCap

ROOT = Path(__file__).resolve().parent.parent

# Makes a $1 call in a process of its own, which dies after sending and before any reply.
SEND_AND_DIE = """
import os, sys
from workq.backend import Backend, FakeAdapter
from workq.ledger import Ledger
Backend(FakeAdapter(1, lambda request: os._exit(7)), Ledger(sys.argv[1]), repo="o/r", task="wq-1",
        attempt="at-1", base="abc", daily_cap=100, task_cap=100).call("hello")
"""


class BackendTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "ledger.sqlite3"
        self.ledger = Ledger(self.path)

    def call(self, adapter, request="hello", *, task="wq-1", attempt="at-1", daily_cap=100,
             task_cap=100):
        return Backend(adapter, self.ledger, repo="o/r", task=task, attempt=attempt, base="abc",
                       daily_cap=daily_cap, task_cap=task_cap).call(request)

    def costs(self):
        """The cost of every call in the ledger, None while its reservation is open."""
        self.ledger.unsettled()  # create the file
        with closing(sqlite3.connect(self.path)) as db:
            return [None if micros is None else Decimal(micros) / 10**6 for (micros,) in
                    db.execute("SELECT cost_micros FROM reservations ORDER BY id")]

    def assert_declined(self, error, bound, **kwargs):
        """The request is refused with `error`, is not sent, and leaves nothing in the ledger."""
        before = self.costs()
        adapter = FakeAdapter(bound)
        with self.assertRaises(error) as caught:
            self.call(adapter, **kwargs)
        self.assertEqual(adapter.sent, [])
        self.assertEqual(self.costs(), before)
        return caught.exception

    def assert_unsettled(self, outcome):
        """The call was sent once and its reservation of $1 is still open."""
        adapter = FakeAdapter(1, outcome)
        with self.assertRaises(Unsettled) as caught:
            self.call(adapter)
        self.assertEqual(adapter.sent, ["hello"])
        self.assertEqual(self.ledger.unsettled()[-1], caught.exception.reservation)
        self.assertEqual(caught.exception.reservation.bound, 1)
        return caught.exception


class CallTest(BackendTest):
    def test_the_bound_is_reserved_before_sending_and_settled_afterwards(self):
        while_sending = []

        def send(request):
            while_sending.extend(self.ledger.unsettled())
            return Reply("hi", {"output_tokens": 7}, "0.40")

        adapter = FakeAdapter(3, send, provider="p", model="m")
        self.assertEqual(self.call(adapter), Reply("hi", {"output_tokens": 7}, "0.40"))
        self.assertEqual(adapter.sent, ["hello"])
        (reservation,) = while_sending
        self.assertEqual((reservation.repo, reservation.task, reservation.attempt,
                          reservation.base, reservation.provider, reservation.model,
                          reservation.bound), ("o/r", "wq-1", "at-1", "abc", "p", "m", 3))
        self.assertEqual(self.ledger.unsettled(), [])
        self.assertEqual(self.costs(), [Decimal("0.40")])

    def test_providers_with_different_requests_and_usage_share_a_ledger(self):
        cases = (
            ("anthropic", {"messages": [], "max_tokens": 9}, "0.02",
             {"input_tokens": 3, "cache_read_input_tokens": 2, "output_tokens": 1}),
            ("openai", {"input": "hello", "max_output_tokens": 9}, "0.03",
             {"input_tokens": 3, "output_tokens_details": {"reasoning_tokens": 1}}),
            ("local", "hello", 0, None),
        )
        for provider, request, cost, usage in cases:
            adapter = FakeAdapter(cost, Reply("hi", usage, cost), provider=provider, model="m")
            self.call(adapter, request)
            self.assertEqual(adapter.sent, [request])
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT provider, usage FROM reservations ORDER BY id").fetchall()
        self.assertEqual([(provider, usage and json.loads(usage)) for provider, usage in rows],
                         [(provider, usage) for provider, _, _, usage in cases])

    def test_a_free_model_can_be_called_when_the_caps_are_zero(self):
        self.call(FakeAdapter(0, Reply("hi", None, 0)), daily_cap=0, task_cap=0)
        self.assertEqual(self.costs(), [0])


class DeclineTest(BackendTest):
    def test_a_request_that_cannot_be_bounded_is_not_sent(self):
        self.assert_declined(CannotBound, CannotBound("no output limit"))

    def test_a_bound_that_is_not_an_amount_is_not_sent(self):
        for bound, error in ((None, TypeError), (0.5, TypeError), ("Infinity", ValueError)):
            with self.subTest(bound):
                self.assert_declined(error, bound)

    def test_a_request_that_would_pass_a_cap_is_not_sent(self):
        self.call(FakeAdapter(2, Reply("hi", None, 2)))
        self.assertEqual(self.assert_declined(OverCap, 2, task_cap=3).cap, "task")
        self.assertEqual(self.assert_declined(OverCap, 2, task="wq-2", daily_cap=3).cap, "daily")

    def test_nothing_is_sent_when_the_ledger_cannot_be_used(self):
        self.path.write_text("not a database, but long enough" * 99)
        adapter = FakeAdapter()
        with self.assertRaises(LedgerError):
            self.call(adapter)
        self.assertEqual(adapter.sent, [])


class FailureTest(BackendTest):
    def test_a_failure_with_a_known_cost_is_settled(self):
        for cost in (0, Decimal("0.25")):
            failure = CallFailed("refused", cost=cost, usage={"output_tokens": 0})
            with self.subTest(cost), self.assertRaises(CallFailed) as caught:
                self.call(FakeAdapter(1, failure))
            self.assertIs(caught.exception, failure)
        self.assertEqual(self.costs(), [0, Decimal("0.25")])

    def test_an_unknown_outcome_leaves_the_reservation_open(self):
        error = self.assert_unsettled(TimeoutError("no answer"))
        self.assertIsInstance(error.__cause__, TimeoutError)
        self.assertIsNone(error.reply)
        self.assert_declined(OverCap, 1, task_cap="1.99")

    def test_an_interrupted_call_leaves_the_reservation_open(self):
        with self.assertRaises(KeyboardInterrupt):
            self.call(FakeAdapter(1, KeyboardInterrupt()))
        self.assertEqual(self.costs(), [None])

    def test_a_cost_that_is_not_an_amount_leaves_the_reservation_open(self):
        for cost in (None, 0.5, "-1"):
            with self.subTest(cost):
                reply = Reply("hi", None, cost)
                self.assertIs(self.assert_unsettled(reply).reply, reply)
                self.assert_unsettled(CallFailed("refused", cost=cost))

    def test_a_reply_is_kept_when_its_cost_cannot_be_recorded(self):
        reply = Reply("hi", None, 1)
        with mock.patch.object(self.ledger, "settle", side_effect=LedgerError("disk full")):
            self.assertIs(self.assert_unsettled(reply).reply, reply)


class BoundExceededTest(BackendTest):
    def test_a_cost_above_the_bound_is_recorded_and_raised(self):
        reply = Reply("hi", {"output_tokens": 9}, "1.000001")
        with self.assertRaises(BoundExceeded) as caught:
            self.call(FakeAdapter(1, reply))
        self.assertIs(caught.exception.reply, reply)
        self.assertEqual((caught.exception.cost, caught.exception.usage),
                         ("1.000001", {"output_tokens": 9}))
        self.assertEqual(self.costs(), [Decimal("1.000001")])
        self.assert_declined(OverCap, 1, task_cap=2)

    def test_a_failure_above_the_bound_is_recorded_and_raised(self):
        failure = CallFailed("cut off", cost=2)
        with self.assertRaises(BoundExceeded) as caught:
            self.call(FakeAdapter(1, failure))
        self.assertIs(caught.exception.__cause__, failure)
        self.assertIsNone(caught.exception.reply)
        self.assertEqual(self.costs(), [2])

    def test_a_cost_equal_to_the_bound_is_fine(self):
        self.call(FakeAdapter("0.0000001", Reply("hi", None, "0.0000001")))
        self.call(FakeAdapter(1, Reply("hi", None, "1.00")))


class CapTest(BackendTest):
    def test_caps_hold_after_a_restart_in_the_middle_of_a_call(self):
        process = subprocess.run([sys.executable, "-c", SEND_AND_DIE, str(self.path)], cwd=ROOT,
                                 timeout=60)
        self.assertEqual(process.returncode, 7)
        self.assertEqual(self.costs(), [None])
        self.assert_declined(OverCap, 1, task_cap="1.99")
        self.assert_declined(OverCap, 1, task="wq-2", daily_cap="1.99")
        self.call(FakeAdapter(1), task_cap=2, daily_cap=2)

    def test_a_second_attempt_shares_its_tasks_cap(self):
        self.call(FakeAdapter(2, Reply("hi", None, "1.50")), attempt="at-1", task_cap=3)
        self.ledger.end_attempt("o/r", "wq-1", "at-1", "tests failed")
        self.ledger = Ledger(self.path)
        self.assert_declined(OverCap, 2, attempt="at-2", task_cap=3)
        self.call(FakeAdapter("1.50"), attempt="at-2", task_cap=3)


if __name__ == "__main__":
    unittest.main()
