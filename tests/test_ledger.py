import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

from workq import ledger
from workq.ledger import Ledger, LedgerError, OverCap

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
TOMORROW = NOW + timedelta(days=1)

# Reserves $1 in a process of its own, then dies without settling or cleaning up.
RESERVE_AND_DIE = """
import os, sys
from workq.ledger import Ledger, OverCap
path, task, daily_cap, task_cap = sys.argv[1:]
print("ready", flush=True)
sys.stdin.readline()
try:
    Ledger(path).reserve("o/r", task, "at-1", 1, base="abc", provider="p", model="m",
                         daily_cap=daily_cap, task_cap=task_cap)
    print("reserved", flush=True)
except OverCap as error:
    print(error.cap, flush=True)
os._exit(1)
"""


class LedgerTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state" / "ledger.sqlite3"
        self.ledger = Ledger(self.path)

    def reserve(self, usd, task="wq-1", attempt="at-1", repo="o/r", daily_cap=100, task_cap=100,
                now=NOW):
        return self.ledger.reserve(repo, task, attempt, usd, base="abc", provider="p",
                                   model="m", daily_cap=daily_cap, task_cap=task_cap, now=now)

    def assert_over(self, cap, usd, **kwargs):
        """The reservation is refused because of `cap`, and leaves nothing behind."""
        before = self.ledger.unsettled()
        with self.assertRaises(OverCap) as caught:
            self.reserve(usd, **kwargs)
        self.assertEqual(caught.exception.cap, cap)
        self.assertEqual(self.ledger.unsettled(), before)

    def start(self, task="wq-1", daily_cap=100, task_cap=100):
        """Start a process that will reserve $1 when it is sent a line."""
        process = subprocess.Popen(
            [sys.executable, "-c", RESERVE_AND_DIE, str(self.path), task, str(daily_cap),
             str(task_cap)], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        self.assertEqual(process.stdout.readline(), "ready\n")
        return process


class CapTest(LedgerTest):
    def test_a_cap_can_be_reached_but_not_passed(self):
        self.reserve("0.50", task_cap="0.75")
        self.assert_over("task", "0.250001", task_cap="0.75")
        self.reserve("0.25", task_cap="0.75")
        self.assert_over("task", "0.000001", task_cap="0.75")

    def test_a_retry_shares_its_tasks_cap(self):
        first = self.reserve(2, attempt="at-1", task_cap=3)
        self.assert_over("task", 2, attempt="at-2", task_cap=3)
        self.ledger.settle(first.id, "1.50", now=NOW)
        # Still so on another day, when the daily cap has started afresh.
        self.assert_over("task", 2, attempt="at-2", task_cap=3, now=TOMORROW)
        self.reserve("1.50", attempt="at-2", task_cap=3, now=TOMORROW)

    def test_another_task_or_the_same_id_in_another_repo_has_its_own_task_cap(self):
        self.reserve(3, task_cap=3)
        self.reserve(3, task_cap=3, task="wq-2")
        self.reserve(3, task_cap=3, repo="o/other")
        self.assert_over("task", 3, task_cap=3, repo="O/R")

    def test_the_daily_cap_covers_every_repo_and_task(self):
        self.reserve(2, daily_cap=3)
        self.assert_over("daily", 2, repo="o/other", task="wq-2", daily_cap=3)

    def test_a_settled_cost_stops_counting_the_next_day_but_an_open_reservation_does_not(self):
        settled = self.reserve(2, daily_cap=3)
        self.ledger.settle(settled.id, 2, now=NOW)
        self.assert_over("daily", 2, task="wq-2", daily_cap=3)
        still_open = self.reserve(2, task="wq-2", daily_cap=3, now=TOMORROW)
        self.assert_over("daily", 2, task="wq-3", daily_cap=3, now=TOMORROW + timedelta(days=1))
        # It ran past midnight, so its cost belongs to the later day.
        self.ledger.settle(still_open.id, 2, now=TOMORROW + timedelta(days=1))
        self.assert_over("daily", 2, task="wq-3", daily_cap=3, now=TOMORROW + timedelta(days=1))

    def test_days_are_utc(self):
        late = datetime(2026, 1, 2, 23, 30, tzinfo=timezone(timedelta(hours=-6)))  # 05:30Z, Jan 3
        self.ledger.settle(self.reserve(2, now=late).id, 2, now=late)
        self.assert_over("daily", 2, daily_cap=3, now=TOMORROW)


class SettleTest(LedgerTest):
    def test_settling_replaces_the_bound_with_the_cost_and_keeps_the_usage(self):
        reservation = self.reserve(3, task_cap=3)
        self.ledger.settle(reservation.id, "0.40", usage={"output_tokens": 7}, now=NOW)
        self.assertEqual(self.ledger.unsettled(), [])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT usage FROM reservations").fetchall(),
                             [('{"output_tokens": 7}',)])
        self.assert_over("task", "2.61", task_cap=3)
        self.reserve("2.60", task_cap=3)

    def test_a_cost_above_the_bound_is_recorded_and_counts(self):
        self.ledger.settle(self.reserve(1, task_cap=3).id, 4, now=NOW)
        self.assert_over("task", 0, task_cap=3)

    def test_settling_twice_is_harmless_only_with_the_same_cost(self):
        reservation = self.reserve(3, task_cap=3)
        self.ledger.settle(reservation.id, 1, now=NOW)
        self.ledger.settle(reservation.id, 1, now=TOMORROW)
        with self.assertRaises(LedgerError):
            self.ledger.settle(reservation.id, 0, now=NOW)
        self.assert_over("task", "2.01", task_cap=3)

    def test_an_unknown_reservation_cannot_be_settled(self):
        with self.assertRaises(LedgerError):
            self.ledger.settle(1, 0)


