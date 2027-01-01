"""Text from the queue is shown with its control characters written out."""
import dataclasses
import unittest
from datetime import datetime, timezone

from tests import test_choosing, test_submitting
from workq import reviewing
from workq.claims import Revision
from workq.visibility import visible

ESCAPE = "\x1b]0;title\x07\x1b[2J"
SHOWN = "\\x1b]0;title\\x07\\x1b[2J"
REASON = f"Bad {ESCAPE} reason."


class VisibleTest(unittest.TestCase):
    def test_control_and_invisible_characters_are_written_out(self):
        self.assertEqual(visible("a\x1b[2J\rb\x9b\u202e\x00"), "a\\x1b[2J\\rb\\x9b\\u202e\\x00")

    def test_line_breaks_and_tabs_stay(self):
        self.assertEqual(visible("one\n\ttwo\r\nthree é"), "one\n\ttwo\nthree é")


class CommandTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        self.tasks("- [ ] One.")

    def record(self, state, **changes):
        claim = self.hold("One.", worker="w1", base=self.queue.fetch_branch("trunk"))
        if state == "asked":
            changes.update(state="submitted", pr=7, revise=Revision(
                id="rv-0000000a", reason=REASON, answered=False,
                requested_at=datetime.now(timezone.utc).replace(microsecond=0)))
        else:
            changes.update(state=state, reason=REASON)
        return self.write(claim, **changes)

    def shows(self, *args):
        """Run a command, and check that it shows the reason and sends no escape to the terminal."""
        _, out, err = self.workq(*args)
        self.assertIn(SHOWN, out + err, args)
        self.assertNotIn("\x1b", out + err, args)
        self.assertNotIn("\x07", out + err, args)

    def test_watch(self):
        for state in ("paused", "released", "asked"):
            with self.subTest(state=state):
                self.record(state)
                self.shows("watch", "--once")

    def test_status(self):
        self.record("paused")
        self.shows("status")
        self.shows("status", "--table")

    def test_show(self):
        claim = self.record("paused")
        self.shows("show", claim.task)

    def test_claim_and_start(self):
        claim = self.record("paused")
        self.shows("claim", "--worker", "w2", claim.task)
        self.shows("start", "--worker", "w2", claim.task)


class SubmitTest(test_submitting.SubmittingTest):
    def test_submit(self):
        claim = self.start()
        self.write(dataclasses.replace(claim, state="submitted", pr=1), revise=Revision(
            id="rv-0000000a", reason=REASON, answered=False,
            requested_at=datetime.now(timezone.utc).replace(microsecond=0)))
        _, out, err = self.submit()
        self.assertIn(SHOWN, out + err)
        self.assertNotIn("\x1b]0;title", err)


if __name__ == "__main__":
    unittest.main()
