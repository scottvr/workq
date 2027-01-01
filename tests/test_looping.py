"""When `workq worker` goes on, waits and stops, without agents or waiting."""
import unittest
from unittest import mock

from workq import looping
from workq.claims import GitError
from workq.github import GitHubError


class KeepGoingTest(unittest.TestCase):
    def setUp(self):
        self.notes, self.waits = [], []
        self.stop = looping.Stop(self.notes.append)
        patch = mock.patch.object(looping, "sleep", self.waits.append)
        patch.start()
        self.addCleanup(patch.stop)

    def run_through(self, *results):
        """Keep going through `results`, and press Ctrl-C while idle after the last."""
        results = list(results)

        def step():
            if not results:
                self.stop.asked = True
                return None
            result = results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        return looping.keep_going(step, self.stop, self.notes.append), results

    def test_it_waits_only_when_there_was_nothing(self):
        stopped, left = self.run_through((True, "a"), None, None, (True, "b"))
        self.assertEqual((stopped, left), (False, []))
        self.assertEqual(self.waits, [looping.LOOK_EVERY] * 2)

    def test_a_submission_starts_the_count_of_failures_again(self):
        stopped, left = self.run_through(
            (False, "a"), (False, "b"), (True, "c"), (False, "d"), (False, "e"), (False, "f"),
            (True, "g"))
        self.assertEqual((stopped, left), (True, [(True, "g")]))
        self.assertEqual(self.notes[-3:], ["  d", "  e", "  f"])

    def test_what_cannot_be_looked_at_is_tried_again(self):
        stopped, _ = self.run_through((False, "a"), GitError("down"), GitHubError("down"),
                                      GitError("down"), (False, "b"))
        self.assertFalse(stopped)
        self.assertEqual(len(self.waits), 3)

    def test_ctrl_c_once_lets_a_run_finish_and_twice_does_not(self):
        self.stop.busy = True
        self.stop.handle()
        self.assertTrue(self.stop.asked)
        self.assertIn("press Ctrl-C again", self.notes[0])
        with self.assertRaises(KeyboardInterrupt):
            self.stop.handle()

    def test_ctrl_c_while_idle_stops_at_once(self):
        with self.assertRaises(KeyboardInterrupt):
            self.stop.handle()


if __name__ == "__main__":
    unittest.main()
