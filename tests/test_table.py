"""Tables: their widths, and where they are cut."""
import contextlib
import io
import os
import unittest
from unittest import mock

from workq.table import cut_text, display_width, format_table, print_table

HEADER = ("ID", "WORKER", "TASK")
LONG = "Read the format, with quoted fields and CRLF line endings. " * 5


class Terminal(io.StringIO):
    def isatty(self):
        return True


class TableTest(unittest.TestCase):
    def test_columns_line_up_and_nothing_is_cut_without_a_limit(self):
        self.assertEqual(format_table(HEADER, [("wq-1", "bob", LONG), (23, "-", "Short.")]), [
            "ID    WORKER  TASK",
            f"wq-1  bob     {LONG}".rstrip(),
            "23    -       Short."])

    def test_only_the_long_texts_are_cut_while_that_is_enough(self):
        lines = format_table(HEADER, [("wq-1", "bob", LONG), ("wq-2", "-", "Short.")], 40,
                             cut=("TASK",))
        self.assertEqual(lines, ["ID    WORKER  TASK", "wq-1  bob     Read the format, with q...",
                                 "wq-2  -       Short."])

    def test_no_row_is_wider_than_the_terminal(self):
        rows = [("wq-1", "a-worker-with-a-long-name", LONG), ("wq-2", "\u6f22" * 30, "\u5b57" * 50)]
        for limit in range(1, 120):
            for cut in ((), ("TASK",)):
                for line in format_table(HEADER, rows, limit, cut):
                    self.assertLessEqual(display_width(line), limit)
        self.assertIn("wq-1  ", format_table(HEADER, rows, 40, ("TASK",))[1])

    def test_wide_and_combining_characters_keep_the_columns_in_line(self):
        rows = [("1", "\u6f22\u5b57", "x"), ("2", "e\u0301e\u0301", "x"), ("3", "\uff21b", "x")]
        for line in format_table(HEADER, rows)[1:]:
            self.assertEqual(display_width(line[:line.index("x")]), 12)

    def test_a_wide_character_is_not_cut_in_half(self):
        self.assertEqual(cut_text("\u6f22\u5b57\u6f22\u5b57", 8), "\u6f22\u5b57\u6f22\u5b57")
        self.assertEqual(cut_text("\u6f22\u5b57\u6f22\u5b57", 7), "\u6f22\u5b57...")
        self.assertEqual(cut_text("\u6f22\u5b57\u6f22\u5b57", 6), "\u6f22...")

    def test_control_characters_cannot_break_a_row(self):
        self.assertEqual(format_table(("A", "B"), [("x\ny\x1b[2J", "z")])[1], "x y\\x1b[2J  z")

    def test_only_a_terminal_limits_the_width(self):
        for out, cut in ((Terminal(), True), (io.StringIO(), False)):
            with (self.subTest(cut), mock.patch.dict(os.environ, {"COLUMNS": "50"}),
                  contextlib.redirect_stdout(out)):
                print_table(HEADER, [("wq-1", "bob", LONG)], cut=("TASK",))
            row = out.getvalue().splitlines()[1]
            self.assertEqual(len(row) == 50 and row.endswith("..."), cut)
            self.assertEqual(LONG.rstrip() in row, not cut)


if __name__ == "__main__":
    unittest.main()
