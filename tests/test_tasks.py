import textwrap
import unittest
from dataclasses import replace
from pathlib import Path

from workq.tasks import EditRefused, Step, Task, add_id, check_box, insert_follow_up, parse_tasks

ID = "wq-3f9a1c2e"
COMMENT = f" <!-- workq:{ID} -->"


def parse(source):
    return parse_tasks(textwrap.dedent(source))


def texts(source):
    return [task.text for task in parse(source)]


class TasksTest(unittest.TestCase):
    def test_every_field_in_document_order(self):
        source = """\
            # Tasks

            - [ ] No section.

            ## Parser

            - [ ] Accept CRLF input.

            - [x] Keep empty fields. <!-- workq:wq-3f9a1c2e -->
            """
        self.assertEqual(parse(source), [
            Task([], "No section.", False, None, 3),
            Task(["Parser"], "Accept CRLF input.", False, None, 7),
            Task(["Parser"], "Keep empty fields.", True, "wq-3f9a1c2e", 9),
        ])

    def test_heading_path_follows_nesting(self):
        source = """\
            ## A
            - [ ] one
            #### Deep ##
            - [ ] two
            ### B  `c`
            - [ ] three

            Underlined
            ----------
            - [ ] four
            # New title
            - [ ] five
            """
        self.assertEqual([task.heading for task in parse(source)], [
            ["A"], ["A", "Deep"], ["A", "B `c`"], ["Underlined"], [],
        ])

    def test_wrapped_task_is_one_line_of_text(self):
        source = """\
            - [ ] Accept   CRLF
              input. LF and
            CRLF should match.
              <!-- workq:wq-3f9a1c2e -->

              More detail:
              - a plain bullet

            Not part of it.
            - [ ] Next
            """
        first, second = parse(source)
        self.assertEqual(first.text, "Accept CRLF input. LF and CRLF should match. "
                                     "More detail: - a plain bullet")
        self.assertEqual(first.id, "wq-3f9a1c2e")
        self.assertEqual((second.text, second.line), ("Next", 10))

    def test_id_comment_placement(self):
        for tail in (" <!-- workq:wq-3f9a1c2e -->", "\n  <!-- workq:wq-3f9a1c2e -->",
                     "\n<!-- workq:wq-3f9a1c2e -->", "\n\n  <!-- workq:wq-3f9a1c2e -->"):
            with self.subTest(tail=tail):
                self.assertEqual(parse_tasks("- [ ] Do it." + tail),
                                 [Task([], "Do it.", False, "wq-3f9a1c2e", 1)])

    def test_only_a_real_id_comment_is_an_id(self):
        source = """\
            - [ ] Write `<!-- workq:wq-3f9a1c2e -->` after the box

            - [ ] Show an example
              ```
              <!-- workq:wq-3f9a1c2e -->
              ```

            - [ ] Keep <!-- a note --> notes
            """
        tasks = parse(source)
        self.assertEqual([task.id for task in tasks], [None] * 3)
        self.assertEqual(tasks[0].text, "Write `<!-- workq:wq-3f9a1c2e -->` after the box")
        self.assertEqual(tasks[2].text, "Keep <!-- a note --> notes")

    def test_line_endings_do_not_matter(self):
        source = ("## A\n\n- [ ] one\n  wrapped <!-- workq:wq-3f9a1c2e -->\n\n"
                  "```\n- [ ] no\n```\n- [x] two\n")
        expected = [Task(["A"], "one wrapped", False, "wq-3f9a1c2e", 3),
                    Task(["A"], "two", True, None, 9)]
        self.assertEqual(parse_tasks(source), expected)
        self.assertEqual(parse_tasks(source.replace("\n", "\r\n")), expected)

    def test_only_line_endings_count_as_lines(self):
        self.assertEqual(parse_tasks("a\u2028b\fc\n- [ ] one")[0].line, 2)

    def test_duplicates_are_all_returned(self):
        tasks = parse("""\
            ## A
            - [ ] same
            - [ ] same
            """)
        self.assertEqual([(task.heading, task.text, task.line) for task in tasks],
                         [(["A"], "same", 2), (["A"], "same", 3)])

    def test_code_fences_hide_boxes_and_headings(self):
        source = """\
            ## Real
            ````markdown
            ## Parser
            - [ ] hidden
            ```
            - [ ] still hidden
            ````
            ~~~
            - [ ] hidden
            ~~~
            - [ ] shown
              ```
              - [ ] hidden in the task

              ```
            - [ ] also shown
            """
        tasks = parse(source)
        self.assertEqual([(task.heading, task.line) for task in tasks],
                         [(["Real"], 11), (["Real"], 16)])
        self.assertEqual(tasks[0].text, "shown ``` - [ ] hidden in the task ```")

    def test_html_comments_hide_boxes_and_headings(self):
        source = """\
            ## Real
            <!-- - [ ] hidden -->
            <!--
            ## Draft

            - [ ] hidden
            -->
            - [ ] shown
            """
        self.assertEqual(parse(source), [Task(["Real"], "shown", False, None, 8)])

    def test_mentioning_markup_does_not_hide_later_boxes(self):
        source = """\
            - [ ] Handle `<!--` and <!-- in input
            - [ ] Handle a stray ``` too
            - [ ] Last
            """
        self.assertEqual(len(parse(source)), 3)

    def test_a_fence_or_comment_ends_with_its_list_item(self):
        source = """\
            - [ ] one
              ```
            - [ ] two
              <!--
            - [ ] three
            """
        self.assertEqual([task.line for task in parse(source)], [1, 3, 5])

    def test_wrapped_text_may_start_with_a_number(self):
        source = """\
            - [ ] Support files from
              2026. Then
                  - [ ] this is still wrapped text
            """
        self.assertEqual(texts(source),
                         ["Support files from 2026. Then - [ ] this is still wrapped text"])

    def test_what_counts_as_a_box(self):
        source = """\
            * [ ] star
            + [X] plus
            1. [ ] number
            - [] no space
            - [ ]no gap
            - [y] other letter
            - [ ]

            [ ] no bullet

                - [ ] indented code
            > - [ ] quoted
            ---
            - [ ] after a quote
            """
        self.assertEqual([(task.text, task.checked) for task in parse(source)],
                         [("star", False), ("plus", True), ("number", False),
                          ("after a quote", False)])
        self.assertEqual(parse(source)[-1].heading, [])


