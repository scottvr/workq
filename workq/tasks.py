"""Read and edit the tasks in the text of a TASKS.md.

A task is a list item that starts with a checkbox. Block structure follows CommonMark, so what
GitHub shows as a checkbox is a task, and a box in a code block or an HTML comment is not. Boxes
inside block quotes are not tasks either.

A checkbox nested in another is a step of that task, not a task. Plain bullets do not count, so a
box under one is a task unless there is a box further out.

A task's text is the whole list item, including indented paragraphs, plain bullets and steps
beneath it. Each step's box is written as unchecked, so checking one does not change the text.

A task can start with a name in parentheses, and a line of it that starts with "Needs:" lists the
tasks it waits for. Both are part of its text. `workq/needs.py` says what they mean. A line that
starts with "Workq:" sets the oldest version that may take it, as `workq/floors.py` says, and one
that starts with "Takeover:" says from when it can be taken over, as `workq/pins.py` says.

The editing functions take the whole text and return it changed, with everything else as it was.
Read and write the file as bytes, or with `newline=""`, or Python will change its line endings.
They find a task as a claim record does: by the ID in its comment or, if the box has no ID, by its
exact heading and text. Each checks its result by reading it again, and raises EditRefused instead
of returning text in which anything but the intended change reads differently.
"""
import re
from dataclasses import dataclass, field, replace

_LINE_END = re.compile(r"\r\n|\n|\r")
END_OF_TASKS = "<!-- end of tasks -->"
_HEADING = re.compile(r"(#{1,6})(?:[ \t]+(.*))?$")
_CLOSING_HASHES = re.compile(r"(^|[ \t]+)#+[ \t]*$")
_UNDERLINE = re.compile(r"(=+|-+)[ \t]*$")
_RULE = re.compile(r"([-*_])[ \t]*(?:\1[ \t]*){2,}$")
_FENCE = re.compile(r"(`{3,})[^`]*$|(~{3,})")
_ITEM = re.compile(r"([-*+]|\d{1,9}[.)])( +|$)")
_BOX = re.compile(r"\[([ xX])\](?:\s+|$)")
# A line that would hold a box if it were not indented so far that it is code or wrapped text.
_LOOKS_LIKE_BOX = re.compile(r"(?:(?:[-*+]|\d{1,9}[.)]) +)+\[[ xX]\]\s+\S")
# Where a step starts in the text of a task.
_STEP = re.compile(r" (?:[-*+]|\d{1,9}[.)]) \[ \] ")
_ID = re.compile(r"<!--\s*workq:(wq-[0-9a-f]{8})\s*-->")
# Code spans are matched too, so that an ID comment quoted in backticks is not taken for a real one.
_SPAN_OR_COMMENT = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)|<!--.*?-->", re.DOTALL)
_TASK_ID = re.compile(r"wq-[0-9a-f]{8}")
_NAME = re.compile(r"\(([A-Za-z0-9-]+)\)")
_NEEDS = re.compile(r"[ \t]*Needs:")
_FLOOR = re.compile(r"[ \t]*Workq:")
_TAKEOVER = re.compile(r"[ \t]*Takeover:")
# Lines that a trailing comment would turn into something else: rules, underlines, table rows, link
# definitions, and hard line breaks made with a backslash.
_FRAGILE = re.compile(r"[-=*_+|: \t]*$|[ \t]*(?:\||\[[^\]]+\]:)|.*\\$")


class EditRefused(ValueError):
    """The edit does not apply to exactly one task, or would change more than it should."""


@dataclass(frozen=True)
class Step:
    """A checkbox nested in a task. Its text is what it would have as a task of its own."""

    text: str
    checked: bool
    id: str | None = None  # a step should not have one
    line: int = field(default=0, compare=False)
    box_text: str = field(default="", compare=False)  # as a task's


@dataclass(frozen=True)
class Task:
    """One checkbox with no other around it, and the steps nested in it.

    `heading` is a list so that it compares equal to a claim record's.
    """

    heading: list[str]
    text: str
    checked: bool
    id: str | None
    line: int  # 1-based line of the checkbox
    steps: tuple[Step, ...] = ()
    own_text: str = field(default="", compare=False)  # `text` without the steps
    nested: tuple[int, ...] = field(default=(), compare=False)  # lines of boxes nested in a step
    hidden: tuple[int, ...] = field(default=(), compare=False)  # lines that only look like boxes
    # What its "Needs:" lines list, as written, so an entry may be empty or not a possible name.
    needs: tuple[str, ...] = field(default=(), compare=False)
    # The text of the box's own paragraph, after the box, which `Needs:` must not be on.
    box_text: str = field(default="", compare=False)
    # What follows "Workq:" on each such line, as (line, text as written).
    floors: tuple[tuple[int, str], ...] = field(default=(), compare=False)
    # The same for each "Takeover:" line.
    pins: tuple[tuple[int, str], ...] = field(default=(), compare=False)

    @property
    def name(self):
        """The name in parentheses at the start of its text, or None."""
        return task_name(self.text)

    def unchecked(self):
        """Return the steps that are not finished."""
        return [step for step in self.steps if not step.checked]

    def problems(self):
        """Say what about its steps the maintainer must settle before anyone can do the task."""
        found = []
        if self.checked and self.unchecked():
            found.append(f"its box is checked, but not its step on {_lines(self.unchecked())}")
        tagged = [step for step in self.steps if step.id]
        if tagged:
            found.append(f"its step on {_lines(tagged)} has an ID, which only a task can have")
        if self.nested:
            found.append(f"the box on {_lines(self.nested)} is nested in a step, but steps cannot "
                         "have steps")
        if self.hidden:
            found.append(f"the text on {_lines(self.hidden)} looks like a box, but is indented "
                         "too far to be one")
        return found


