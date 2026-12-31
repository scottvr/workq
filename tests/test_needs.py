"""Tasks that wait for others: reading what they need, and claiming and showing them."""
import json
import unittest
from unittest import mock

from tests import test_choosing, test_status
from workq import choosing
from workq.choosing import claim_task
from workq.needs import labels, misplaced_needs
from workq.tasks import add_id, check_box, insert_follow_up, parse_tasks

READER = "- [ ] (reader) Read the CSV format."
FIXTURES = "- [ ] (fixtures) Add sample files."
IMPORT = "- [ ] Add the import command.\n  Needs: reader, fixtures"
IMPORT_TEXT = "Add the import command. Needs: reader, fixtures"
ID = "wq-0000000a"


def done(box, task_id=None):
    return box.replace("[ ]", "[x]", 1) + (f" <!-- workq:{task_id} -->" if task_id else "")


class ReadingTest(unittest.TestCase):
    def needs(self, source):
        [task] = parse_tasks(source)
        return task.needs

    def test_the_example(self):
        reader, fixtures, command = parse_tasks("\n\n".join([READER, FIXTURES, IMPORT]))
        self.assertEqual([task.name for task in (reader, fixtures, command)],
                         ["reader", "fixtures", None])
        self.assertEqual([reader.needs, fixtures.needs, command.needs],
                         [(), (), ("reader", "fixtures")])
        self.assertEqual((reader.text, command.text),
                         ("(reader) Read the CSV format.", IMPORT_TEXT))

    def test_where_a_name_can_be(self):
        for text, name in (("(a-B-9) Do.", "a-B-9"), ("Do (a).", None), ("(a b) Do.", None),
                           ("(a_b) Do.", None), ("() Do.", None), ("`(a)` Do.", None),
                           ("[a](b) Do.", None)):
            with self.subTest(text):
                [task] = parse_tasks(f"- [ ] {text}")
                self.assertEqual(task.name, name)

    def test_where_needs_can_be(self):
        cases = [
            ("- [ ] A.\n  Needs: b", ("b",)),
            ("- [ ] A.\r\n  Needs: b,c\r\n", ("b", "c")),
            ("- [ ] A.\nNeeds: b", ("b",)),
            ("- [ ] A.\n\n  Needs:  b , wq-0000000a \n  More.\n  Needs: c, b",
             ("b", "wq-0000000a", "c")),
            (f"- [ ] A.\n  Needs: b <!-- workq:{ID} -->", ("b",)),
            (f"- [ ] A.\n  Needs: b\n  <!-- workq:{ID} -->", ("b",)),
            ("- [ ] A `code\n  span` here.\n  Needs: b", ("b",)),
            ("- [ ] A.\n  Needs:", ("",)),
            ("- [ ] A.\n  Needs: b, c d.", ("b", "c d.")),
            ("- [ ] Needs: b", ()),
            ("- [ ] A. Needs: b", ()),
            ("- [ ] A.\n  - Needs: b", ()),
            ("- [ ] A.\n  `Needs: b`", ()),
            ("- [ ] A.\n  needs: b", ()),
            ("- [ ] A.\n\n  ```\n  Needs: b\n  ```", ()),
            ("- [ ] A.\n\n      Needs: b", ()),
            ("- [ ] A.\n\n  <!--\n  Needs: b\n  -->", ()),
            ("- [ ] A. <!-- not yet:\n  Needs: b -->", ()),
            ("- [ ] A `code\n  Needs: b` here.", ()),
        ]
        for source, needs in cases:
            with self.subTest(source):
                self.assertEqual(self.needs(source), needs)

    def test_edits_keep_what_a_task_needs(self):
        source = f"## Work\n\n{IMPORT}\n"
        edited = add_id(source, ID, ["Work"], IMPORT_TEXT)
        edited = check_box(edited, ID, ["Work"], IMPORT_TEXT)
        edited = insert_follow_up(edited, ID, ["Work"], IMPORT_TEXT, "Go on.\nNeeds: reader")
        first, second = parse_tasks(edited)
        self.assertEqual((first.id, first.text, first.needs),
                         (ID, IMPORT_TEXT, ("reader", "fixtures")))
        self.assertEqual(second.needs, ("reader",))


