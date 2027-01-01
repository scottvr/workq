"""When waiting for the checks of a pull request ends, with a stand-in for GitHub and the clock."""
import contextlib
import unittest
from unittest import mock

from workq import check_wait
from workq.github import CheckResult, GitHubError

HEAD = "a" * 40
PASSED = CheckResult("tests", "SUCCESS")
RUNNING = CheckResult("tests", "IN_PROGRESS")


class Clock:
    """Time that passes only while somebody sleeps. `on_sleep` changes the scene meanwhile."""

    def __init__(self, on_sleep=None):
        self.now = 0
        self.on_sleep = on_sleep

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        if self.on_sleep:
            self.on_sleep()

    @contextlib.contextmanager
    def running(self):
        with mock.patch.object(check_wait, "sleep", self.sleep), \
                mock.patch.object(check_wait, "monotonic", self.monotonic):
            yield self


def look(*checks, state="open", head=HEAD, mergeable="MERGEABLE"):
    return state, "trunk", head, mergeable, checks


class Pulls:
    """Answers each look with the next of `looks`, and then with the last one again."""

    def __init__(self, *looks):
        self.looks = list(looks)
        self.count = 0

    def progress(self, number):
        answer = self.looks[min(self.count, len(self.looks) - 1)]
        self.count += 1
        if isinstance(answer, Exception):
            raise answer
        return answer


class WaitTest(unittest.TestCase):
    def wait(self, *looks, minutes=60):
        self.pulls, self.clock, self.notes = Pulls(*looks), Clock(), []
        with self.clock.running():
            check_wait.wait(self.pulls, 7, HEAD, minutes, self.notes.append)

    def stopped(self, part, *looks, **options):
        with self.assertRaises(check_wait.Stopped) as raised:
            self.wait(*looks, **options)
        self.assertIn(part, str(raised.exception))

    def test_done_checks_are_looked_at_twice(self):
        self.wait(look(PASSED))
        self.assertEqual(self.pulls.count, 2)

    def test_it_waits_for_pending_checks_and_says_so_once(self):
        self.wait(look(RUNNING), look(RUNNING), look(PASSED))
        self.assertEqual(self.pulls.count, 4)
        self.assertEqual(self.notes[0], "waiting for PR 7: tests is IN_PROGRESS")
        self.assertEqual(len(self.notes), 2)

    def test_a_check_reported_after_the_others_is_waited_for(self):
        late = CheckResult("all", "QUEUED")
        self.wait(look(PASSED), look(PASSED, late), look(PASSED, CheckResult("all", "SUCCESS")))
        self.assertEqual(self.pulls.count, 4)

    def test_a_failed_check_stops_it_while_others_still_run(self):
        self.stopped("failed check: lint is FAILURE",
                     look(RUNNING), look(RUNNING, CheckResult("lint", "FAILURE")))
        self.assertEqual(self.pulls.count, 2)

    def test_a_changed_head_stops_it(self):
        self.stopped("head is " + "b" * 40, look(RUNNING), look(RUNNING, head="b" * 40))

    def test_a_conflict_stops_it(self):
        self.stopped("conflicts with trunk", look(RUNNING), look(mergeable="CONFLICTING"))
        self.assertEqual(self.pulls.count, 2)

    def test_a_merged_or_closed_pull_request_stops_it(self):
        self.stopped("already merged", look(state="merged"))
        self.stopped("closed, not open", look(state="closed"))

    def test_an_unknown_mergeability_is_waited_out(self):
        self.wait(look(PASSED, mergeable="UNKNOWN"), look(PASSED))
        self.assertIn("whether it conflicts", self.notes[0])

    def test_without_checks_it_gives_github_time_to_report_one(self):
        self.wait(look())
        self.assertEqual(self.clock.now, check_wait.UNREPORTED)
        self.wait(look(), look(RUNNING), look(PASSED))
        self.assertEqual(self.pulls.count, 4)

    def test_it_ends_after_the_time_given(self):
        self.stopped("after 5 minute(s) it still waits for tests is IN_PROGRESS",
                     look(RUNNING), minutes=5)
        self.assertEqual(self.clock.now, 5 * 60)

    def test_a_later_failure_of_github_is_tried_again(self):
        self.wait(look(RUNNING), GitHubError("502"), look(PASSED))
        self.assertIn("GitHub to answer (502)", self.notes[1])

    def test_a_first_failure_of_github_is_not(self):
        with self.assertRaises(GitHubError):
            self.wait(GitHubError("not logged in"))
        self.assertEqual(self.pulls.count, 1)


if __name__ == "__main__":
    unittest.main()
