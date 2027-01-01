"""Tasks that ask for a minimum version of workq: reading the line, claiming, showing, publishing."""
import json
import unittest
from unittest import mock

from tests import (test_choosing, test_merge, test_proposing, test_publishing, test_review,
                   test_showing, test_status)
from tests.repos import git
from workq import floors, versioning
from workq.choosing import claim_task
from workq.claims import Claim
from workq.tasks import add_id, check_box, parse_tasks

ID = "wq-0000000a"
NEWER = "- [ ] (newer) Use the new command.\n  Workq: 0.10.0 or later"
NEWER_TEXT = "(newer) Use the new command. Workq: 0.10.0 or later"
TAGGED = f"{NEWER} <!-- workq:{ID} -->"
OLD, NEW = "0.9.0+abcdef1", "0.10.0+abcdef1"


class ReadingTest(unittest.TestCase):
    def read(self, source):
        [task] = parse_tasks(source)
        return task

    def test_where_the_line_can_be(self):
        for source, minimum in (
                ("- [ ] A.", None),
                ("- [ ] A.\n  Workq: 0.5.0 or later", "0.5.0"),
                ("- [ ] A.\r\n  Workq:  1  or  later \r\n", "1"),
                ("- [ ] A.\nWorkq: 0.5.0 or later", "0.5.0"),
                ("- [ ] A.\n\n  Workq: 0.5 or later\n  Needs: b", "0.5"),
                (f"- [ ] A.\n  Workq: 0.5.0 or later <!-- workq:{ID} -->", "0.5.0"),
                ("- [ ] A.\n  - [ ] Step.\n    Workq: 0.5.0 or later", "0.5.0"),
                ("- [ ] A.\n  Workq: 0.10.0 or later\n  - [ ] Step.\n    Workq: 0.9.0 or later",
                 "0.10.0"),
                ("- [ ] A.\n  - Workq: 0.5.0 or later", None),
                ("- [ ] A.\n  workq: 0.5.0 or later", None),
                ("- [ ] A.\n  `Workq: 0.5.0 or later`", None),
                ("- [ ] A.\n\n  ```\n  Workq: 0.5.0 or later\n  ```", None),
                ("- [ ] A. <!-- not yet:\n  Workq: 0.5.0 or later -->", None)):
            with self.subTest(source):
                task = self.read(source)
                self.assertEqual((floors.minimum(task), floors.unreadable(task)), (minimum, []))

    def test_a_line_beside_needs_leaves_the_needs_alone(self):
        task = self.read("- [ ] A.\n  Needs: b, c\n  Workq: 0.5.0 or later\n  Needs: d")
        self.assertEqual(task.needs, ("b", "c", "d"))

    def test_a_line_that_cannot_be_read_is_named(self):
        for text in ("", "0.5.0", "soon", "v0.5.0 or later", "0.5.0 or later.", "0..5 or later",
                     "0.5.0rc1 or later", "0.5.0 or", "1" * 5000 + " or later"):
            with self.subTest(text[:20]):
                task = self.read(f"- [ ] A.\n  More.\n  Workq: {text}\n")
                [(line, message)] = floors.unreadable(task)
                self.assertEqual((line, floors.minimum(task)), (3, None))
                self.assertIn(f'"{f"Workq: {text}".strip()}"', message)
                self.assertIn(floors.FORM, message)

    def test_a_line_on_a_box_line_is_named(self):
        for source, lines in (("- [ ] Workq: 0.5.0 or later", [1]),
                              ("- [ ] (a) Workq: soon", [1]),
                              ("- [ ] A. Workq: 0.5.0 or later", [1]),
                              ("- [ ] A.\n  - [ ] B. Workq: 0.5.0", [2]),
                              ("- [ ] A.\n  More Workq: 0.5.0", []),
                              ("- [ ] Explain Workq: the tool.", []),
                              ("- [ ] Add `Workq: 0.5.0 or later`.", []),
                              ("- [ ] A. <!-- Workq: 0.5.0 -->", [])):
            with self.subTest(source):
                task = self.read(source)
                self.assertEqual([line for line, _ in floors.misplaced(task)], lines)
                self.assertIsNone(floors.minimum(task))

    def test_finishing_the_task_keeps_the_line(self):
        source = f"## Work\n\n{NEWER}\n"
        edited = check_box(add_id(source, ID, ["Work"], NEWER_TEXT), ID, ["Work"], NEWER_TEXT)
        self.assertIn(f"or later <!-- workq:{ID} -->", edited)
        self.assertEqual(floors.minimum(self.read(edited)), "0.10.0")