class RecordTest(LedgerTest):
    def rows(self, query):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(query).fetchall()

    def test_each_call_keeps_its_provider_model_and_base(self):
        reservation = self.reserve(1)
        self.assertEqual((reservation.base, reservation.provider, reservation.model),
                         ("abc", "p", "m"))
        self.assertEqual(self.ledger.unsettled(), [reservation])
        self.ledger.settle(reservation.id, 1)
        self.assertEqual(self.rows("SELECT base, provider, model FROM reservations"),
                         [("abc", "p", "m")])

    def test_each_attempt_keeps_the_reason_it_ended(self):
        still_open = self.reserve(1)
        self.ledger.end_attempt("O/R", "wq-1", "at-1", "budget exhausted", now=NOW)
        self.ledger.end_attempt("o/r", "wq-1", "at-1", "budget exhausted", now=TOMORROW)
        with self.assertRaises(LedgerError):
            self.ledger.end_attempt("o/r", "wq-1", "at-1", "submitted")
        self.ledger.end_attempt("o/r", "wq-1", "at-2", "submitted", now=NOW)  # made no calls
        self.assertEqual(self.rows("SELECT * FROM ended_attempts ORDER BY attempt"), [
            ("o/r", "wq-1", "at-1", "2026-01-02T12:00:00Z", "budget exhausted"),
            ("o/r", "wq-1", "at-2", "2026-01-02T12:00:00Z", "submitted")])
        self.assertEqual(self.ledger.unsettled(), [still_open])


class ProcessTest(LedgerTest):
    def test_an_unsettled_reservation_counts_after_a_restart(self):
        output, _ = self.start().communicate("go\n", timeout=60)
        self.assertEqual(output, "reserved\n")
        self.ledger = Ledger(self.path)
        (left,) = self.ledger.unsettled()
        self.assertEqual((left.repo, left.task, left.attempt, left.bound),
                         ("o/r", "wq-1", "at-1", Decimal(1)))
        self.assert_over("task", 1, task_cap="1.99")
        self.assert_over("daily", 1, task="wq-2", daily_cap="1.99")
        self.ledger.settle(left.id, 0)
        self.reserve(1, task_cap=1, daily_cap=1)

    def test_processes_reserving_at_once_cannot_together_pass_a_cap(self):
        self.ledger.unsettled()  # create the file
        for cap, caps in (("daily", {"daily_cap": 2}), ("task", {"task_cap": 2})):
            with self.subTest(cap):
                before = len(self.ledger.unsettled())
                # Separate tasks for the daily cap, one shared task for the per-task cap.
                processes = [self.start(f"wq-{number}" if cap == "daily" else "wq-shared", **caps)
                             for number in range(4)]
                # Hold the lock until all are waiting for it, so that they collide.
                with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
                    db.execute("BEGIN IMMEDIATE")
                    for process in processes:
                        process.stdin.write("go\n")
                        process.stdin.flush()
                    with self.assertRaises(subprocess.TimeoutExpired):
                        processes[0].wait(timeout=0.5)
                    db.execute("ROLLBACK")
                results = sorted(process.communicate(timeout=60)[0] for process in processes)
                self.assertEqual(results, sorted(["reserved\n"] * 2 + [f"{cap}\n"] * 2))
                self.assertEqual(len(self.ledger.unsettled()) - before, 2)


class SafetyTest(LedgerTest):
    def test_amounts_round_against_the_spender(self):
        tiny = Decimal("0.0000001")
        self.assertEqual(self.reserve(tiny).bound, Decimal("0.000001"))
        self.assert_over("task", "0.000001", task="wq-2", task_cap=tiny)
        # More digits than Decimal arithmetic keeps by default.
        self.assertEqual(self.reserve("1." + "0" * 40 + "1").bound, Decimal("1.000001"))

    def test_an_amount_that_is_not_a_plain_bound_is_refused(self):
        for bad in ("-1", "NaN", "Infinity", "1e10", "a dollar", ""):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.reserve(bad)
        for bad in (0.1, None):
            with self.subTest(bad), self.assertRaises(TypeError):
                self.reserve(bad)

    def test_a_ledger_that_cannot_be_used_refuses_to_reserve(self):
        with closing(sqlite3.connect(self.path.parent.parent / "newer")) as db:
            db.execute("PRAGMA user_version = 99")
        (self.path.parent.parent / "damaged").write_text("not a database, but long enough" * 99)
        for name in ("newer", "damaged", "damaged/below-a-file"):
            with self.subTest(name), self.assertRaises(LedgerError):
                self.ledger = Ledger(self.path.parent.parent / name)
                self.reserve(1)

    def test_a_ledger_locked_for_too_long_refuses_to_reserve(self):
        self.reserve(1)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("BEGIN IMMEDIATE")
            with mock.patch.object(ledger, "LOCK_TIMEOUT", 0), self.assertRaises(LedgerError):
                self.reserve(1)

    def test_the_default_path_does_not_depend_on_the_current_directory(self):
        home = os.path.abspath(os.sep + "home")
        with mock.patch.object(Path, "home", return_value=Path(home)):
            for state in ("", "relative/state"):
                with mock.patch.dict(os.environ, {"XDG_STATE_HOME": state}):
                    self.assertEqual(Ledger().path,
                                     Path(home, ".local/state/workq/ledger.sqlite3"))
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": home}):
            self.assertEqual(Ledger().path, Path(home, "workq/ledger.sqlite3"))
        with self.assertRaises(ValueError):
            Ledger("ledger.sqlite3")


if __name__ == "__main__":
    unittest.main()