class NeedsTest(test_choosing.ChoosingTest):
    def completed(self, *entries, branch="trunk"):
        self.push(branch, "COMPLETED.md", "## trunk\n\n" + "\n\n".join(entries) + "\n")

    def assert_blocked(self, eligible, refused):
        """Like assert_survey, for tasks that the maintainer must all be told about."""
        found = self.assert_survey(eligible, refused)
        self.assertEqual(len(found.problems), len(refused))
        self.assertEqual({task.line for task, _ in found.refused}, found.unclear)
        self.assertEqual(found.waiting, set())

    def assert_waiting(self, eligible, refused):
        found = self.assert_survey(eligible, refused)
        self.assertEqual(found.problems, [])
        self.assertEqual({task.line for task, _ in found.refused}, found.waiting)

    def test_the_example_at_each_stage(self):
        self.tasks(READER, FIXTURES, IMPORT)
        reader, fixtures = "(reader) Read the CSV format.", "(fixtures) Add sample files."
        self.assert_waiting([reader, fixtures],
                            {IMPORT_TEXT: "waits for reader (line 3), fixtures (line 5)"})
        with mock.patch.object(choosing.secrets, "choice",
                               side_effect=lambda seq: seq[-1]) as pick:
            _, claim = claim_task(self.repo, "alice")
        self.assertEqual([task.text for task in pick.call_args.args[0]], [reader, fixtures])
        self.assertEqual(claim.text, fixtures)

        # Its pull request is in review, which is not enough.
        self.write(claim, state="submitted", pr=1)
        found = self.assert_survey([reader], {fixtures: "PR 1", IMPORT_TEXT: "fixtures (line 5)"})
        self.assertEqual(found.problems, [])

        self.tasks(READER, done(FIXTURES, claim.task), IMPORT)
        self.assert_waiting([reader], {IMPORT_TEXT: "waits for reader (line 3)"})

        self.hold(reader)
        status, out, err = self.workq("claim", "--worker", "carol")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("waits for reader (line 3)", err)

        base = self.tasks(done(READER), done(FIXTURES, claim.task), IMPORT)
        self.assert_waiting([IMPORT_TEXT], {})
        _, claim = claim_task(self.repo, "carol")
        self.assertEqual((claim.text, claim.base), (IMPORT_TEXT, base))

    def test_a_needed_task_that_moved_to_completed(self):
        by_id = f"- [ ] By ID.\n  Needs: {ID}"
        self.completed(done(READER, ID), done(FIXTURES, "wq-0000000b"))
        self.tasks(IMPORT, by_id)
        self.assert_waiting([IMPORT_TEXT, f"By ID. Needs: {ID}"], {})

        # A task in TASKS.md that has the name again comes first. The ID still means the old one.
        self.tasks("- [ ] (reader) Read it faster.", IMPORT, by_id)
        self.assert_waiting(["(reader) Read it faster.", f"By ID. Needs: {ID}"],
                            {IMPORT_TEXT: "waits for reader (line 3)"})

    def test_completed_is_read_from_the_target_branch(self):
        self.config('{"target": "sprint/first"}')
        self.completed(done(READER, ID), done(FIXTURES, "wq-0000000b"))
        self.tasks(IMPORT, branch="sprint/first")
        self.assert_blocked([], {IMPORT_TEXT: "needs reader, which no task has"})
        self.completed(done(READER, ID), done(FIXTURES, "wq-0000000b"), branch="sprint/first")
        self.assert_waiting([IMPORT_TEXT], {})

    def test_a_rejected_pull_request_leaves_the_task_waiting(self):
        self.tasks(READER, "- [ ] Next.\n  Needs: reader")
        text = "(reader) Read the CSV format."
        claim = self.write(self.hold(text), state="submitted", pr=1)
        self.pulls((1, claim.branch, "closed"))
        self.assert_survey([], {text: "PR 1", "Next. Needs: reader": "waits for reader"})
        self.write(claim, state="released", reason="Too slow.")
        self.assert_waiting([text], {"Next. Needs: reader": "waits for reader"})

    def test_an_id_can_be_in_the_comment_or_only_in_the_record(self):
        self.tasks("- [ ] One. <!-- workq:wq-0000000b -->", "- [ ] Two.",
                   f"- [ ] Three.\n  Needs: wq-0000000b, {ID}")
        self.write(self.hold("Two.", task=ID), state="released", reason="Not now.")
        self.assert_waiting(["One.", "Two."], {
            f"Three. Needs: wq-0000000b, {ID}": f"wq-0000000b (line 3), {ID} (line 5)"})

    def test_a_name_that_no_task_has(self):
        self.tasks(READER, IMPORT, "- [ ] A.\n  Needs: Reader", f"- [ ] B.\n  Needs: {ID}",
                   "- [ ] Waits for A.\n  Needs: reader")
        found = self.assert_survey(["(reader) Read the CSV format."], {
            IMPORT_TEXT: "needs fixtures, which no task has",
            "A. Needs: Reader": "needs Reader, which no task has",
            f"B. Needs: {ID}": f"needs {ID}, which no task has",
            "Waits for A. Needs: reader": "waits for reader"})
        self.assertEqual(len(found.problems), 3)
        self.assertIn("line 5: it needs fixtures", found.problems[0])

    def test_a_list_that_cannot_be_read(self):
        self.tasks("- [x] (a) Done.", "- [ ] One.\n  Needs: a,", "- [ ] Two.\n  Needs: a and b",
                   "- [ ] Three.\n  Needs:")
        self.assert_blocked([], {
            "One. Needs: a,": "empty entry", "Two. Needs: a and b": "'a and b'",
            "Three. Needs:": "empty entry"})

    def test_a_shared_name(self):
        for boxes in (("- [ ] (a) One.", "- [ ] (a) Two."), ("- [x] (a) One.", "- [ ] (a) Two."),
                      ("- [x] (a) One.", "- [x] (a) Two.")):
            with self.subTest(boxes):
                self.tasks(*boxes, "- [ ] Next.\n  Needs: a")
                # The tasks with the name are not affected, and may only look as if they had one.
                self.assert_blocked([box[6:] for box in boxes if "[ ]" in box],
                                    {"Next. Needs: a": "several boxes: lines 3, 5"})

    def test_a_task_with_steps(self):
        self.tasks("- [x] (a) A.\n  - [ ] (b) Step.", "- [ ] C.\n  - [ ] Step.\n    Needs: a",
                   "- [ ] D.\n  Needs: b")
        found = self.survey()
        self.assertEqual({task.own_text: reason for task, reason in found.refused}, {
            "C.": "waits for a (line 3)", "D. Needs: b": "it needs b, which no task has"})
        self.tasks("- [x] (a) A.\n  - [x] Step.", "- [ ] C.\n  - [ ] Step.\n    Needs: a")
        self.assertEqual([task.own_text for task in self.survey().eligible], ["C."])

    def test_a_circle(self):
        self.tasks("- [ ] (a) A.\n  Needs: b", "- [ ] (b) B.\n  Needs: c",
                   "- [ ] (c) C.\n  Needs: a", "- [ ] (d) D.\n  Needs: d")
        circle = "need each other in a circle: lines 3, 6, 9"
        self.assert_blocked([], {"(a) A. Needs: b": circle, "(b) B. Needs: c": circle,
                                 "(c) C. Needs: a": circle, "(d) D. Needs: d": "needs itself"})

        # A finished task breaks the circle, and one that needs a task in it only waits.
        self.tasks("- [x] (a) A.\n  Needs: b", "- [ ] (b) B.\n  Needs: a",
                   "- [ ] (c) C.\n  Needs: b")
        self.assert_waiting(["(b) B. Needs: a"], {"(c) C. Needs: b": "waits for b"})
        self.tasks("- [ ] (a) A.\n  Needs: b", "- [ ] (b) B.\n  Needs: a",
                   "- [ ] (c) C.\n  Needs: b")
        found = self.survey()
        self.assertEqual((found.unclear, found.waiting), ({3, 6}, {9}))

    def test_a_running_claim_goes_on_whatever_happens_to_its_needs(self):
        text = "Next. Needs: a"
        self.tasks("- [x] (a) A.", "- [ ] Next.\n  Needs: a")
        _, claim = claim_task(self.repo, "alice")
        for boxes in (["- [ ] (a) A."], []):
            self.tasks(*boxes, "- [ ] Next.\n  Needs: a")
            found = self.survey()
            reasons = {task.text: reason for task, reason in found.refused}
            self.assertIn("claimed by alice", reasons[text])
            self.assertEqual(found.problems, [])
            _, held = claim_task(self.repo, "alice")
            self.assertEqual(held.attempt, claim.attempt)


