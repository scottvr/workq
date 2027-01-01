"""Print rows in columns that line up, cut to the width of a terminal and whole anywhere else."""
import shutil
import sys
import unicodedata

from workq.visibility import visible

_GAP = "  "
_MARK = "..."
_READABLE = 10  # columns that are cut first keep this much, as long as the others can give way


def print_table(header, rows, cut=()):
    """Print `rows` under `header`. `cut` names the columns with long texts, to be cut first."""
    for line in format_table(header, rows, terminal_width(), cut):
        print(line)


def terminal_width():
    """Return how many columns the terminal has, or None if the output goes elsewhere."""
    return shutil.get_terminal_size().columns if sys.stdout.isatty() else None


def format_table(header, rows, limit=None, cut=()):
    """Return the lines of a table, none wider than `limit`. Without one nothing is cut."""
    table = [[_one_line(cell) for cell in row] for row in (header, *rows)]
    widths = [max(map(display_width, column)) for column in zip(*table)]
    if limit is not None:
        first = [index for index, name in enumerate(header) if name in cut]
        _narrow(widths, first, limit - len(_GAP) * (len(widths) - 1))
    lines = [_GAP.join(map(_fit, row, widths)).rstrip() for row in table]
    # Not even one column each may be left for the cells of a very narrow terminal.
    return lines if limit is None else [cut_text(line, limit) for line in lines]


def display_width(text):
    """Return how many columns a terminal needs for `text`."""
    return sum(map(_char_width, text))


def cut_text(text, limit):
    """Return `text`, shortened and marked as such if it needs more than `limit` columns."""
    if display_width(text) <= limit:
        return text
    mark = _MARK[:limit]
    room, kept = limit - len(mark), []
    for char in text:
        room -= _char_width(char)
        if room < 0:
            break
        kept.append(char)
    return "".join(kept) + mark


def _narrow(widths, first, room):
    """Narrow the widest columns, beginning with those in `first`, until all fit in `room`."""
    for indexes, least in ((first, _READABLE), (range(len(widths)), 1)):
        while indexes and sum(widths) > room:
            widest = max(indexes, key=widths.__getitem__)
            if widths[widest] <= least:
                break
            widths[widest] -= 1


def _fit(cell, width):
    cell = cut_text(cell, width)
    return cell + " " * (width - display_width(cell))


def _one_line(cell):
    """Put a cell on one line, with control characters written out."""
    return visible(" ".join(str(cell).splitlines()).replace("\t", " "))


def _char_width(char):
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):  # drawn on or between other characters
        return 0
    return 2 if unicodedata.east_asian_width(char) in "WF" else 1