EXAMPLE = """\
## Import

- [ ] Support CSV input. `import data.csv` gives the same records as the JSON fixture.
  - [ ] Read the format, with quoted fields and CRLF line endings.
  - [ ] Add the `import` command, using the reader.
  - [ ] Document the command.

- [ ] Speed up startup. `--help` answers in under 100 ms.
"""


class StepsTest(unittest.TestCase):
    def test_the_five_boxes_of_the_example_are_two_tasks(self):
        first, second = parse_tasks(EXAMPLE)
        steps = ["Read the format, with quoted fields and CRLF line endings.",
                 "Add the `import` command, using the reader.", "Document the command."]
        own = "Support CSV input. `import data.csv` gives the same records as the JSON fixture."
        self.assertEqual([(step.text, step.checked, step.line) for step in first.steps],
                         [(text, False, line) for line, text in enumerate(steps, start=4)])
        self.assertEqual(first.own_text, own)
        self.assertEqual(first.text, " - [ ] ".join([own, *steps]))
        self.assertEqual(second, Task(
            ["Import"], "Speed up startup. `--help` answers in under 100 ms.", False, None, 8))
        self.assertEqual(first.problems() + second.problems(), [])

    def test_the_documentation_has_the_example_and_its_text(self):
        docs = Path(__file__).parent.parent / "docs"
        for name in ("CLAIMS.md", "quickstart/README.md"):
            self.assertIn(EXAMPLE, (docs / name).read_text(encoding="utf-8"), name)
        self.assertIn(f"``{parse_tasks(EXAMPLE)[0].text}``",
                      (docs / "CLAIMS.md").read_text(encoding="utf-8"))

    def test_the_text_covers_steps_where_they_stand_but_not_their_state(self):
        source = """\
            - [ ] outer
              * [x] one
                detail

              more
              1. [ ] two
            """
        [task] = parse(source)
        self.assertEqual(task.text, "outer * [ ] one detail more 1. [ ] two")
        self.assertEqual(task.own_text, "outer more")
        self.assertEqual(task.steps, (Step("one detail", True), Step("two", False)))
        self.assertEqual(texts(source.replace("[x]", "[ ]")), [task.text])
        for old, new in (("one", "won"), ("two", "two\n              1. [ ] three"),
                         ("  1. [ ] two\n", "")):
            self.assertNotEqual(texts(source.replace(old, new)), [task.text])

    def test_what_is_nested(self):
        for source, expected in (
            ("- [ ] a\n  - [ ] b\n", [("a", ["b"])]),
            ("- [ ] a\n - [ ] b\n", [("a", []), ("b", [])]),
            ("- [ ] a\n     - [ ] b\n", [("a", ["b"])]),
            ("1. [ ] a\n   - [ ] b\n", [("a", ["b"])]),
            ("1. [ ] a\n  - [ ] b\n", [("a", []), ("b", [])]),
            ("- [ ] a\n\n  + [ ] b\n\n  + [ ] c\n", [("a", ["b", "c"])]),
            ("- [ ] a\n  [ ] b\n", [("a [ ] b", [])]),
            ("- a\n  - [ ] b\n  - [ ] c\n", [("b", []), ("c", [])]),
            ("## H\n- [ ] a\n", [("a", [])]),
            ("- [ ] a\n  - group\n    - [ ] b\n", [("a - group", ["b"])]),
            ("- [ ]\n  - [ ] b\n", [("b", [])]),  # an empty box is not one
        ):
            with self.subTest(source):
                tasks = parse_tasks(source)
                self.assertEqual([(task.own_text, [step.text for step in task.steps])
                                  for task in tasks], expected)
                self.assertEqual([task.problems() for task in tasks], [[]] * len(tasks))

    def test_a_task_can_have_any_number_of_steps(self):
        [task] = parse_tasks("- [ ] a\n" + "".join(f"  - [ ] {n}\n" for n in range(500)))
        self.assertEqual(len(task.steps), 500)

    def test_the_id_of_a_step_is_not_the_id_of_the_task(self):
        [task] = parse_tasks(f"- [ ] a\n  - [ ] b{COMMENT}\n")
        self.assertEqual((task.id, task.steps[0].id, task.text), (None, ID, "a - [ ] b"))
        for indent, on_step in (("", False), ("  ", False), ("    ", True)):
            for blank in ("", "\n") if indent else ("",):
                with self.subTest(indent=indent, blank=blank):
                    [task, after] = parse_tasks(
                        f"- [ ] a\n  - [ ] b\n{blank}{indent}{COMMENT.strip()}\n- [ ] c\n")
                    self.assertEqual((task.id, task.steps[0].id, task.text, after.text),
                                     (None, ID, "a - [ ] b", "c") if on_step else
                                     (ID, None, "a - [ ] b", "c"))

    def test_steps_the_maintainer_must_settle(self):
        for source, problem in (
            ("- [x] a\n  - [x] b\n  - [ ] c\n", "checked, but not its step on line 3"),
            (f"- [ ] a\n  - [ ] b{COMMENT}\n", "step on line 2 has an ID"),
            ("- [ ] a\n  - [ ] b\n    - [ ] c\n    - [ ] d\n",
             "box on lines 3, 4 is nested in a step"),
            ("- [ ] a\n      - [ ] b\n", "text on line 2 looks like a box"),
            ("- [ ] a\n\n      - [x] b\n", "text on line 3 looks like a box"),
            ("- [ ] a\n  - [ ] b\n        1. [ ] c\n", "text on line 3 looks like a box"),
        ):
            with self.subTest(source):
                [task] = parse_tasks(source)
                [found] = task.problems()
                self.assertIn(problem, found)

    def test_code_and_comments_in_a_task_may_show_boxes(self):
        for source in ("- [ ] a\n  ```\n      - [ ] b\n  ```\n",
                       "- [ ] a\n\n  <!--\n        - [ ] b\n  -->\n",
                       "- [ ] a\n\n      code [ ] b\n", "Text\n\n      - [ ] b\n- [ ] a\n"):
            with self.subTest(source):
                [task] = parse_tasks(source)
                self.assertEqual((task.steps, task.problems()), ((), []))


