"""Add unchecked boxes from a file to TASKS.md on the target branch through a pull request."""
import difflib
import hashlib
import json
import re
import sys
from dataclasses import dataclass, replace
from pathlib import Path

from workq import tasks as tasklib
from workq import check_wait, floors, pins, templates
from workq.claims import ClaimsError, Queue
from workq.completed import COMPLETED, TASKS
from workq.github import PullRequests
from workq.needs import check_needs, labels, misplaced_needs
from workq.tasks import END_OF_TASKS, ensure_end_marker, parse_tasks, shorten

_HEADING = re.compile(r"^( {0,3})(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
_CLOSING = re.compile(r"(?:^|[ \t]+)#+[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_BOX_ONLY = re.compile(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+\[[ xX]\][ \t]*"
                       r"(?:<!--.*?-->)?[ \t]*$")
_SYNTHETIC = 10_000_000


class PublishError(ClaimsError):
    """The tasks cannot be published as things stand. Nothing was changed."""


@dataclass
class Incoming:
    task: object
    line: int
    heading: list
    raw: list

    def to_data(self):
        return {"line": self.line, "heading": self.heading, "text": self.task.text}


@dataclass
class Published:
    branch: str
    pr: int | None = None
    merged: bool = False
    already: bool = False
    count: int = 0
    diff: str | None = None


def publish(repo, source, *, section=None, dry_run=False, merge=False, wait=None,
            note=lambda message: None):
    """Publish the boxes in `source` and return what happened. `source` may be `-` for stdin.

    With `wait`, a number of minutes, the pull request is merged once its checks are done, which is
    waited for that long at most.
    """
    queue = Queue(repo)
    snapshot = queue.load()
    config = queue.config(snapshot)
    target = queue.default_branch() if config is None else config["target"]
    if target is None:
        raise PublishError("no work is offered: the target in .workq/config.json is null")

    text = _read_source(source)
    incoming, local_errors = _incoming(text, section)
    if not incoming and not local_errors:
        raise PublishError(f"{source} has no task yet; add an unchecked task box to publish it")
    template = templates.load(queue)

    base_commit, target_text = queue.read_branch(target)
    completed_text = queue.read_file(base_commit, COMPLETED) or ""
    existing = parse_tasks(target_text)
    completed = parse_tasks(completed_text)
    if local_errors:
        target_errors = _validate_target(incoming, snapshot, existing, completed) if incoming else []
        errors = sorted(set(local_errors + target_errors + _form_errors(template, incoming)),
                        key=_line_number)
        raise PublishError("\n".join(errors))

    identity = json.dumps({"target": target, "tasks": [
        {"heading": item.heading, "raw": item.raw} for item in incoming]},
        ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    branch = f"workq-publish/{digest}"

    pulls = PullRequests(repo)
    open_pull = None
    if not dry_run:
        prs = pulls.from_branch(branch)
        open_pull = next((pull for pull in prs if pull.state == "open"), None)
        merged_pull = next((pull for pull in prs if pull.state == "merged"), None)
        closed_pull = next((pull for pull in prs if pull.state == "closed"), None)
        if open_pull and open_pull.base != target:
            raise PublishError(f"PR {open_pull.number} for {branch} goes to {open_pull.base}, not "
                               f"{target}")
        if merged_pull:
            return Published(branch, merged_pull.number, merged=True, already=True,
                             count=len(incoming))
        if closed_pull and not open_pull:
            raise PublishError(f"PR {closed_pull.number} for {branch} was closed without merging; "
                               "choose a changed file or reopen a new pull request by hand")

    exists = False if dry_run else queue.has_branch(branch)
    if dry_run or open_pull is None:
        errors = sorted(_validate_target(incoming, snapshot, existing, completed)
                        + _form_errors(template, incoming), key=_line_number)
        if errors:
            raise PublishError("\n".join(errors))

    newline = _newline(target_text)
    changed = _insert(target_text, incoming, newline)
    if dry_run:
        diff = "".join(difflib.unified_diff(
            target_text.splitlines(keepends=True), changed.splitlines(keepends=True),
            fromfile=f"a/{TASKS}", tofile=f"b/{TASKS}"))
        return Published(branch, count=len(incoming), diff=diff)

    commit = None
    if not open_pull:
        if exists:
            commit = queue.fetch_branch(branch)
        else:
            commit = queue.commit(base_commit, {TASKS: changed}, "Publish tasks")
            queue.push_branch(commit, branch)
        open_pull = next((pull for pull in pulls.from_branch(branch)
                          if pull.state == "open" and pull.base == target), None)
        if open_pull is None:
            number = pulls.create(branch, target, _title(incoming), _body(incoming))
        else:
            number = open_pull.number
    else:
        number = open_pull.number

    merged = False
    if wait is not None:
        commit = commit or queue.fetch_branch(branch)
        try:
            check_wait.wait(pulls, number, commit, wait, note)
        except check_wait.Stopped as error:
            raise PublishError(f"{error}\nPR {number} was left as it is; running this again carries "
                               "on with it") from error
        pulls.merge(number, commit)
        merged = True
    elif merge:
        pulls.merge(number)
        merged = True
    return Published(branch, number, merged=merged, already=bool(open_pull) and not merged,
                     count=len(incoming))


def form(repo):
    """Return an empty task to fill in, which is the repo's template."""
    template = templates.load(Queue(repo))
    if template is None:
        raise PublishError(f"there is no {templates.TEMPLATE_PATH} on the default branch, so "
                           "there is no form to fill in")
    return template.text.rstrip("\r\n") + "\n"


def _form_errors(template, incoming):
    if template is None:
        return []
    return [f"line {item.line + offset}: {message}" for item in incoming
            for offset, message in templates.check(template, item.task, item.raw)]


def _read_source(source):
    if source == "-":
        stream = sys.stdin
        data = stream.buffer.read() if hasattr(stream, "buffer") else stream.read()
    else:
        try:
            data = Path(source).read_bytes()
        except OSError as error:
            raise PublishError(f"cannot read {source}: {error}") from error
    if isinstance(data, bytes):
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise PublishError(f"{source} is not UTF-8: {error}") from error
    return data


def _incoming(text, section):
    lines = tasklib._LINE_END.split(text.removeprefix("\ufeff"))
    section_path = _section(section) if section is not None else None
    errors, incoming = [], []
    boxes = tasklib._read(text)
    for task, box in boxes:
        heading = list(section_path) if section_path is not None else list(task.heading)
        if section_path is None and not heading:
            errors.append(f"line {task.line}: the box is not under a heading; name one with "
                          "--section")
        raw = lines[task.line - 1:box.end]
        while raw and not raw[-1].strip():
            raw.pop()
        if task.checked:
            errors.append(f"line {task.line}: already checked")
        for step in task.steps:
            if step.checked:
                errors.append(f"line {step.line}: already checked")
            if step.id:
                errors.append(f"line {step.line}: malformed box: its step has an ID, which only a "
                          "task can have")
        for number in task.nested:
            errors.append(f"line {number}: malformed box: a box nested in a step is not supported")
        for number in task.hidden:
            errors.append(f"line {number}: malformed box: looks like a box but is indented too "
                              "far to be one")
        errors += [f"line {number}: {message}"
                   for number, message in floors.unreadable(task) + floors.misplaced(task)
                   + pins.unreadable(task) + pins.misplaced(task)]
        incoming.append(Incoming(task, task.line, heading, raw))
    for number, line in enumerate(lines, start=1):
        if not _outside_literals(lines, number):
            continue
        if _BOX_ONLY.match(line):
            errors.append(f"line {number}: malformed box: the box has no text")
        elif _looks_like_box_attempt(line):
            errors.append(f"line {number}: malformed box: list item looks like a checkbox but is "
                          "not a valid one")
    return incoming, sorted(set(errors), key=_line_number)


def _looks_like_box_attempt(line):
    open_at = re.match(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]*\[", line)
    if not open_at:
        return False
    close_at = line.find("]", open_at.end())
    if close_at < 0:
        return False
    inner = line[open_at.end():close_at]
    if inner not in ("", " ", "x", "X"):
        return False
    valid = re.match(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+\[([ xX])\](?:[ \t]+|$)", line)
    return valid is None


def _outside_literals(lines, wanted):
    in_fence = in_comment = False
    for number, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if number == wanted:
            return not (in_fence or in_comment or stripped.startswith(">"))
        if in_fence:
            if re.match(r"^ {0,3}" + re.escape(in_fence) + r"+\s*$", line):
                in_fence = False
            continue
        if in_comment:
            if "-->" in line:
                in_comment = False
            continue
        fence = _FENCE.match(line)
        if fence:
            in_fence = fence.group(1)[0]
        elif stripped.startswith("<!--"):
            in_comment = "-->" not in line
        elif re.match(r"^ {0,3}(`{3,}|~{3,})", line):
            in_fence = line.strip()[0]
    return False


def _line_number(message):
    match = re.match(r"line (\d+):", message)
    return int(match.group(1)) if match else 0


def _section(value):
    text = re.sub(r"^#+[ \t]*", "", value.strip()).strip()
    if not text:
        raise PublishError("--section must name a heading")
    if " / " in text:
        return [part.strip() for part in text.split(" / ") if part.strip()]
    return [text]


def _validate_target(incoming, snapshot, existing, completed):
    errors = []
    existing_by_text = {task.text: task for task in [*existing, *completed]}
    existing_ids = {task.id for task in [*existing, *completed] if task.id}
    existing_ids |= set(snapshot.claims)
    seen_text = {}
    seen_ids = {}
    for item in incoming:
        line = item.line
        if item.task.id:
            if item.task.id in existing_ids:
                errors.append(f"line {line}: duplicates the ID {item.task.id} of an existing task")
            elif item.task.id in seen_ids:
                errors.append(f"line {line}: duplicates the ID {item.task.id} on line "
                              f"{seen_ids[item.task.id]}")
            else:
                seen_ids[item.task.id] = line
        if item.task.text in existing_by_text:
            errors.append(f"line {line}: duplicates existing task {shorten(item.task.text)!r}")
        elif item.task.text in seen_text:
            errors.append(f"line {line}: duplicates the task on line {seen_text[item.task.text]}")
        else:
            seen_text[item.task.text] = line
    proposed = [replace(item.task, heading=item.heading, line=_SYNTHETIC + item.line)
                for item in incoming]
    by_line = {_SYNTHETIC + item.line: item.line for item in incoming}
    combined = list(existing)
    for task in proposed:
        combined.append(task)
    _, problems = check_needs(combined, snapshot, lambda: list(completed))
    for line in sorted(problems):
        if line in by_line:
            errors.append(f"line {by_line[line]}: {problems[line]}")
    known = labels(combined)
    for item in incoming:
        for label in misplaced_needs(item.task, known):
            errors.append(f"line {item.line}: its box line has \"Needs: {label}\", which is "
                          "ignored there; put \"Needs:\" on a line of its own")
    return sorted(set(errors), key=_line_number)


def _newline(text):
    match = re.search(r"\r\n|\n|\r", text)
    return match.group() if match else "\n"


def _insert(source, incoming, newline):
    groups = {}
    order = []
    for item in incoming:
        key = tuple(item.heading)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(item)
    lines = source.splitlines(keepends=True)
    bom = ""
    if lines and lines[0].startswith("\ufeff"):
        bom = "\ufeff"
        lines[0] = lines[0][1:]
    while lines and not _plain(lines[-1]).strip():
        lines.pop()
    if lines and _plain(lines[-1]).strip() == END_OF_TASKS:
        lines.pop()
    while lines and not _plain(lines[-1]).strip():
        lines.pop()
    for key in order:
        if key:
            lines = _insert_under(lines, list(key), groups[key], newline)
        else:
            lines = _append_blocks(lines, [], groups[key], newline)
    return bom + ensure_end_marker("".join(lines))


def _insert_under(lines, path, items, newline):
    headings = _headings(lines)
    found = next((heading for heading in reversed(headings) if heading[1] == path), None)
    if found is None:
        return _append_blocks(lines, path, items, newline)
    index, _, level = found
    end = len(lines)
    for other, other_level in [(heading[0], heading[2]) for heading in headings]:
        if other > index and other_level <= level:
            end = other
            break
    last_content = index
    for number in range(index + 1, end):
        if _plain(lines[number]).strip():
            last_content = number
    insert_at = last_content + 1
    return _splice_blocks(lines, insert_at, items, newline, has_next=insert_at < len(lines),
                          before_heading=insert_at == end and end < len(lines))


def _append_blocks(lines, path, items, newline):
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    if lines and _plain(lines[-1]).strip():
        lines.append(newline)
    if path:
        for depth, name in enumerate(path):
            lines.append("#" * min(depth + 2, 6) + " " + name + newline)
        lines.append(newline)
    for position, item in enumerate(items):
        if position:
            lines.append(newline)
        for raw in item.raw:
            lines.append(raw + newline)
    return lines


def _splice_blocks(lines, index, items, newline, has_next, before_heading, after=None):
    if index > 0 and not lines[index - 1].endswith(("\n", "\r")):
        lines[index - 1] += newline
    inserted = []
    if index > 0 and _plain(lines[index - 1]).strip():
        inserted.append(newline)
    for position, item in enumerate(items):
        if position:
            inserted.append(newline)
        for raw in item.raw:
            inserted.append(raw + newline)
    if (has_next or before_heading) and (not lines or not lines[index:index + 1] or
                                         _plain(lines[index]).strip()):
        inserted.append(newline)
    if index < len(lines) and lines[index].strip() and not inserted[-1:] == [newline]:
        inserted.append(newline)
    return [*lines[:index], *inserted, *lines[index:]]


def _plain(line):
    return line.rstrip("\r\n")


def _headings(lines):
    headings = []
    stack = []
    in_fence = None
    in_comment = False
    for index, line in enumerate(lines):
        plain = _plain(line)
        stripped = plain.lstrip()
        if in_fence:
            if re.match(r"^ {0,3}" + re.escape(in_fence) + r"+\s*$", plain):
                in_fence = None
            continue
        if in_comment:
            if "-->" in plain:
                in_comment = False
            continue
        fence = _FENCE.match(plain)
        if fence:
            in_fence = fence.group(1)[0]
            continue
        if stripped.startswith("<!--"):
            if "-->" not in plain:
                in_comment = True
            continue
        if stripped.startswith(">"):
            continue
        match = _HEADING.match(plain)
        if not match:
            continue
        level = len(match.group(2))
        name = _CLOSING.sub("", match.group(3) or "").strip()
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, name))
        path = [text for heading_level, text in stack if heading_level > 1]
        headings.append((index, path, level))
    return headings


def _title(incoming):
    return "Publish tasks"


def _body(incoming):
    lines = ["Adds these tasks to `TASKS.md`:", ""]
    lines += [f"- {shorten(item.task.text, 100)}" for item in incoming]
    return "\n".join(lines) + "\n"
