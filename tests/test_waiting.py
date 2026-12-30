"""`workq claim --wait`, with a clock that moves only when the command sleeps."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import test_choosing
from tests.repos import git
from workq import choosing, waiting
from workq.claims import GitError, Queue


class Clock:
    """Stands in for the `time` module. `later` maps a minute to what happens in the sleep that
    ends then."""

    def __init__(self, later=None):
        self.now = 1000.0
        self.slept = []  # in minutes
        self.later = later or {}

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.slept.append(seconds / 60)
        self.later.pop(round((self.now - 1000) / 60), lambda: None)()


class LooksTest(unittest.TestCase):
    def looks(self, wait, every, takes=()):
        """Return when each look began, in seconds. `takes` says how long the first ones take."""
        clock, began, takes = Clock(), [], list(takes)
        with mock.patch.object(waiting, "time", clock):
            for _ in waiting.looks(wait, every):
                began.append(clock.now - 1000)
                clock.now += takes.pop(0) if takes else 0
        return began

    def test_it_looks_at_once_and_regularly_and_when_the_time_is_up(self):
        self.assertEqual(self.looks(1500, 600), [0, 600, 1200, 1500])
        self.assertEqual(self.looks(60, 600), [0, 60])

    def test_time_spent_looking_does_not_shift_the_next_look(self):
        self.assertEqual(self.looks(180, 60, [5, 20, 5]), [0, 60, 120, 180])

    def test_it_never_looks_twice_in_a_minute(self):
        self.assertEqual(self.looks(630, 600), [0, 600])
        self.assertEqual(self.looks(300, 60, [110]), [0, 110, 170, 230, 290])

    def test_a_look_that_outlasts_the_time_is_the_last(self):
        self.assertEqual(self.looks(120, 60, [500]), [0])


class WaitTest(test_choosing.ChoosingTest):
    def wait(self, *args, later=None, minutes=30):
        """Wait as alice. `later` maps a minute to what somebody else does just before it."""
        self.clock = Clock(later)
        with mock.patch.object(waiting, "time", self.clock):
            return self.workq("claim", *args, "--worker", "alice", "--wait", str(minutes))

    @staticmethod
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    def mine(self):
        return [claim for claim in self.queue.load().claims.values() if claim.worker == "alice"]

    def test_an_available_task_is_claimed_without_waiting(self):
        self.tasks("- [ ] Only.")
        status, out, err = self.wait()
        self.assertEqual((status, json.loads(out)["text"], err), (0, "Only.", ""))
        self.assertEqual(self.clock.slept, [])

    def test_a_task_that_appears_later_is_claimed(self):
        self.tasks("- [x] Done.")
        status, out, err = self.wait(
            later={20: lambda: self.tasks("- [x] Done.", "- [ ] New.")})
        self.assertEqual((status, json.loads(out)["text"]), (0, "New."))
        self.assertEqual(self.clock.slept, [10, 10])
        self.assertEqual(err.splitlines(), [
            "nothing to claim: TASKS.md on trunk has no unchecked boxes",
            "waiting for up to 30 min, and looking every 10 min"])

    def test_when_time_runs_out_it_exits_as_without_waiting(self):
        self.tasks("- [ ] Running.")
        self.hold("Running.")
        before = self.tip()
        status, out, err = self.wait("--every", "15", minutes=40)
        self.assertEqual((status, out), (3, ""))
        self.assertEqual(self.clock.slept, [15, 15, 10])
        self.assertEqual(err.count("nothing to claim"), 1)
        self.assertEqual(err.count("waiting"), 1)
        self.assertTrue(err.endswith("the time is up\n"), err)
        self.assertEqual(self.tip(), before)

    def test_the_reason_is_said_again_only_if_it_changes(self):
        self.tasks("- [ ] Running.")
        old = self.hold("Running.")
        later = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=2)

        def renew_and_move():
            self.write(old, expires_at=later)
            self.tasks("- [x] Done.", "- [ ] Running.")

        status, _, err = self.wait(later={
            10: renew_and_move, 20: lambda: self.write(old, state="submitted", pr=12)})
        self.assertEqual(status, 3)
        self.assertEqual(err.count("is claimed by bob"), 1)
        self.assertEqual(err.count("is submitted as PR 12"), 1)
        self.assertEqual(err.count("waiting"), 1)

    def test_a_named_task_is_waited_for_and_no_other_is_taken(self):
        self.tasks("- [ ] Wanted.", "- [ ] Other.")
        old = self.hold("Wanted.")
        status, out, _ = self.wait(
            "Wanted", later={10: lambda: self.write(old, state="released", reason="Not now.")})
        self.assertEqual((status, json.loads(out)["task"]), (0, old.task))
        self.assertEqual(len(self.queue.load().claims), 1)

    def test_a_worker_that_holds_another_task_does_not_wait(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        old = self.hold("One.", worker="alice")
        status, out, err = self.wait("Two.")
        self.assertEqual((status, out, self.clock.slept), (3, "", []))
        self.assertIn(f"you already hold {old.task}", err)

    def test_an_unreachable_remote_is_reported_and_tried_again(self):
        self.tasks("- [ ] Only.")
        away = self.root / "away.git"
        self.remote.rename(away)
        status, out, err = self.wait(later={20: lambda: away.rename(self.remote)})
        self.assertEqual((status, json.loads(out)["text"]), (0, "Only."))
        self.assertEqual(self.clock.slept, [10, 10])
        self.assertEqual(err.count("cannot look for a task: git fetch failed"), 1)

    def test_a_remote_that_stays_unreachable_is_a_failure(self):
        self.remote.rename(self.root / "away.git")
        status, out, err = self.wait()
        self.assertEqual((status, out, self.clock.slept), (1, "", [10, 10, 10]))
        self.assertEqual(err.count("cannot look for a task"), 1)

    def test_github_failing_is_reported_and_tried_again(self):
        self.tasks("- [ ] Expired.")
        old = self.hold("Expired.", expired=True)
        (self.bin / "gh.json").unlink()
        status, out, err = self.wait(later={20: self.pulls})
        self.assertEqual((status, json.loads(out)["task"]), (0, old.task))
        self.assertEqual(self.clock.slept, [10, 10])
        self.assertEqual(err.count("gh auth login"), 1)

    def test_failures_that_waiting_cannot_help_end_it(self):
        self.tasks("- [ ] Only.")
        with self.subTest("the remote refuses the push"):
            hook = self.remote / "hooks" / "pre-receive"
            hook.parent.mkdir(exist_ok=True)
            hook.write_text("#!/bin/sh\necho no entry >&2\nexit 1\n")
            hook.chmod(0o755)
            status, out, err = self.wait()
            self.assertEqual((status, out, self.clock.slept), (1, "", []))
            self.assertIn("no entry", err)
            hook.unlink()
        with self.subTest("a record cannot be read"):
            self.push("work-queue", ".workq/claims/wq-0000000a.json", "{}")
            status, out, err = self.wait()
            self.assertEqual((status, out, self.clock.slept), (1, "", []))
            self.assertIn("bad claim record", err)
        with self.subTest("there is no remote"):
            git(self.repo, "remote", "remove", "origin")
            status, out, err = self.wait()
            self.assertEqual((status, out, self.clock.slept), (1, "", []))

    def test_every_needs_wait(self):
        status, out, err = self.workq("claim", "--worker", "alice", "--every", "5")
        self.assertEqual((status, out, err), (1, "", "workq: --every needs --wait\n"))

    def test_ctrl_c_while_waiting(self):
        self.tasks("- [x] Done.")
        before = self.tip()
        status, out, err = self.wait(later={10: self.interrupt})
        self.assertEqual((status, out), (130, ""))
        self.assertTrue(err.endswith("stopped; no task was claimed\n"), err)
        self.assertEqual(self.tip(), before)

    def test_ctrl_c_just_after_the_claim_was_pushed_reports_it(self):
        self.tasks("- [ ] Only.")
        publish = Queue._publish

        def crash(*args):
            publish(*args)
            raise KeyboardInterrupt

        with mock.patch.object(Queue, "_publish", crash):
            status, out, err = self.wait()
        [claim] = self.mine()
        self.assertEqual((status, out), (130, claim.to_json()))
        self.assertIn(f"alice holds {claim.task}", err)

    def test_ctrl_c_just_before_the_claim_is_pushed(self):
        self.tasks("- [ ] Only.")
        with mock.patch.object(Queue, "_push", self.interrupt):
            status, out, err = self.wait()
        self.assertEqual((status, out, self.mine()), (130, "", []))
        self.assertIn("no task was claimed", err)

    def test_ctrl_c_when_the_queue_cannot_be_read_says_what_to_check(self):
        for problem in (KeyboardInterrupt, GitError("git fetch failed: no route")):
            with (self.subTest(problem), mock.patch.object(Queue, "load", side_effect=problem),
                  mock.patch.object(choosing, "claim_task", self.interrupt)):
                status, out, err = self.wait()
                self.assertEqual((status, out), (130, ""))
                self.assertIn("`workq status` shows whether alice holds one", err)
