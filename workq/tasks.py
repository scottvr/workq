"""Read and edit the tasks in the text of a TASKS.md.

A task is a list item that starts with a checkbox. Block structure follows CommonMark, so what
GitHub shows as a checkbox is a task, and a box in a code block or an HTML comment is not. Boxes
inside block quotes are not tasks either.

A task's text is the whole list item, including indented paragraphs and plain bullets beneath it.
A checkbox nested under another is a task of its own and is left out of the outer task's text.

A task can start with a name in parentheses, and a line of it that starts with "Needs:" lists the
tasks it waits for. Both are part of its text. `workq/needs.py` says what they mean.

The editing functions take the whole text and return it changed, with everything else as it was.
Read and write the file as bytes, or with `newline=""`, or Python will change its line endings.
They find a task as a claim record does: by the ID in its comment or, if the box has no ID, by its
exact heading and text. Each checks its result by reading it again, and raises EditRefused instead
of returning text in which anything but the intended change reads differently.
"""
import re
from dataclasses import dataclass, field, replace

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
_TASK_ID = re.compile(r"wq-[0-9a-f]{8}")
_NAME = re.compile(r"\(([A-Za-z0-9-]+)\)")
_NEEDS = re.compile(r"[ \t]*Needs:")
# Lines that a trailing comment would turn into something else: rules, underlines, table rows, link
# definitions, and hard line breaks made with a backslash.
_FRAGILE = re.compile(r"[-=*_+|: \t]*$|[ \t]*(?:\||\[[^\]]+\]:)|.*\\$")


class EditRefused(ValueError):
    """The edit does not apply to exactly one task, or would change more than it should."""


@dataclass(frozen=True)
class Task:
    """One checkbox. `heading` is a list so that it compares equal to a claim record's."""

    heading: list[str]
    text: str
    checked: bool
    id: str | None
    line: int  # 1-based line of the checkbox
    # What its "Needs:" lines list, as written, so an entry may be empty or not a possible name.
    needs: tuple[str, ...] = field(default=(), compare=False)

    @property
    def name(self):
        """The name in parentheses at the start of its text, or None."""
        name = _NAME.match(self.text)
        return name and name.group(1)


@dataclass
class _Box:
    heading: list[str]
    checked: bool
    line: int
    chunks: list[tuple[str, list[str]]] = field(default_factory=list)  # (kind, lines)
    prose: list[int] = field(default_factory=list)  # lines of its own text, outside code
    needs: list[tuple[int, int]] = field(default_factory=list)  # each as (chunk, line in it)
    end: int = 0  # last line of the list item, including any boxes nested in it

    def add(self, kind, line, number, new=False):
        if kind == "text":
            self.prose.append(number)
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
        return Task(self.heading, text, self.checked, task_id, self.line, needs=self._needs())

    def _needs(self):
        found = []
        for chunk, index in self.needs:
            lines = self.chunks[chunk][1]
            part = "\n".join(lines)
            start = sum(len(line) + 1 for line in lines[:index])
            spans = list(_SPAN_OR_COMMENT.finditer(part))
            if any(span.start() < start < span.end() for span in spans):
                continue  # inside a comment or a code span that began on an earlier line
            for span in reversed(spans):
                if span.start() >= start and span.group().startswith("<!--"):
                    part = part[:span.start()] + part[span.end():]
            line = part[start:].split("\n")[0]
            found += [entry.strip() for entry in line[_NEEDS.match(line).end():].split(",")]
        return tuple(dict.fromkeys(found))


def parse_tasks(source):
    """Return every task in `source`, in document order."""
    return [task for task, _ in _read(source)]


def check_box(source, task_id, heading, text):
    """Check a task's box. One that is already checked stays as it is."""
    entries, index = _find(source, task_id, heading, text)
    task, _ = entries[index]
    if task.checked:
        return source
    start, _ = _line_spans(source)[task.line - 1]
    mark = source.index("[", start) + 1  # nothing before a box can contain a bracket
    expected = [task for task, _ in entries]
    expected[index] = replace(task, checked=True)
    return _verified(source[:mark] + "x" + source[mark + 1:], expected)


def add_id(source, task_id, heading, text):
    """Add a task's ID comment. A task that already has this ID stays as it is.

    The comment ends the last line of the task's own text that can take one, so it never lands in
    a nested task or a code block.
    """
    entries, index = _find(source, task_id, heading, text)
    task, box = entries[index]
    if task.id:
        return source
    expected = [task for task, _ in entries]
    expected[index] = replace(task, id=task_id)
    spans = _line_spans(source)
    for number in reversed(box.prose):
        start, end = spans[number - 1]
        line = source[start:end]
        if _FRAGILE.match(line) and number != task.line:
            continue
        at = start + len(line.rstrip())
        try:
            return _verified(f"{source[:at]} <!-- workq:{task_id} -->{source[at:]}", expected)
        except EditRefused:
            pass  # inside a code span or a comment, so try the line above
    raise EditRefused(f"no line of {task_id} can take an ID comment")


