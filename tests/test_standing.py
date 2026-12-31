"""A repo's standing orders, as `workq claim` and `workq show` print them."""
import json
import sys
import unittest
from unittest import mock

from tests import test_choosing
from tests.repos import link_program
from workq import claims, standing

TASK_ID = "wq-0000000a"


class StandingOrdersTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", f"#!{sys.executable} -IS\nprint('[]')\n")
        self.tasks(f"- [ ] One. <!-- workq:{TASK_ID} -->")

    def orders(self, text):
        self.push("trunk", standing.PATH, text)

    def claim(self):
        code, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual(code, 0, err)
        return json.loads(out), err  # standard output is still only the record

    def show(self):
        code, out, err = self.workq("show", TASK_ID)
        self.assertEqual(code, 0, err)
        return out, err

    def test_claim_and_show_print_them_after_the_task(self):
        self.orders("Run the tests.\n")
        record, err = self.claim()
        self.assertEqual(record["task"], TASK_ID)
        self.assertIn("Run the tests.", err)
        self.assertIn("cannot overrule", err)
        out, _ = self.show()
        self.assertLess(out.index("One."), out.index("Run the tests."))
        # A claim that is already held shows them again.
        self.assertIn("Run the tests.", self.claim()[1])

    def test_without_the_file_nothing_changes(self):
        _, err = self.claim()
        self.assertNotIn("standing orders", err)
        out, err = self.show()
        self.assertNotIn("standing orders", out + err)

    def test_links_and_paths_that_lead_nowhere_give_a_warning(self):
        self.push("trunk", "docs/TESTS.md", "x\n")
        self.orders("See `docs/TESTS.md`, `docs/GONE.md`, and missing/ too.\n"
                    "[here](../../docs/TESTS.md#top) [there](nowhere.md) [out](../../../x)\n"
                    "[web](https://example.invalid/a.md), and/or https://example.invalid/b.md,\n"
                    "`sprint/next`, `workq/<task>/<attempt>` and e.g. this.\n")
        _, err = self.claim()
        warned = sorted(line.split(" names ")[1] for line in err.splitlines() if " names " in line)
        self.assertEqual(warned, [
            "../../../x, which leads out of the repo",
            "docs/GONE.md, which is not in the repo on trunk",
            "missing/, which is not in the repo on trunk",
            "nowhere.md, which is not in the repo on trunk"])
        self.assertIn("docs/GONE.md", self.show()[1])

    def test_they_are_printed_safely(self):
        self.orders("a\x1b[31mred\u202e\n")
        _, err = self.claim()
        for text in (err, self.show()[0]):
            self.assertIn("a [31mred ", text)
            self.assertNotIn("\x1b", text)
            self.assertNotIn("\u202e", text)

    def test_a_long_text_is_cut_and_says_where_the_rest_is(self):
        self.orders("".join(f"Rule {n}.\n" for n in range(1, 41)))
        self.assertNotIn("cut after", self.claim()[1])
        self.orders("".join(f"Rule {n}.\n" for n in range(1, 43)))
        _, err = self.claim()
        for text in (err, self.show()[0]):
            self.assertIn("Rule 40.", text)
            self.assertNotIn("Rule 41.", text)
            self.assertIn(f"cut after 40 of 42 lines; the rest is in {standing.PATH} on trunk",
                          text)

    def test_a_file_that_cannot_be_read_does_not_stop_the_claim(self):
        with mock.patch.object(standing, "load", side_effect=claims.GitError("boom")):
            record, err = self.claim()
        self.assertEqual(record["state"], "claimed")
        self.assertIn("cannot read the standing orders", err)


if __name__ == "__main__":
    unittest.main()
