"""Read tasks from the text of a TASKS.md.

A task is a list item that starts with a checkbox. Block structure follows CommonMark, so what
GitHub shows as a checkbox is a task, and a box in a code block or an HTML comment is not. Boxes
inside block quotes are not tasks either.

A task's text is the whole list item, including indented paragraphs and plain bullets beneath it.
A checkbox nested under another is a task of its own and is left out of the outer task's text.
"""
import re
from dataclasses import dataclass, field

_LINE_END = re.compile(r"\r\n|\n|\r")
_HEADING = re.compile(r"(#{1,6})(?:[ \t]+(.*))?$")
_CLOSING_HASHES = re.compile(r"(^|[ \t]+)#+[ \t]*$")
_UNDERLINE = re.compile(r"(=+|-+)[ \t]*$")
_RULE = re.compile(r"([-*_])[ \t]*(?:\1[ \t]*){2,}$")
_FENCE = re.compile(r"(`{3,})[^`]*$|(~{3,})")
_ITEM = re.compile(r"([-*+]|\d{1,9}[.)])( +|$)")
_BOX = re.compile(r"\[([ xX])\](?:\s+|$)")
_ID = re.compile(r"<!--\s*workq:(wq-[0-9a-f]{8})\s*-->")
# Code spans are matched too, so that an ID comment quoted in backticks is not taken for a real one.
_SPAN_OR_COMMENT = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)|<!--.*?-->", re.DOTALL)


@dataclass(frozen=True)
class Task:
    """One checkbox. `heading` is a list so that it compares equal to a claim record's."""

    heading: list[str]
    text: str
    checked: bool
    id: str | None
    line: int  # 1-based line of the checkbox


@dataclass
class _Box:
    heading: list[str]
    checked: bool
    line: int
    chunks: list[tuple[str, list[str]]] = field(default_factory=list)  # (kind, lines)

    def add(self, kind, line, new=False):
        if new or not self.chunks or self.chunks[-1][0] != kind:
            self.chunks.append((kind, []))
        self.chunks[-1][1].append(line)

    def finish(self):
        parts, task_id = [], None
        for kind, lines in reversed(self.chunks):
            part = "\n".join(lines)
            if task_id is None and kind != "code":
                for match in reversed(list(_SPAN_OR_COMMENT.finditer(part))):
                    tag = _ID.fullmatch(match.group())
                    if tag:
                        task_id = tag.group(1)
                        part = part[:match.start()] + part[match.end():]
                        break
            parts.append(part)
        text = _collapse("\n".join(reversed(parts)))
        return Task(self.heading, text, self.checked, task_id, self.line)


def parse_tasks(source):
    """Return every task in `source`, in document order."""
    boxes = []
    headings = []      # (level, text) of the headings in force, outermost first
    items = []         # open list items: (column where their content starts, _Box or None)
    paragraph = None   # lines of the paragraph being read, if any
    empty_item = False  # the last line was a list marker and nothing else
    leaf = None        # open code fence or comment: (kind, column of its container, closing fence)

    def owner():
        return next((box for _, box in reversed(items) if box), None)

    def add(kind, line, new=False):
        if owner():
            owner().add(kind, line, new)

    def set_heading(level, text):
        while headings and headings[-1][0] >= level:
            headings.pop()
        headings.append((level, _collapse(text)))

    for number, raw in enumerate(_LINE_END.split(source.removeprefix("\ufeff")), start=1):
        line = raw.expandtabs(4)
        rest = line.lstrip(" ")
        indent = len(line) - len(rest)

        if leaf and rest and indent < leaf[1]:
            leaf = None  # the list item holding it has ended
        if leaf:
            kind, _, closing = leaf
            add(kind, raw)
            if kind == "comment":
                ended = "-->" in raw
            else:
                ended = re.fullmatch(re.escape(closing[0]) + "{%d,}" % len(closing), rest.rstrip())
            if ended:
                leaf = None
            continue

        if not rest.strip():
            paragraph = None
            if empty_item:
                items.pop()
                empty_item = False
            continue

        empty_item = False
        kept = 0
        while kept < len(items) and items[kept][0] <= indent:
            kept += 1
        column = items[kept - 1][0] if kept else 0
        nested_code = indent - column >= 4

        if paragraph is not None:
            quoted = paragraph[0].lstrip().startswith(">")
            if not (items or nested_code or quoted) and _UNDERLINE.match(rest):
                set_heading(1 if rest[0] == "=" else 2, "\n".join(paragraph))
                paragraph = None
                continue
            # A wrapped line needs no indentation. Accept an ID comment on a line of its own too.
            same_item = kept == len(items) and not quoted
            wraps = nested_code or not _starts_block(rest, same_item)
            if wraps or _ID.fullmatch(rest.rstrip()):
                paragraph.append(raw)
                add("text", raw)
                continue

        del items[kept:]
        paragraph = None
        if nested_code:
            add("code", raw)
            continue

        # Open any list items on this line. What follows their markers is an ordinary block.
        column = indent
        is_box = False
        while not is_box and not _RULE.match(rest) and (item := _ITEM.match(rest)):
            marker, space = item.groups()
            if len(space) > 4 or item.end() == len(rest):
                space = " "  # indented code, or nothing, follows the marker
            column += len(marker) + len(space)
            rest = rest[len(marker) + len(space):]
            box = _BOX.match(rest)
            if box:
                is_box = True
                rest = rest[box.end():]
                path = [text for level, text in headings if level > 1]
                boxes.append(_Box(path, box.group(1) != " ", number))
            else:
                add("text", marker, new=True)  # a plain bullet is part of the task around it
            items.append((column, boxes[-1] if is_box else None))
        column = items[-1][0] if items else 0

        if is_box:
            paragraph = [rest]
            add("text", rest, new=True)
        elif not rest:
            empty_item = True
        elif rest[0] == " ":
            add("code", rest, new=True)
        elif not items and (heading := _HEADING.match(rest)):
            set_heading(len(heading.group(1)), _CLOSING_HASHES.sub("", heading.group(2) or ""))
        elif _HEADING.match(rest) or _RULE.match(rest):
            add("text", rest, new=True)
        elif fence := _FENCE.match(rest):
            leaf = ("code", column, fence.group(1) or fence.group(2))
            add("code", rest, new=True)
        elif rest.startswith("<!--"):
            add("comment", rest, new=True)
            if "-->" not in rest:
                leaf = ("comment", column, None)
        else:
            paragraph = [rest]
            add("text", rest, new=True)

    # A box with neither text nor an ID says nothing to do.
    return [task for task in (box.finish() for box in boxes) if task.text or task.id]


def _starts_block(rest, same_item):
    """Whether `rest` ends the paragraph above it. `same_item`: it is indented as part of it."""
    if any(pattern.match(rest) for pattern in (_HEADING, _RULE, _FENCE)):
        return True
    if same_item and (item := _ITEM.match(rest)):
        # Wrapped text can start with a number or a dash, so a new list needs more than that.
        return item.group(1) in ("-", "*", "+", "1.", "1)") and bool(rest[item.end():].strip())
    return bool(_ITEM.match(rest)) or rest.startswith(("<!--", ">"))


def _collapse(text):
    return " ".join(text.split())