def insert_follow_up(source, task_id, heading, text, follow_up):
    """Insert `follow_up` as an unchecked box beneath a task and everything nested in it.

    It gets the task's indentation and kind of bullet, so it is the next item of the same list.
    `follow_up` is Markdown without a box or ID. Its later lines are indented to belong to it.
    """
    entries, index = _find(source, task_id, heading, text)
    task, box = entries[index]
    spans = _line_spans(source)
    start, _ = spans[task.line - 1]
    before = source[start:source.index("[", start)].removeprefix("\ufeff")
    # Markers of outer items on the same line, as in "- 1. [ ] text", become indentation.
    outer, marker, space = re.fullmatch(r"(.*?)([-*+]|\d+[.)])([ \t]+)", before).groups()
    if marker[:-1]:
        marker = f"{int(marker[:-1]) + 1}{marker[-1]}"
    prefix = re.sub(r"[^ \t]", " ", outer) + marker + space
    margin = " " * len(prefix.expandtabs(4))

    _, end = spans[box.end - 1]
    newline = _LINE_END.match(source, end) or _LINE_END.search(source)
    newline = newline.group() if newline else "\n"
    first, *others = _LINE_END.split(follow_up.strip())
    lines = ["", "", f"{prefix}[ ] {first}"]
    lines += [margin + line if line.strip() else "" for line in others]
    if box.end < len(spans):
        following, following_end = spans[box.end]
        if source[following:following_end].strip():
            lines.append("")

    expected = [task for task, _ in entries]
    below = sum(other.line <= box.end for other in expected)
    expected.insert(below, Task(task.heading, _collapse(follow_up), False, None, 0))
    return _verified(source[:end] + newline.join(lines) + source[end:], expected)


def cut_task(source, task_id, heading, text):
    """Remove a task's list item. Return the text without it, and the item's lines.

    The lines lose their endings and the item's own indentation. An item with another task nested
    in it is refused. Where blank lines above and below the item meet, the longer run is kept.
    """
    entries, index = _find(source, task_id, heading, text)
    task, box = entries[index]
    if any(task.line < other.line <= box.end for other, _ in entries):
        raise EditRefused(f"{task_id} has another task nested in it")
    spans = _line_spans(source)
    lines = [source[start:end] for start, end in spans]
    first, end = task.line - 1, box.end  # the item is lines[first:end]
    margin, marker = re.match(r"([ \t]*)([^\[]*)", lines[first]).groups()
    if not re.fullmatch(r"(?:[-*+]|\d+[.)])[ \t]+", marker):
        raise EditRefused(f"{task_id} shares its line with an outer list item")
    item = [line.removeprefix(margin) if line.startswith(margin) else line.lstrip(" \t")
            for line in lines[first:end]]

    above = below = 0
    while above < first and not lines[first - 1 - above].strip():
        above += 1
    while end + below < len(lines) and not lines[end + below].strip():
        below += 1
    if end + below == len(lines):  # nothing follows
        kept = first - above
        # Keep the ending of the last line that stays only if the item's last line had one.
        start = spans[kept - 1][1] if kept else 0
        edited = source[:start] + source[spans[end - 1][1]:] if kept else ""
    else:
        stop = end + (below if not first - above else min(above, below))
        edited = source[:spans[first][0]] + source[spans[stop][0]:]
    expected = [other for other, _ in entries]
    del expected[index]
    return _verified(edited, expected), item


def _find(source, task_id, heading, text):
    """Return every (task, box) in `source` and the index of the only one that matches."""
    if not _TASK_ID.fullmatch(task_id):
        raise ValueError(f"not a task ID: {task_id!r}")
    entries = _read(source)
    locator = (list(heading), text)
    matches = [index for index, (task, _) in enumerate(entries)
               if (task.id == task_id if task.id else (task.heading, task.text) == locator)]
    if len(matches) != 1:
        raise EditRefused(f"{len(matches)} tasks match {task_id}, not exactly one")
    return entries, matches[0]


def _verified(edited, expected):
    """Return `edited` if it reads as the `expected` tasks, wherever their lines now are."""
    if [replace(task, line=0) for task in parse_tasks(edited)] != [
            replace(task, line=0) for task in expected]:
        raise EditRefused("the edit would change how the tasks read")
    return edited


def _line_spans(source):
    """Return where each line of `source` starts and ends, leaving out its line ending."""
    breaks = [match.span() for match in _LINE_END.finditer(source)]
    return list(zip([0] + [end for _, end in breaks],
                    [start for start, _ in breaks] + [len(source)]))


def _read(source):
    """Return every (task, box) in `source`, in document order."""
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
            owner().add(kind, line, number, new)
            if kind == "text" and _NEEDS.match(raw):
                chunks = owner().chunks
                owner().needs.append((len(chunks) - 1, len(chunks[-1][1]) - 1))
        for _, box in items:
            if box:
                box.end = number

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
    entries = [(box.finish(), box) for box in boxes]
    return [(task, box) for task, box in entries if task.text or task.id]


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