class MisplacedNeedsTest(unittest.TestCase):
    def misplaced(self, source):
        tasks = parse_tasks(source)
        known = labels(tasks)
        return [misplaced_needs(task, known) for task in tasks]

    def test_a_needs_on_the_box_line_names_a_known_task(self):
        self.assertEqual(self.misplaced("- [ ] (reader) Read.\n\n- [ ] Add it. Needs: reader"),
                         [[], ["reader"]])
        self.assertEqual(self.misplaced(f"- [ ] (reader) Read.\n- [ ] Add it. Needs: reader, "
                                        f"wq-0000000a <!-- workq:{ID} -->"),
                         [[], ["reader", ID]])
        self.assertEqual(self.misplaced(f"- [ ] Build it. <!-- workq:{ID} -->\n\n"
                                        f"- [ ] Use it. Needs: {ID}"), [[], [ID]])

    def test_a_needs_on_the_box_line_naming_nothing_known_is_not_refused(self):
        self.assertEqual(self.misplaced("- [ ] Needs: nobody"), [[]])
        self.assertEqual(self.misplaced("- [ ] (a) A. Needs: nobody"), [[]])

    def test_a_needs_line_of_its_own_and_steps_are_not_refused(self):
        self.assertEqual(self.misplaced("- [ ] (reader) Read.\n\n- [ ] Add.\n  Needs: reader"),
                         [[], []])

    def test_code_and_comments_do_not_count(self):
        self.assertEqual(self.misplaced("- [ ] (reader) Read.\n\n- [ ] Says `Needs: reader`."),
                         [[], []])
        self.assertEqual(self.misplaced("- [ ] (reader) Read.\n\n- [ ] Says <!-- Needs: reader -->."),
                         [[], []])

    def test_the_box_that_describes_this_problem_is_accepted(self):
        text = ("- [ ] (needs-on-box-line) Refuse a `Needs:` that would be ignored.\n"
                "  Why: a lead wrote `Needs: other` at the end of the box line.")
        self.assertEqual(self.misplaced(text), [[]])

    def test_a_comment_or_code_span_that_goes_on_to_the_next_line_counts(self):
        self.assertEqual(self.misplaced("- [ ] (reader) Read.\n\n- [ ] Add it. <!-- Needs: reader\n"
                                        "  old note --> Done."), [[], []])
        self.assertEqual(self.misplaced("- [ ] (reader) Read.\n\n- [ ] Add it. `Needs:\n"
                                        "  reader` here."), [[], []])
        self.assertEqual(self.misplaced("- [ ] (reader) Read.\n\n- [ ] Add it.\n"
                                        "  Needs: reader"), [[], []])

    def test_a_label_in_the_file_or_in_the_queue_counts(self):
        self.assertEqual(misplaced_needs(parse_tasks("- [ ] Add. Needs: other")[0], {"other"}),
                         ["other"])
        self.assertEqual(misplaced_needs(parse_tasks("- [ ] Add. Needs: other")[0], set()), [])


