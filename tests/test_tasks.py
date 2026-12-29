import textwrap
import unittest

from workq.tasks import Task, parse_tasks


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

    def test_nested_box_is_its_own_task(self):
        source = """\
            - [ ] outer
              - [x] inner
                detail

              more outer
            - group
              - [ ] in a plain bullet
            """
        self.assertEqual(texts(source), ["outer more outer", "inner detail", "in a plain bullet"])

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


if __name__ == "__main__":
    unittest.main()
