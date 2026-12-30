"""Holding a task for a worker, and what claims and status do with holds."""
import json
import threading
import unittest
from unittest import mock

from tests import test_choosing
from workq import holds
from workq.claims import Queue


class HoldTest(test_choosing.ChoosingTest):
    def config(self):
        return self.queue.config(self.queue.load())

    def holds(self):
        return self.config().get("holds", [])

    def test_a_hold_reserves_a_task_for_the_worker_and_its_sub_ids(self):
        self.tasks("- [ ] Wanted.", "- [ ] Other.")
        code, out, err = self.workq("hold", "Wanted", "--for", "alice")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("alice", out)
        [held] = self.holds()
        self.assertEqual((held["for"], held["text"], held["task"]), ("alice", "Wanted.", None))

        status, out, err = self.workq("claim", "--worker", "bob")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"], "Other.")

        status, out, err = self.workq("claim", "--worker", "carol")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("held for alice until", err)

        status, out, err = self.workq("claim", "Wanted", "--worker", "carol")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("held for alice until", err)

    def test_the_worker_it_is_held_for_gets_it_before_any_other_task(self):
        self.tasks("- [ ] Held.", "- [ ] Other.")
        self.assertEqual(self.workq("hold", "Held", "--for", "alice")[0], 0)
        status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"], "Held.")
        self.assertNotIn("holds", self.config())

    def test_hold_reservation_beats_random_choice(self):
        self.tasks("- [ ] Held.", "- [ ] Other.")
        self.assertEqual(self.workq("hold", "Held", "--for", "alice")[0], 0)
        with mock.patch.object(test_choosing.choosing.secrets, "choice",
                               side_effect=lambda choices: choices[-1]):
            _, claim = test_choosing.choosing.claim_task(self.repo, "alice")
        self.assertEqual(claim.text, "Held.")

    def test_a_hold_matches_names_with_a_dash_and_nothing_else(self):
        self.tasks("- [ ] Held.")
        self.workq("hold", "Held", "--for", "alice")
        self.assertEqual(self.workq("claim", "--worker", "alice2")[0], 3)
        status, out, err = self.workq("claim", "--worker", "alice-1")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"], "Held.")

    def test_a_hold_ends_when_the_task_is_claimed(self):
        self.tasks("- [ ] Held.")
        self.workq("hold", "Held", "--for", "alice")
        self.assertEqual(len(self.holds()), 1)
        status, out, _ = self.workq("claim", "--worker", "alice")
        claim = json.loads(out)
        self.assertEqual(status, 0)
        self.assertEqual(self.holds(), [])
        self.queue.release(claim["task"], claim["attempt"], "Free again.")
        status, out, err = self.workq("claim", "Held", "--worker", "bob")
        self.assertEqual((status, err), (0, ""))

    def test_a_hold_ends_with_the_end_action(self):
        self.tasks("- [ ] Held.")
        self.workq("hold", "Held", "--for", "alice")
        code, out, err = self.workq("hold")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("held for alice", out)
        code, out, err = self.workq("hold", "Held", "--end")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("ended hold", out)
        self.assertEqual(self.holds(), [])
        self.assertIn("no holds", self.workq("hold")[1])
        status, out, _ = self.workq("claim", "--worker", "bob")
        self.assertEqual((status, json.loads(out)["text"]), (0, "Held."))

    def test_a_hold_ends_when_its_time_is_up(self):
        self.tasks("- [ ] Held.")
        self.assertEqual(self.workq("hold", "Held", "--for", "alice", "--minutes", "60")[0], 0)
        config = self.config()
        config["holds"][0]["expires_at"] = "2000-01-01T00:00:00Z"
        self.push("work-queue", ".workq/config.json", json.dumps(config, indent=2) + "\n")
        self.assertIn("no holds", self.workq("hold")[1])
        status, out, err = self.workq("claim", "--worker", "bob")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"], "Held.")

    def test_holding_claimed_finished_or_already_held_is_refused(self):
        self.tasks("- [ ] Claimed.", "- [x] Done.", "- [ ] Held.")
        self.hold("Claimed.", worker="bob")
        for args, part in ((("hold", "Claimed.", "--for", "alice"), "claimed by bob"),
                           (("hold", "Done.", "--for", "alice"), "finished")):
            with self.subTest(part):
                code, out, err = self.workq(*args)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(part, err)
        self.assertEqual(self.workq("hold", "Held.", "--for", "alice")[0], 0)
        code, out, err = self.workq("hold", "Held.", "--for", "bob")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("already held for alice", err)

    def test_a_task_without_an_id_can_be_held_and_claimed(self):
        self.tasks("- [ ] Bare task.")
        self.assertEqual(self.workq("hold", "Bare task.", "--for", "alice")[0], 0)
        [held] = self.holds()
        self.assertIsNone(held["task"])
        self.assertEqual(held["text"], "Bare task.")
        status, out, err = self.workq("claim", "--worker", "bob")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("held for alice", err)
        status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"], "Bare task.")
        self.assertEqual(self.holds(), [])

    def test_list_and_status_show_holds(self):
        self.tasks("- [ ] Held.", "- [ ] Free.")
        self.workq("hold", "Held.", "--for", "alice")
        code, out, err = self.workq("hold")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("held for alice until", out)
        self.assertIn("Held.", out)

        code, out, err = self.workq("status")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("holds:", out)
        self.assertIn("held for alice until", out)
        data = json.loads(self.workq("status", "--json")[1])
        self.assertEqual([hold["for"] for hold in data["holds"]], ["alice"])
        held = next(task for task in data["tasks"] if task["text"] == "Held.")
        self.assertEqual(held["state"], "available")
        self.assertIn("held for alice", held["reason"])

    def test_two_holds_at_the_same_moment_are_both_kept(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        barrier = threading.Barrier(2)
        real = Queue._commit
        calls, lock, errors, won = [], threading.Lock(), [], []

        def commit_then_wait(queue, *args, **kwargs):
            commit = real(queue, *args, **kwargs)
            with lock:
                calls.append(commit)
                number = len(calls)
            if number <= 2:
                barrier.wait(timeout=10)
            return commit

        def run(worker, query):
            try:
                won.append(holds.add_hold(Queue(self.repo), query, worker))
            except Exception as error:
                errors.append(error)

        with mock.patch.object(Queue, "_commit", commit_then_wait):
            threads = [threading.Thread(target=run, args=("alice", "One.")),
                       threading.Thread(target=run, args=("bob", "Two."))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(hold.worker for hold in won), ["alice", "bob"])
        self.assertEqual(sorted(hold.worker for hold in holds.active_holds(self.config())),
                         ["alice", "bob"])


if __name__ == "__main__":
    unittest.main()