class ComparingTest(unittest.TestCase):
    def test_versions_are_compared_as_numbers(self):
        for floor, label, allowed in (
                ("0.9.0", "0.10.0", True), ("0.10.0", "0.9.0", False),
                ("0.5.0", "0.5.0", True), ("0.5", "0.5.0", True), ("0.5.0", "0.5", True),
                ("0.5.1", "0.5", False), ("0.5.0", "1", True),
                ("0.5.0", "0.5.0+abcdef1.dirty", True), ("0.5.0", "0.4.0+9999999", False),
                ("0.5.0", "0.5.0+unknown", True), ("0.5.0", None, False),
                ("0.5.0", "0.5.0rc1+abcdef1", False), (None, None, True)):
            with self.subTest(floor=floor, label=label):
                self.assertIs(floors.allows(floor, label), allowed)

    def test_only_a_version_of_this_attempt_counts(self):
        def warn(version, attempt="at-1", state="claimed"):
            claim = mock.Mock(spec=Claim, worker="bob", state=state, attempt="at-1",
                              worker_version=version, version_attempt=attempt)
            return floors.warning("0.10.0", claim)
        self.assertIsNone(warn(NEW))
        self.assertIsNone(warn(OLD, state="released"))
        self.assertIn("reports 0.9.0", warn(OLD))
        for unknown in (warn(None, None), warn(NEW, "at-2"), warn("nonsense"), warn(7)):
            self.assertIn("does not say which version", unknown)

    def test_the_command_that_updates_each_kind_of_copy(self):
        cases = ((None, None, "uv tool install --reinstall git+https://github.com/scottvr/workq"),
                 (("https://example.invalid/w", "abcdef1"), "pip",
                  "pip install --force-reinstall git+https://example.invalid/w"))
        for direct, installer, command in cases:
            with (mock.patch.object(versioning, "_package_dir") as place,
                  mock.patch.object(versioning, "_direct_url", return_value=direct),
                  mock.patch.object(versioning, "_installer", return_value=installer)):
                place.return_value.parent.__truediv__.return_value.exists.return_value = False
                self.assertEqual(versioning.update_command(), command)
        with mock.patch.object(versioning, "_package_dir") as place:
            place.return_value.parent.__truediv__.return_value.exists.return_value = True
            self.assertEqual(versioning.update_command(), "git pull")