def _lines(places):
    numbers = [str(getattr(place, "line", place)) for place in places]
    return ("line " if len(numbers) == 1 else "lines ") + ", ".join(numbers)


@dataclass
class _Box:
    heading: list[str]
    checked: bool
    line: int
    marker: str  # its bullet or number
    outer: "_Box | None"  # the box it is nested in
    chunks: list[tuple[str, list]] = field(default_factory=list)  # (kind, lines or the step's box)
    prose: list[int] = field(default_factory=list)  # lines of its own text, outside code
    # Lines that start with "Needs:", "Workq:" or "Takeover:", each as (chunk, line in it, line in
    # the file).
    needs: list[tuple[int, int, int]] = field(default_factory=list)
    floors: list[tuple[int, int, int]] = field(default_factory=list)
    pins: list[tuple[int, int, int]] = field(default_factory=list)
    hidden: list[int] = field(default_factory=list)  # lines that look like a box and are not
    end: int = 0  # last line of the list item, including any boxes nested in it
    task: Task | None = None  # what it reads as, once it is finished

    def add(self, kind, line, number, new=False):
        if kind == "text":
            self.prose.append(number)
        if new or not self.chunks or self.chunks[-1][0] != kind:
            self.chunks.append((kind, []))
        self.chunks[-1][1].append(line)

    def says_nothing(self):
        """Whether it has neither text nor an ID, so that it does not count as a box."""
        return not (self.task.own_text or self.task.id)

    def finish(self):
        """Set `task`. The boxes nested in this one must be finished already."""
        parts, own, task_id = [], [], None
        first = "\n".join(self.chunks[0][1]) if self.chunks and self.chunks[0][0] == "text" else ""
        steps, nested, hidden = [], [], list(self.hidden)
        for kind, lines in reversed(self.chunks):
            if kind == "step":
                [box] = lines
                step = box.task
                nested += step.nested
                hidden += step.hidden
                if box.says_nothing():  # what is nested in it belongs to this box
                    parts.append(step.text)
                    steps += reversed(step.steps)
                else:
                    parts.append(f"{box.marker} [ ] {step.text}")
                    steps.append(Step(step.text, step.checked, step.id, step.line,
                                      step.box_text))
                    nested += [inner.line for inner in step.steps]
                continue
            part = "\n".join(lines)
            if task_id is None and kind != "code":
                for match in reversed(list(_SPAN_OR_COMMENT.finditer(part))):
                    tag = _ID.fullmatch(match.group())
                    if tag:
                        task_id = tag.group(1)
                        part = part[:match.start()] + part[match.end():]
                        break
            parts.append(part)
            own.append(part)
        text, own_text = (_collapse("\n".join(reversed(some))) for some in (parts, own))
        self.task = Task(self.heading, text, self.checked, task_id, self.line,
                         tuple(reversed(steps)), own_text, tuple(sorted(nested)),
                         tuple(sorted(hidden)), self._needs(), box_text=first,
                         floors=self._floors(), pins=self._pins())

    def _needs(self):
        """Return what its own lines and those of its steps say that the task needs."""
        found = [entry.strip() for _, rest in self._labelled(self.needs, _NEEDS)
                 for entry in rest.split(",")]
        for kind, lines in self.chunks:
            if kind == "step":
                found += lines[0].task.needs
        return tuple(dict.fromkeys(found))

    def _floors(self):
        """Return the "Workq:" lines among its own and those of its steps."""
        found = [(number, rest.strip()) for number, rest in self._labelled(self.floors, _FLOOR)]
        for kind, lines in self.chunks:
            if kind == "step":
                found += lines[0].task.floors
        return tuple(sorted(found))

    def _pins(self):
        """Return the "Takeover:" lines among its own and those of its steps."""
        found = [(number, rest.strip()) for number, rest in self._labelled(self.pins, _TAKEOVER)]
        for kind, lines in self.chunks:
            if kind == "step":
                found += lines[0].task.pins
        return tuple(sorted(found))

    def _labelled(self, places, label):
        """Yield the line number of each place that counts, and what follows `label` there."""
        for chunk, index, number in places:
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
            yield number, line[label.match(line).end():]


def parse_tasks(source):
    """Return every task in `source`, in document order."""
    return [task for task, _ in _read(source)]


def task_name(text):
    """Return the name in parentheses at the start of `text`, or None."""
    name = _NAME.match(text)
    return name and name.group(1)


