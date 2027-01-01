"""The "Takeover:" line, which keeps a task from being offered until a date."""
import json
import unittest
from datetime import datetime, timezone

from tests import test_taking_over
from workq import pins, publishing
from workq.tasks import parse_tasks


def task(*lines):
    [found] = parse_tasks("- [ ] Do it.\n" + "".join(f"  {line}\n" for line in lines))
    return found


class PinLineTest(unittest.TestCase):
    def test_the_latest_date_counts_from_the_start_of_the_day(self):
        self.assertEqual(pins.not_before(task()), (False, None))
        found = task("Takeover: not before 2027-01-20", "Takeover: not before 2027-02-01 <!-- x -->",
                     "- [ ] A step.", "  Takeover: not before 2027-01-25")
        self.assertEqual(pins.not_before(found),
                         (True, datetime(2027, 2, 1, tzinfo=timezone.utc)))
        self.assertEqual(pins.unreadable(found), [])

    def test_what_cannot_be_read_keeps_it_from_being_offered(self):
        for text in ("never", "not before Friday", "not before 2027-02-30", "not before", ""):
            with self.subTest(text):
                found = task(f"Takeover: {text}", "Takeover: not before 2027-01-20")
                self.assertEqual(pins.not_before(found), (True, None))
                [(line, message)] = pins.unreadable(found)
                self.assertEqual(line, 2)
                self.assertIn(pins.FORM, message)

    def test_code_comments_and_prose_do_not_count(self):
        found = task("`Takeover: never`", "<!-- Takeover: never -->", "- Takeover: never",
                     "The Takeover: never line.")
        self.assertEqual((pins.not_before(found), pins.misplaced(found)), ((False, None), []))
        [on_box] = parse_tasks("- [ ] Do it. Takeover: not before 2027-01-20\n")
        self.assertEqual([line for line, _ in pins.misplaced(on_box)], [1])

    def test_publish_refuses_a_line_that_cannot_be_read(self):
        _, errors = publishing._incoming("## Work\n\n- [ ] Do it.\n  Takeover: never\n", None)
        self.assertIn('line 4: cannot read "Takeover: never"', "\n".join(errors))


class PinnedOfferTest(test_taking_over.TakingOver):
    def pin(self, line):
        record = self.record()
        self.tasks(f"- [ ] Parse. <!-- workq:{record.task} -->\n  {line}")

    def test_it_is_not_offered_before_the_date(self):
        self.offered()
        self.pin("Takeover: not before 9999-01-01")
        code, _, err = self.claim(self.old.task)
        self.assertEqual(code, 3, err)
        self.assertNotIn("on offer", self.workq("status")[1])
        self.assertNotIn("on offer", self.workq("watch", "--once")[1])

    def test_it_is_offered_from_the_date_if_that_is_later(self):
        self.offered()
        self.pin("Takeover: not before 2021-03-04")
        [entry] = json.loads(self.workq("status", "--json")[1])["tasks"]
        self.assertEqual(entry["on_offer_since"], "2021-03-04T00:00:00Z")
        self.assertEqual(self.claim(self.old.task)[0], 0)

    def test_a_line_that_cannot_be_read_is_reported_and_a_lead_can_still_hand_over(self):
        self.offered()
        self.pin("Takeover: never")
        self.assertEqual(self.claim(self.old.task)[0], 3)
        self.assertIn('cannot read "Takeover: never"', self.workq("status")[1])
        code, _, err = self.workq("handover", "7", "--reason", "Away.", "--for", "carla")
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
