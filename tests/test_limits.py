"""`tasks_per_day` and `hours` of `workq worker`."""
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from unittest import mock

from workq import limits

UTC = timezone.utc
HOUR = timedelta(hours=1)


class Summer(tzinfo):
    """One hour ahead of UTC, and two from 29 March 2026 01:00 UTC to 25 October 01:00 UTC."""

    START, END = datetime(2026, 3, 29, 1), datetime(2026, 10, 25, 1)

    def utcoffset(self, moment):
        return HOUR + self.dst(moment)

    def dst(self, moment):
        naive = moment.replace(tzinfo=None)
        return HOUR if self.START + 2 * HOUR <= naive < self.END + HOUR else timedelta(0)

    def fromutc(self, moment):
        summer = self.START <= moment.replace(tzinfo=None) < self.END
        return moment + (2 if summer else 1) * HOUR


def at(*parts, zone=UTC):
    return datetime(*parts, tzinfo=zone).astimezone(UTC)


def values(tasks=3, hours="00:00-24:00"):
    return {"tasks_per_day": tasks, "hours": hours, "minutes_per_task": 120}


class LimitsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "workq"

    def start(self, now, *, zone=UTC, keep=True, **limits_):
        with limits.reserve(values(**limits_), folder=self.folder, now=now, zone=zone) as run:
            if keep:
                run.keep(task="wq-1")

    def when(self, now, *, zone=UTC, **limits_):
        with self.assertRaises(limits.LimitReached) as caught:
            self.start(now, zone=zone, **limits_)
        return caught.exception.reason, f"{caught.exception.when:%m-%d %H:%M}"

    def test_no_more_runs_than_the_limit_on_one_day_and_again_after_midnight(self):
        self.start(at(2026, 5, 1, 22), tasks=2)
        self.start(at(2026, 5, 1, 23, 59), tasks=2)
        reason, when = self.when(at(2026, 5, 1, 23, 59, 30), tasks=2)
        self.assertIn("tasks_per_day: 2 runs", reason)
        self.assertEqual(when, "05-02 00:00")
        self.start(at(2026, 5, 2, 0), tasks=2)

    def test_the_day_is_the_local_one(self):
        zone = timezone(timedelta(hours=-5))
        self.start(at(2026, 5, 2, 3), zone=zone, tasks=1)  # 1 May, 22:00 there
        self.assertEqual(self.when(at(2026, 5, 2, 4, 59), zone=zone, tasks=1)[1], "05-02 00:00")
        self.start(at(2026, 5, 2, 5), zone=zone, tasks=1)

    def test_a_clock_that_was_set_back_does_not_start_the_count_again(self):
        self.start(at(2026, 5, 2, 12), tasks=1)
        self.assertEqual(self.when(at(2026, 5, 1, 12), tasks=1)[1], "05-03 00:00")

    def test_a_run_dated_far_ahead_is_named_and_no_day_is_promised(self):
        self.start(at(2031, 5, 2, 12), tasks=1)
        with self.assertRaises(limits.LimitReached) as caught:
            self.start(at(2026, 5, 1, 12), tasks=1)
        self.assertIsNone(caught.exception.when)
        self.assertNotIn("may start at", str(caught.exception))
        self.assertIn(str(self.folder / "runs.json"), str(caught.exception))

    def test_a_run_that_never_started_an_agent_is_not_counted(self):
        self.start(at(2026, 5, 1, 12), keep=False, tasks=1)
        self.start(at(2026, 5, 1, 12), tasks=1)

    def test_runs_start_only_within_hours_and_over_midnight(self):
        night = "22:00-07:00"
        reason, when = self.when(at(2026, 5, 1, 7), hours=night)
        self.assertEqual((reason, when), ("hours: it is outside 22:00-07:00", "05-01 22:00"))
        self.start(at(2026, 5, 1, 22), hours=night)
        self.start(at(2026, 5, 2, 6, 59), hours=night)

    def test_when_the_day_is_used_up_it_goes_on_at_the_next_hours(self):
        self.start(at(2026, 5, 1, 9), tasks=1, hours="09:00-17:00")
        self.assertEqual(self.when(at(2026, 5, 1, 10), tasks=1, hours="09:00-17:00")[1],
                         "05-02 09:00")

    def test_hours_and_days_follow_a_change_to_summer_time(self):
        zone = Summer()
        # At 00:30 UTC it is 01:30 there, and at 01:00 UTC the clock jumps from 02:00 to 03:00.
        self.assertEqual(self.when(at(2026, 3, 29, 0, 30), zone=zone, hours="03:00-05:00")[1],
                         "03-29 03:00")
        self.start(at(2026, 3, 29, 1), zone=zone, hours="03:00-05:00")
        # Hours that the clock skips that night come again the next one.
        self.assertEqual(self.when(at(2026, 3, 29, 0, 30), zone=zone, hours="02:00-02:30")[1],
                         "03-30 02:00")
        # The day of the change has 23 hours, and ends at 22:00 UTC.
        self.assertEqual(self.when(at(2026, 3, 29, 21, 59), zone=zone, tasks=1)[1],
                         "03-30 00:00")
        self.start(at(2026, 3, 29, 22), zone=zone, tasks=1)

    def test_two_that_start_at_the_same_time_are_both_counted(self):
        now, ready, results = at(2026, 5, 1, 12), threading.Barrier(8), []

        def work():
            ready.wait()
            try:
                self.start(now, tasks=3)
                results.append(True)
            except limits.LimitReached:
                results.append(False)

        threads = [threading.Thread(target=work) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results), [False] * 5 + [True] * 3)
        self.assertEqual(len(limits.read(self.folder)), 3)

    def test_status_shows_runs_and_what_is_running_and_changes_nothing(self):
        now = at(2026, 5, 1, 12)
        lines = limits.status(values(), folder=self.folder, now=now, zone=UTC)
        self.assertIn("runs today: 0 of 3", lines)
        self.assertFalse(self.folder.exists())
        with limits.reserve(values(tasks=1), folder=self.folder, now=now, zone=UTC) as run:
            run.keep(task="wq-1", worker="w1")
            before = (self.folder / "runs.json").read_bytes()
            lines = limits.status(values(tasks=1), folder=self.folder, now=now, zone=UTC)
            self.assertEqual(lines[lines.index("running now:") + 1], "  2026-05-01 12:00  wq-1  w1")
            self.assertEqual(lines[-1], "next run: tasks_per_day: 1 runs were started today, and "
                             "the limit is 1; the next run may start at 2026-05-02 00:00")
            self.assertEqual((self.folder / "runs.json").read_bytes(), before)
        lines = limits.status(values(), folder=self.folder, now=now, zone=UTC)
        self.assertIn("running now: nothing", lines)
        self.assertIn("runs today: 1 of 3", lines)

    def listed(self, now=at(2026, 5, 1, 12)):
        return limits.status(values(), folder=self.folder, now=now, zone=UTC)

    def files(self):
        return sorted((path.name, path.read_bytes() if path.suffix == ".json" else None)
                      for path in (self.folder / "workers").iterdir())

    def test_status_lists_each_worker_that_is_up_and_what_it_does(self):
        self.assertIn("workers up: none", self.listed())
        self.assertFalse(self.folder.exists())
        with limits.up("w1", "/repo/a", folder=self.folder) as first, \
                limits.up("w2", "/repo/b", folder=self.folder) as second:
            lines = self.listed()
            start = lines.index("workers up:")
            self.assertEqual(lines[start + 1:start + 3], [
                "  w1  /repo/a  waits for a task", "  w2  /repo/b  waits for a task"])
            first.runs("wq-1")
            second.waits_for_limit(at(2026, 5, 2, 0))
            before = self.files()
            lines = self.listed()
            self.assertIn("  w1  /repo/a  runs an agent on wq-1", lines)
            self.assertIn("  w2  /repo/b  waits for a limit until 2026-05-02 00:00", lines)
            self.assertEqual(self.files(), before)
            second.waits_for_limit(None)
            self.assertIn("  w2  /repo/b  waits for a limit", self.listed())
        self.assertIn("workers up: none", self.listed())
        self.assertEqual(self.files(), [])

    def crash_a_worker(self):
        crash = ("import os, sys\nfrom pathlib import Path\nfrom workq import limits\n"
                 "with limits.up('w1', '/repo', folder=Path(sys.argv[1])):\n    os._exit(1)\n")
        root = Path(__file__).resolve().parent.parent
        ended = subprocess.run([sys.executable, "-c", crash, str(self.folder)], cwd=root)
        self.assertEqual((ended.returncode, len(self.files())), (1, 2))

    def test_a_worker_that_crashed_is_not_listed_and_the_next_one_cleans_up(self):
        self.crash_a_worker()
        self.assertIn("workers up: none", self.listed())
        self.assertEqual(len(self.files()), 2)  # `--status` removes nothing
        with limits.up("w2", "/repo", folder=self.folder):
            self.assertEqual(len(self.files()), 2)
        self.assertEqual(self.files(), [])

    def test_one_short_hold_by_another_look_does_not_list_a_crashed_worker(self):
        self.crash_a_worker()
        lock, = (self.folder / "workers").glob("*.lock")
        other = limits.locked(lock)  # the lock as another look holds it while it checks it
        self.assertTrue(other.__enter__())
        self.addCleanup(other.gen.close)
        # The other look is done while this one waits to check again.
        with mock.patch.object(limits.time, "sleep", lambda seconds: other.gen.close()):
            self.assertIn("workers up: none", self.listed())

    def test_a_list_that_cannot_be_written_does_not_stop_a_worker(self):
        self.folder.mkdir()
        (self.folder / "workers").write_text("in the way", encoding="utf-8")
        with limits.up("w1", "/repo", folder=self.folder) as worker:
            worker.runs("wq-1")
        self.assertIn("workers up: none", self.listed())

    def test_a_count_that_cannot_be_read_starts_nothing(self):
        self.folder.mkdir()
        (self.folder / "runs.json").write_text("{}x", encoding="utf-8")
        with self.assertRaisesRegex(limits.CannotCount, "move it away"):
            self.start(at(2026, 5, 1, 12))


if __name__ == "__main__":
    unittest.main()