def shorten(text, limit=60):
    """Return a task's text up to its first step, cut to `limit` characters."""
    text = _STEP.split(text, maxsplit=1)[0]
    return text if len(text) <= limit else text[:limit - 3] + "..."


def matching(tasks, task_id, heading, text):
    """Return those of `tasks` that a claim record with this ID, heading and text can be for."""
    locator = (list(heading), text)
    return [task for task in tasks
            if (task.id == task_id if task.id else (task.heading, task.text) == locator)]


def check_box(source, task_id, heading, text):
    """Check a task's box, which comes after all its steps. A checked one stays as it is."""
    entries, index = _find(source, task_id, heading, text)
    task, _ = entries[index]
    if task.unchecked():
        steps = "; ".join(f"line {step.line}, {shorten(step.text)!r}" for step in task.unchecked())
        raise EditRefused(f"{task_id} has unchecked steps: {steps}")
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
    a step or a code block.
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
    """Insert `follow_up` as an unchecked box beneath a task and all its steps.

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
    """Remove a task's list item, steps and all. Return the text without it, and the item's lines.

    The lines lose their endings and the item's own indentation. The blank line next to each
    neighbor stays, so that Git sees no change beside it, and any others between them go with the
    item. That leaves at most two where runs meet.
    """
    entries, index = _find(source, task_id, heading, text)
    task, box = entries[index]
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
    alone_above, alone_below = above == first, end + below == len(lines)  # no neighbor there
    if alone_above and alone_below:
        edited = ""
    elif alone_below and above:
        edited = source[:spans[first - above + 1][0]]
    elif alone_below:
        # Keep the ending of the last line that stays only if the item's last line had one.
        edited = source[:spans[first - 1][1]] + source[spans[end - 1][1]:]
    else:
        start, stop = first, end
        if alone_above:
            start, stop = 0, end + max(below - 1, 0)
        elif above and below:
            start, stop = first - above + 1, end + below - 1
        edited = source[:spans[start][0]] + source[spans[stop][0]:]
    expected = [other for other, _ in entries]
    del expected[index]
    return _verified(edited, expected), item


def _find(source, task_id, heading, text):
    """Return every (task, box) in `source` and the index of the only one that matches."""
    if not _TASK_ID.fullmatch(task_id):
        raise ValueError(f"not a task ID: {task_id!r}")
    entries = _read(source)
    matches = [index for index, (task, _) in enumerate(entries)
               if matching([task], task_id, heading, text)]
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


def ensure_end_marker(source):
    """Return `source` ending with a blank line and END_OF_TASKS, keeping its line endings.

    Earlier copies, left above a box that somebody typed below the line, are removed.
    """
    breaks = _LINE_END.search(source or "")
    newline = breaks.group() if breaks else "\n"
    lines, fence = [], None
    for line in (source or "").splitlines(keepends=True):
        text = line.strip()
        if fence:
            if re.fullmatch(re.escape(fence[0]) + "{%d,}" % len(fence), text):
                fence = None
        elif opened := _FENCE.match(text):
            fence = opened.group(1) or opened.group(2)
        elif text == END_OF_TASKS:
            if lines and not lines[-1].strip():
                lines.pop()  # the blank line that belongs to it
            continue
        lines.append(line)
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    if lines:
        lines.append(newline)
    lines.append(END_OF_TASKS + newline)
    return "".join(lines)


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
            chunks = owner().chunks
            place = (len(chunks) - 1, len(chunks[-1][1]) - 1, number)
            if kind == "text" and _NEEDS.match(raw):
                owner().needs.append(place)
            elif kind == "text" and _FLOOR.match(raw):
                owner().floors.append(place)
            elif kind == "text" and _TAKEOVER.match(raw):
                owner().pins.append(place)
        for _, box in items:
            if box:
                box.end = number

    def set_heading(level, text):
        while headings and headings[-1][0] >= level:
            headings.pop()
        headings.append((level, _collapse(text)))

    def note_hidden(rest):
        if owner() and _LOOKS_LIKE_BOX.match(rest):
            owner().hidden.append(number)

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
            tags = not wraps and _ID.fullmatch(rest.rstrip())
            if tags and kept < len(items) and owner() and owner().outer:
                # Below the last step and not indented as part of it, so it is the task's own.
                task = next(index for index, (_, box) in enumerate(items) if box)
                del items[max(kept, task + 1):]
                paragraph = None
                add("comment", raw, new=True)
                continue
            if wraps or tags:
                paragraph.append(raw)
                add("text", raw)
                if nested_code:
                    note_hidden(rest)
                continue

        del items[kept:]
        paragraph = None
        if nested_code:
            add("code", raw)
            note_hidden(rest)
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
                outer = owner()
                boxes.append(_Box(path, box.group(1) != " ", number, marker, outer))
                if outer:
                    add("step", boxes[-1], new=True)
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
            note_hidden(rest.lstrip())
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

    for box in reversed(boxes):
        box.finish()
    return [(box.task, box) for box in boxes if not box.says_nothing() and not _is_step(box)]


def _is_step(box):
    outer = box.outer
    while outer and outer.says_nothing():
        outer = outer.outer
    return outer is not None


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
