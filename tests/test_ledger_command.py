import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from workq import cli
from workq.ledger import Ledger, OverCap
from workq.table import display_width


class LedgerCommandTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(Path(directory.name).resolve())})
        patch.start()
        self.addCleanup(patch.stop)
        self.ledger = Ledger()

    def reserve(self, usd, task="wq-1", daily_cap=100, task_cap=100):
        return self.ledger.reserve("o/r", task, "at-1", usd, base="abc", provider="p", model="m",
                                   daily_cap=daily_cap, task_cap=task_cap)

    def run_command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = cli.main(["ledger", *map(str, args)])
        return status, out.getvalue(), err.getvalue()

    def assert_refused(self, message, *args):
        before = self.ledger.unsettled()
        status, out, err = self.run_command("settle", *args)
        self.assertEqual((status, out), (1, ""))
        self.assertTrue(err.startswith("workq ledger: "), err)
        self.assertIn(message, err)
        self.assertEqual(self.ledger.unsettled(), before)

    def test_it_lists_only_open_reservations(self):
        self.assertIn("no open reservations", self.run_command()[1])
        settled = self.reserve(1, task="wq-settled")
        self.ledger.settle(settled.id, 1)
        self.reserve("0.25", task="wq-a")
        self.reserve("0.000001", task="wq-b")
        status, out, _ = self.run_command()
        self.assertEqual(status, 0)
        path, _, first, second, total = out.splitlines()
        self.assertIn(str(self.ledger.path), path)
        for line, values in ((first, ["2", "$0.250000", "p/m", "o/r", "wq-a", "at-1"]),
                             (second, ["3", "$0.000001", "p/m", "o/r", "wq-b", "at-1"])):
            cells = line.split()
            self.assertEqual(cells[:1] + cells[3:], values)  # 1 and 2 are the date and time
        self.assertEqual(total, "total: $0.250001")

    def test_it_lists_in_either_order(self):
        for task in ("wq-a", "wq-b", "wq-c"):
            self.reserve("0.10", task=task)
        for options, expected in (((), [1, 2, 3]), (("--reverse",), [3, 2, 1])):
            with self.subTest(options):
                status, out, _ = self.run_command(*options)
                self.assertEqual(status, 0)
                path, header, *rows, total = out.splitlines()
                self.assertTrue(path.startswith("ledger: "))
                self.assertTrue(header.startswith("ID "))
                self.assertEqual([int(row.split()[0]) for row in rows], expected)
                self.assertEqual(total, "total: $0.300000")
                data = json.loads(self.run_command("--json", *options)[1])
                self.assertEqual([item["id"] for item in data["reservations"]], expected)

    def test_json_has_the_same_facts(self):
        path = str(self.ledger.path)
        data = json.loads(self.run_command("--json")[1])
        self.assertEqual((data["ledger"], data["reservations"]), (path, []))
        held = self.reserve("0.25", task="wq-a")
        self.assertEqual(json.loads(self.run_command("--json")[1]), {
            "ledger": path,
            "reservations": [{"id": held.id,
                              "reserved_at": f"{held.reserved_at:%Y-%m-%dT%H:%M:%SZ}",
                              "bound_usd": "0.250000", "provider": "p", "model": "m",
                              "repo": "o/r", "task": "wq-a", "attempt": "at-1"}],
            "total_usd": "0.250000"})

    def test_the_table_fits_a_terminal_and_is_whole_in_a_pipe(self):
        self.assertEqual(self.run_command("--table"), self.run_command())
        self.assertIn("no open reservations", self.run_command("--table")[1])
        self.ledger.reserve("o/r", "wq-a", "at-1", "0.25", base="abc", provider="p",
                            model="long-" * 30, daily_cap=100, task_cap=100)
        self.reserve("0.10", task="\u6f22\u5b57")
        self.assertEqual(self.run_command("--table")[1].count("long-"), 30)
        with mock.patch("workq.table.terminal_width", return_value=80):
            status, out, _ = self.run_command("--table", "--reverse")
        path, header, *rows, total = out.splitlines()
        self.assertEqual((status, path, total),
                         (0, f"ledger: {self.ledger.path}", "total: $0.350000"))
        self.assertEqual([row.split()[0] for row in rows], ["2", "1"])
        self.assertRegex(rows[1], r" p/long-\S*\.\.\. ")
        for row in rows:
            self.assertLessEqual(display_width(row), 80)
            self.assertEqual(display_width(row[:row.index("at-1")]), header.index("ATTEMPT"))
        with self.assertRaises(SystemExit):
            self.run_command("--table", "--json")

    def test_the_list_options_do_not_go_with_settle(self):
        held = self.reserve(3)
        for option in ("--json", "--table", "--reverse"):
            with self.subTest(option), self.assertRaises(SystemExit):
                self.run_command(option, "settle", held.id, 0)
        self.assertEqual(self.ledger.unsettled(), [held])

    def assert_settling_frees_room(self, cap, other_task):
        caps = {f"{cap}_cap": 3}
        held = self.reserve(3, **caps)
        with self.assertRaises(OverCap) as caught:
            self.reserve("2.60", task=other_task, **caps)
        self.assertEqual(caught.exception.cap, cap)
        status, out, _ = self.run_command("settle", held.id, "0.40")
        self.assertEqual(status, 0)
        self.assertIn(f"settled reservation {held.id} at $0.40", out)
        with self.assertRaises(OverCap):  # the cost itself still counts
            self.reserve("2.61", task=other_task, **caps)
        self.reserve("2.60", task=other_task, **caps)

    def test_settling_frees_room_under_the_task_cap(self):
        self.assert_settling_frees_room("task", other_task="wq-1")

    def test_settling_frees_room_under_the_daily_cap(self):
        self.assert_settling_frees_room("daily", other_task="wq-2")

    def test_a_call_that_was_not_billed_is_settled_at_0(self):
        held = self.reserve(3, task_cap=3)
        self.assertEqual(self.run_command("settle", held.id, 0)[0], 0)
        self.reserve(3, task_cap=3)

    def test_settling_again_is_refused_only_at_another_cost(self):
        held = self.reserve(3)
        self.run_command("settle", held.id, "0.40")
        status, out, _ = self.run_command("settle", held.id, "0.4")
        self.assertEqual(status, 0)
        self.assertIn("already settled", out)
        self.assert_refused("already settled at $0.400000, not $0.500000", held.id, "0.50")

    def test_an_unknown_reservation_is_refused(self):
        self.reserve(3)
        for unknown in (0, 2, 2**64):
            with self.subTest(unknown):
                self.assert_refused(f"there is no reservation {unknown}", unknown, 0)

    def test_a_bad_amount_is_refused(self):
        held = self.reserve(3)
        for bad in ("$1", "-1", "NaN", ""):
            with self.subTest(bad):
                self.assert_refused("amount", held.id, bad)

    def test_a_damaged_ledger_is_reported(self):
        self.ledger.path.parent.mkdir(parents=True)
        self.ledger.path.write_text("not a database, but long enough" * 99)
        for args in ((), ("settle", 1, 0)):
            with self.subTest(args):
                status, _, err = self.run_command(*args)
                self.assertEqual(status, 1)
                self.assertIn("workq ledger: cannot use the ledger", err)


if __name__ == "__main__":
    unittest.main()