class WaitingStatusTest(test_status.StatusTest):
    def test_waiting_tasks_say_for_what(self):
        boxes = [f"- [ ] {name}.\n  Needs: a" for name in ("New", "Released", "Expired", "Running")]
        self.tasks("- [ ] (a) A.", *boxes, "- [ ] Wrong.\n  Needs: z")
        self.write(self.hold("Released. Needs: a"), state="released", reason="Not now.")
        self.hold("Expired. Needs: a", expired=True)
        self.hold("Running. Needs: a")
        status = self.status()
        self.assertEqual(self.states(status.tasks), {
            "(a) A.": "available", "New. Needs: a": "waiting", "Released. Needs: a": "waiting",
            "Expired. Needs: a": "waiting", "Running. Needs: a": "claimed",
            "Wrong. Needs: z": "blocked"})
        self.assertEqual(status.problems, ["line 17: it needs z, which no task has"])
        out = self.show()
        self.assertIn("waiting: New. Needs: a (line 5, no ID yet)\n  waits for a (line 3)\n", out)
        self.assertIn("for the maintainer to settle:\n  line 17: it needs z", out)
        _, out, _ = self.workq("status", "--json")
        new = json.loads(out)["tasks"][1]
        self.assertEqual((new["state"], new["reason"]), ("waiting", "waits for a (line 3)"))

    def test_a_finished_box_with_a_needs_on_its_line_is_not_reported(self):
        self.tasks("- [ ] (a) A.", "- [x] Finished. Needs: a")
        self.assertEqual(self.status().problems, [])

    def test_a_needs_on_the_box_line_is_reported_in_status(self):
        self.tasks("- [ ] (a) A.", "- [ ] B. Needs: a", "- [ ] C. Needs: nobody.")
        status = self.status()
        self.assertEqual(status.problems, [
            'line 5: its box line has "Needs: a", which is ignored there; put "Needs:" on a line '
            'of its own'])
        self.assertEqual(self.states(status.tasks), {
            "(a) A.": "available", "B. Needs: a": "available", "C. Needs: nobody.": "available"})


if __name__ == "__main__":
    unittest.main()