class ClaimingTest(test_choosing.ChoosingTest):
    def claim(self, *args, version=OLD, command="claim"):
        with mock.patch.object(versioning, "current_version", return_value=version):
            return self.workq(command, "--worker", "alice", *args)

    def test_an_older_copy_passes_over_it_and_a_newer_one_takes_it(self):
        self.tasks(NEWER, "- [ ] Any version.")
        code, out, err = self.claim()
        self.assertEqual((code, json.loads(out)["text"]), (0, "Any version."), err)
        code, out, err = self.claim()  # it holds that one, so a second worker asks
        refused, claim = claim_task(self.repo, "carol", worker_version=OLD)
        self.assertIsNone(claim)
        self.assertEqual(refused.too_old, {3})
        _, claim = claim_task(self.repo, "carol", worker_version=NEW)
        self.assertEqual(claim.text, NEWER_TEXT)

    def test_a_named_one_is_refused_with_the_version_and_how_to_update(self):
        self.tasks(NEWER, "- [ ] Any version.")
        before = self.tip()
        for command in ("claim", "start"):
            with (self.subTest(command),
                  mock.patch.object(versioning, "update_command", return_value="do update")):
                code, out, err = self.claim("newer", command=command)
                self.assertEqual((code, out), (3, ""))
                self.assertIn("it needs workq 0.10.0 or later, and this is 0.9.0; update with "
                              "`do update`", err)
        self.assertEqual(self.tip(), before)

    def test_waiting_for_a_named_one_stops_at_once(self):
        self.tasks(NEWER)
        with mock.patch("workq.waiting.time.sleep", side_effect=AssertionError):
            code, _, err = self.claim("newer", "--wait", "5")
        self.assertEqual(code, 3)
        self.assertIn("needs workq 0.10.0", err)

    def test_without_a_given_version_this_copy_s_own_counts(self):
        self.tasks("- [ ] Far off.\n  Workq: 999999 or later")
        found, claim = claim_task(self.repo, "alice")
        self.assertIsNone(claim)
        self.assertEqual(found.too_old, {3})

    def test_a_worker_resumes_what_it_holds(self):
        self.tasks(NEWER)
        held = self.hold(NEWER_TEXT, worker="alice")
        for args in ((), ("newer",)):
            code, out, err = self.claim(*args)
            self.assertEqual((code, json.loads(out)["attempt"]), (0, held.attempt), err)

    def test_an_unreadable_line_stops_claims_of_that_task_only(self):
        self.tasks("- [ ] Bad.\n  Workq: soon", "- [ ] Fine.")
        found, claim = claim_task(self.repo, "alice", task="Bad.", worker_version=NEW)
        self.assertIsNone(claim)
        [problem] = found.problems
        self.assertIn('line 4: cannot read "Workq: soon"', problem)
        _, claim = claim_task(self.repo, "alice", worker_version=NEW)
        self.assertEqual(claim.text, "Fine.")


class StatusTest(test_status.StatusTest):
    def test_the_minimum_and_a_warning(self):
        self.tasks(NEWER, "- [ ] Any version.")
        self.assertIn("needs workq 0.10.0 or later", self.show())
        self.assertNotIn("warning", self.show())
        claim = self.hold(NEWER_TEXT)
        for label, text in ((None, "does not say which version"), (OLD, "reports 0.9.0")):
            claim = self.write(claim, worker_version=label,
                               version_attempt=label and claim.attempt)
            for args in ((), ("--table",)):
                with self.subTest(label=label, args=args):
                    code, out, err = self.workq("status", *args)
                    self.assertEqual((code, err), (0, ""))
                    self.assertIn("needs workq 0.10.0 or later", out)
                    self.assertIn("warning: the task asks for workq 0.10.0", out)
                    self.assertIn(text, out)
        entry, other = json.loads(self.workq("status", "--json")[1])["tasks"]
        self.assertEqual(entry["minimum_version"], "0.10.0")
        self.assertIn("reports 0.9.0", entry["version_warning"])
        self.assertEqual((other["minimum_version"], other["version_warning"]), (None, None))
        self.write(claim, worker_version=NEW)
        self.assertNotIn("warning", self.show())

    def test_an_expired_claim_gives_no_warning(self):
        self.tasks(NEWER)
        self.hold(NEWER_TEXT, expired=True)
        self.assertNotIn("warning", self.show())

    def test_it_says_why_a_line_does_not_work(self):
        self.tasks("- [ ] Bad.\n  Workq: soon", "- [ ] Misplaced. Workq: 0.5.0 or later")
        status = self.status()
        self.assertEqual([entry.state for entry in status.tasks], ["blocked", "available"])
        out = self.show()
        self.assertIn('line 4: cannot read "Workq: soon"', out)
        self.assertIn('line 6: its box line has "Workq:"', out)


