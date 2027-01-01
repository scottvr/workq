"""The task template, in `workq publish` and `workq propose`."""
import unittest

from tests import test_choosing, test_proposing, test_publishing
from tests.repos import git, link_program
from workq import templates

TEMPLATE = """- [ ] <!-- the outcome -->
  Why: <!-- what is wrong now -->
  Not part of this: <!-- optional: leave alone -->
  Done when: <!-- what can be checked -->
"""
GOOD = "## Work\n\n- [ ] Good.\n  Why: because.\n  Done when:\n  - [ ] It works.\n"


class TemplatePublishTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", test_publishing.FAKE_GH)
        self.save_pulls([])

    save_pulls = test_publishing.PublishTest.save_pulls
    github = test_publishing.PublishTest.github
    input = test_publishing.PublishTest.input
    publish = test_publishing.PublishTest.publish

    def template(self, text=TEMPLATE):
        self.push("trunk", templates.TEMPLATE_PATH, text)

    def refused(self, text, *messages):
        before = git(self.remote, "for-each-ref")
        code, out, err = self.publish(self.input(text))
        self.assertEqual((code, out), (1, ""))
        for message in messages:
            self.assertIn(message, err)
        self.assertEqual(git(self.remote, "for-each-ref"), before)
        self.assertEqual(self.github()["pulls"], [])
        return err

    def test_missing_empty_and_hinted_lines_are_named_for_every_box(self):
        self.tasks("- [ ] Existing.")
        self.template()
        err = self.refused(
            "## Work\n\n- [ ] One.\n  Why:\n  Done when: <!-- what can be checked --> Yes.\n\n"
            "- [ ] Two.\n  Why: because.\n  Not part of this: <!-- mine -->\n",
            "line 4: `Why:` has nothing after it",
            "line 5: `Done when:` still has the template's hint",
            "line 7: lacks the `Done when:` line",
            "line 9: `Not part of this:` has nothing after it")
        self.assertNotIn("lacks the `Not part of this:`", err)

    def test_a_needs_line_is_not_what_follows_a_label(self):
        self.tasks("- [ ] (other) Existing.")
        self.template()
        self.refused("## Work\n\n- [ ] One.\n  Why:\n  Needs: other\n  Done when: b.\n",
                     "line 4: `Why:` has nothing after it")
        code, _, err = self.publish(self.input(
            "## Work\n\n- [ ] Two.\n  Why: a.\n  Needs: other\n  Done when:\n  Needs: other\n"
            "  - [ ] It works.\n"))
        self.assertEqual((code, err), (0, ""))

    def test_a_workq_line_is_not_what_follows_a_label(self):
        self.tasks("- [ ] Existing.")
        self.template()
        self.refused("## Work\n\n- [ ] One.\n  Why: a.\n  Done when:\n  Workq: 0.5.0 or later\n",
                     "line 5: `Done when:` has nothing after it")

    def test_the_hint_of_the_box_itself_may_not_stay(self):
        self.tasks("- [ ] Existing.")
        self.template()
        self.refused("## Work\n\n- [ ] Do it <!-- the outcome -->\n  Why: a.\n  Done when: b.\n",
                     "line 3: the box still has the template's hint")

    def test_steps_and_an_omitted_optional_line_are_accepted(self):
        self.tasks("- [ ] Existing.")
        self.template()
        code, _, err = self.publish(self.input(GOOD))
        self.assertEqual((code, err), (0, ""))

    def test_a_label_in_code_or_a_comment_does_not_count(self):
        self.tasks("- [ ] Existing.")
        self.template()
        self.refused("## Work\n\n- [ ] One.\n  Why: see below.\n\n  ```\n  Done when: x\n  ```\n"
                     "  <!--\n  Done when: y\n  -->\n", "lacks the `Done when:` line")

    def test_a_label_after_the_last_step_is_refused(self):
        self.tasks("- [ ] Existing.")
        self.template()
        self.refused("## Work\n\n- [ ] One.\n  Why: because.\n  Done when:\n  - [ ] A step.\n"
                     "  Not part of this: this.\n",
                     "line 7: `Not part of this:` comes after a step; put it before the steps")

    def test_without_a_template_nothing_is_checked(self):
        self.tasks("- [ ] Existing.")
        code, _, err = self.publish(self.input("## Work\n\n- [ ] Bare.\n  Why:\n"))
        self.assertEqual((code, err), (0, ""))

    def test_a_template_that_is_not_one_box_is_an_error_that_says_why(self):
        self.tasks("- [ ] Existing.")
        for text, reason in (("Why:\n", "has no box"),
                             ("- [ ] A.\n\n- [ ] B.\n", "has 2 boxes"),
                             ("- [x] A.\n", "a checked one"),
                             ("# Form\n\n- [ ] A.\n", "text outside it")):
            with self.subTest(text=text):
                self.template(text)
                self.refused(GOOD, templates.TEMPLATE_PATH, reason)

    def test_form_prints_the_template_and_changes_nothing(self):
        self.tasks("- [ ] Existing.")
        self.template()
        before = git(self.remote, "for-each-ref")
        self.assertEqual(self.publish("--form"), (0, TEMPLATE, ""))
        self.assertEqual(git(self.remote, "for-each-ref"), before)
        self.assertEqual(self.github()["pulls"], [])

    def test_form_without_a_template_says_so(self):
        self.tasks("- [ ] Existing.")
        code, out, err = self.publish("--form")
        self.assertEqual((code, out), (1, ""))
        self.assertIn(templates.TEMPLATE_PATH, err)

    def test_a_template_leaves_published_claimed_and_submitted_tasks_alone(self):
        self.tasks("- [ ] Claimed.", "- [ ] Submitted.", "- [ ] Published.")
        path = self.input("## Work\n\n- [ ] In review.\n")
        self.assertEqual(self.publish(path)[0], 0)
        claimed = self.hold("Claimed.", worker="alice")
        self.write(self.hold("Submitted."), state="submitted", pr=12)
        records = self.tip()
        for text in (TEMPLATE, "- [ ] A.\n  New: <!-- changed -->\n"):
            self.template(text)
            code, out, _ = self.publish(path)
            self.assertEqual(code, 0)
            self.assertIn("already open", out)
            self.assertEqual(self.tip(), records)
        code, out, err = self.workq("status")
        self.assertEqual(code, 0, err)
        self.assertIn("submitted as PR 12", out)
        code, _, err = self.workq("renew", claimed.task, "--attempt", claimed.attempt)
        self.assertEqual(code, 0, err)


class TemplateProposeTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", test_proposing.FAKE_GH)
        self.tasks("- [ ] Existing.")
        self.save(issues=[])

    save = test_proposing.ProposeTest.save
    github = test_proposing.ProposeTest.github
    input = test_proposing.ProposeTest.input
    propose = test_proposing.ProposeTest.propose
    issues = test_proposing.ProposeTest.issues

    def test_propose_refuses_a_box_that_does_not_fill_in_the_template(self):
        self.push("trunk", templates.TEMPLATE_PATH, TEMPLATE)
        code, out, err = self.propose(self.input("## Work\n\n- [ ] One.\n  Why: because.\n"))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("line 3: lacks the `Done when:` line", err)
        self.assertEqual(self.issues(), [])


if __name__ == "__main__":
    unittest.main()