class EditTest(unittest.TestCase):
    """In each source, « marks where the edit under test should add something."""

    def assert_edit(self, edit, marked, added, text, *args):
        """The edit adds exactly `added` at the mark, whatever the line endings."""
        self.assertEqual(marked.count("«"), 1)
        for newline in ("\n", "\r\n", "\r"):
            with self.subTest(marked=marked, newline=newline):
                before = marked.replace("«", "").replace("\n", newline)
                after = marked.replace("«", added).replace("\n", newline)
                self.assertEqual(edit(before, ID, [], text, *args), after)

    def assert_refused(self, edit, source, text, *args):
        with self.assertRaises(EditRefused):
            edit(source, ID, [], text, *args)

    def test_check_changes_one_character(self):
        for before, after, text in (
            ("- [ ] a [ ] b\n\n- [ ] c", "- [x] a [ ] b\n\n- [ ] c", "a [ ] b"),
            ("\ufeff- [ ] a\n  wrapped  \n", "\ufeff- [x] a\n  wrapped  \n", "a wrapped"),
            ("- a\n\t- 1. [ ] b\n", "- a\n\t- 1. [x] b\n", "b"),
            ("- [ ] a\n  - [x] b\n", "- [x] a\n  - [x] b\n", "a - [ ] b"),
            (f"- [ ] reworded{COMMENT}\n", f"- [x] reworded{COMMENT}\n", "old words"),
        ):
            for newline in ("\n", "\r\n", "\r"):
                with self.subTest(before=before, newline=newline):
                    edited = check_box(before.replace("\n", newline), ID, [], text)
                    self.assertEqual(edited, after.replace("\n", newline))

    def test_a_box_is_not_checked_before_its_steps(self):
        for box in "[ ]", "[x]":
            with self.assertRaisesRegex(EditRefused, "unchecked steps: line 3, 'c'$"):
                check_box(f"- {box} a\n  - [x] b\n  - [ ] c\n", ID, [], "a - [ ] b - [ ] c")

    def test_a_step_cannot_be_edited_as_a_task(self):
        for edit, args in ((check_box, ()), (add_id, ()), (insert_follow_up, ("new",))):
            self.assert_refused(edit, "- [ ] a\n  - [ ] b\n", "b", *args)

    def test_id_goes_at_the_end_of_the_tasks_own_text(self):
        for marked, text in (
            ("- [ ] a«", "a"),
            ("- [ ] a«  \n\n- [ ] b\n", "a"),
            ("- [ ] a\n  wrapped\nlazily«\n\nNot part of it.\n", "a wrapped lazily"),
            ("- [ ] a\n\n  more:\n  - plain«\n\n- [ ] b\n", "a more: - plain"),
            ("- [ ] a«\n  - [ ] step\n", "a - [ ] step"),
            ("- [ ] a\n  - [ ] step\n\n  more«\n", "a - [ ] step more"),
            ("- outer\n  - [ ] a«\n\n  more\n", "a"),
        ):
            self.assert_edit(add_id, marked, COMMENT, text)

    def test_id_avoids_places_where_it_would_not_be_a_comment(self):
        for marked, text in (
            ("- [ ] a«\n  ```\n  code\n  ```\n", "a ``` code ```"),
            ("- [ ] a«\n\n      code\n", "a code"),
            ("- [ ] a\n  `code\n  span`«\n", "a `code span`"),
            ("- [ ] a«\n  <!-- one\n  two -->\n", "a <!-- one two -->"),
            ("- [ ] a«\n\n  ---\n", "a ---"),
            ("- [ ] a«\n\n  | b |\n  |---|\n", "a | b | |---|"),
            ("- [ ] a«\n  b\\\n  ---\n", "a b\\ ---"),
            ("- [ ] a«\n\n  [b]: https://example.com\n", "a [b]: https://example.com"),
        ):
            self.assert_edit(add_id, marked, COMMENT, text)

    def test_follow_up_goes_beneath_the_whole_task(self):
        for marked, added, text in (
            ("Text\n\n- [ ] a«", "\n\n- [ ] new", "a"),
            ("- [ ] a«\n", "\n\n- [ ] new", "a"),
            ("- [ ] a«\n\n- [ ] b\n", "\n\n- [ ] new", "a"),
            ("- [ ] a«\n- [ ] b\n", "\n\n- [ ] new\n", "a"),
            ("- [ ] a«\n## B\n", "\n\n- [ ] new\n", "a"),
            ("- [ ] a\n  wrapped\n\n  - [ ] step\n\n        code«\n\nText\n",
             "\n\n- [ ] new", "a wrapped - [ ] step code"),
            ("- [ ] a\n  - [ ] step«\n- [ ] b\n", "\n\n- [ ] new\n", "a - [ ] step"),
            ("- outer\n  * [ ] a«\n\n  more\n", "\n\n  * [ ] new", "a"),
            ("- 9. [ ] a«\n", "\n\n  10. [ ] new", "a"),
            ("- [ ] a\n  ```\n  code\n\n  ```«\n- [ ] b", "\n\n- [ ] new\n", "a ``` code ```"),
        ):
            self.assert_edit(insert_follow_up, marked, added, text, "new")

    def test_follow_up_may_have_several_lines(self):
        source = "- [ ] a\r\n"
        edited = insert_follow_up(source, ID, [], "a", "new\nwrapped\n\n- plain\n")
        self.assertEqual(edited, "- [ ] a\r\n\r\n- [ ] new\r\n  wrapped\r\n\r\n  - plain\r\n")

    def test_follow_up_must_be_one_untagged_task(self):
        for follow_up in ("", " \n", "new" + COMMENT, "new\n- [ ] another"):
            with self.subTest(follow_up=follow_up):
                self.assert_refused(insert_follow_up, "- [ ] a\n", "a", follow_up)

    def test_an_edit_needs_exactly_one_matching_task(self):
        edits = ((check_box, ()), (add_id, ()), (insert_follow_up, ("new",)))
        for edit, args in edits:
            for source in (
                "- [ ] other\n",
                "## Elsewhere\n- [ ] a\n",
                "```\n- [ ] a\n```\n",
                "- [ ] a\n- [x] a\n",
                "- [ ] a <!-- workq:wq-00000000 -->\n",  # another task with the same text
                f"- [ ] a\n- [ ] b{COMMENT}\n",
                f"- [ ] b{COMMENT}\n- [ ] c{COMMENT}\n",
            ):
                with self.subTest(edit=edit.__name__, source=source):
                    self.assert_refused(edit, source, "a", *args)
            with self.assertRaises(ValueError):
                edit("- [ ] a\n", "3f9a1c2e", [], "a", *args)

    def test_repeating_an_edit_changes_nothing(self):
        done = f"- [X] a{COMMENT}\n"
        self.assertEqual(check_box(done, ID, [], "a"), done)
        self.assertEqual(add_id(done, ID, [], "a"), done)

    def test_heading_and_text_read_the_same_after_all_three_edits(self):
        source = textwrap.dedent("""\
            # Tasks

            ## Parser

            - [ ] Accept CRLF
              input.

              - a plain bullet
              - [x] A step, with `code`.

            - [x] Tagged. <!-- workq:wq-00000000 -->

            ### Last
            1. [ ] The last task.""")
        for newline in ("\n", "\r\n"):
            original = parse_tasks(source.replace("\n", newline))
            for index, task in enumerate(original):
                with self.subTest(task=task.text, newline=newline):
                    key = (task.id or ID, tuple(task.heading), task.text)
                    edited = check_box(source.replace("\n", newline), *key)
                    edited = insert_follow_up(add_id(edited, *key), *key, "New.")
                    self.assertFalse(edited.endswith(newline))
                    after = [replace(task, line=0) for task in parse_tasks(edited)]
                    after.remove(Task(task.heading, "New.", False, None, 0))
                    expected = [replace(task, line=0) for task in original]
                    expected[index] = replace(expected[index], checked=True, id=key[0])
                    self.assertEqual(after, expected)


if __name__ == "__main__":
    unittest.main()