class ShowTest(test_showing.ShowingTest):
    def test_the_minimum_and_a_warning(self):
        self.tasks(NEWER)
        claim = self.hold(NEWER_TEXT)
        _, out, _ = self.workq("show", claim.task)
        self.assertIn("needs workq 0.10.0 or later", out)
        self.assertIn("warning: the task asks for workq 0.10.0", out)
        self.write(claim, worker_version=NEW, version_attempt=claim.attempt)
        data = json.loads(self.workq("show", claim.task, "--json")[1])
        self.assertEqual((data["minimum_version"], data["version_warning"]), ("0.10.0", None))

    def test_a_finished_task(self):
        self.push("trunk", "COMPLETED.md", "## trunk\n\n"
                  + TAGGED.replace("[ ]", "[x]") + "\n")
        claim = self.hold(NEWER_TEXT, task=ID)
        self.write(claim, state="submitted", pr=1, worker_version=OLD,
                   version_attempt=claim.attempt)
        self.pulls((1, claim.branch, "merged"))
        _, out, _ = self.workq("show", ID)
        self.assertIn(f"{ID}: finished", out)
        self.assertIn("needs workq 0.10.0 or later", out)
        self.assertIn("reports 0.9.0", out)


class ReviewTest(test_review.ReviewTest):
    def test_an_older_or_unknown_worker_gives_a_warning(self):
        self.claim = self.start(text=NEWER_TEXT, box=TAGGED)
        self.make_pr(self.claim)
        code, out, _ = self.review()
        self.assertEqual(code, 0)
        self.assertIn("Warning: the task asks for workq 0.10.0 or later", out)
        self.write(self.queue.load().claims[self.claim.task], worker_version=NEW,
                   version_attempt=self.claim.attempt)
        self.assertNotIn("asks for workq", self.review()[1])


class MergeTest(test_merge.MergeTest):
    def start(self, **options):
        return super().start(text=NEWER_TEXT, box=TAGGED, **options)

    def merged(self, version):
        pull = self.ready()
        self.write(self.queue.load().claims[self.claim.task], worker_version=version,
                   version_attempt=self.claim.attempt)
        code, out, err = self.merge(1, pull["headRefOid"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.on_github()[0]["state"], "MERGED")
        return err

    def test_an_older_worker_gives_a_warning_and_the_merge_goes_through(self):
        self.assertIn("warning: the task asks for workq 0.10.0 or later, but the claim by bob "
                      "reports 0.9.0", self.merged(OLD))

    def test_a_new_enough_worker_gives_none(self):
        self.assertEqual(self.merged(NEW), "")


BAD = ("## Work\n\n- [ ] Bad.\n  More.\n  Workq: soon\n\n- [ ] Misplaced. Workq: 0.5.0 or later\n"
       "  - [ ] Workq: 0.5.0 or later\n")


class PublishTest(test_publishing.PublishTest):
    def test_lines_that_do_not_work_are_named_and_a_good_one_is_published(self):
        self.tasks("- [ ] Existing.")
        before = git(self.remote, "for-each-ref")
        code, out, err = self.publish(self.input(BAD))
        self.assertEqual((code, out), (1, ""))
        self.assertIn('line 5: cannot read "Workq: soon"', err)
        self.assertIn('line 7: its box line has "Workq:"', err)
        self.assertIn('line 8: its box line has "Workq:"', err)
        self.assertEqual(git(self.remote, "for-each-ref"), before)
        code, _, err = self.publish(self.input(f"## Work\n\n{NEWER}\n"))
        self.assertEqual((code, err), (0, ""))


class ProposeTest(test_proposing.ProposeTest):
    def test_lines_that_do_not_work_are_named(self):
        code, out, err = self.propose(self.input(BAD))
        self.assertEqual((code, out, self.issues()), (1, "", []))
        for number in (5, 7, 8):
            self.assertIn(f"line {number}: ", err)


def load_tests(loader, tests, pattern):
    """Leave out the tests that these classes inherit, which run in their own modules."""
    suite = unittest.TestSuite()
    for case in (ReadingTest, ComparingTest, ClaimingTest, StatusTest, ShowTest, ReviewTest,
                 MergeTest, PublishTest, ProposeTest):
        suite.addTests(case(name) for name in vars(case) if name.startswith("test_"))
    return suite


if __name__ == "__main__":
    unittest.main()
