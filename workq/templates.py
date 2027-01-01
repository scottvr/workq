"""Check new tasks against the repo's task template, `.workq/templates/task.md`.

The template is one unchecked box with labelled lines, such as `Why:`. A comment after a label is a
hint for the author. A label whose comment starts with "optional" may be left out. It is read from
the default branch, and applies only to boxes that are about to be published or proposed.
"""
import re
from dataclasses import dataclass

from workq import tasks as tasklib
from workq.claims import ClaimsError

TEMPLATE_PATH = ".workq/templates/task.md"
# A label starts with a letter, so that list markers and comments are not labels.
_LABEL = re.compile(r"[ \t]*([^\W\d_][^:<>`\[\]]{0,40}):(?=\s|<|$)")
_BOX_MARK = re.compile(r"^[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)+\[[ xX]\]")
_FENCE = re.compile(r"[ \t]*(`{3,}|~{3,})")
_MARKERS = re.compile(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])(?:[ \t]+\[[ xX]\])?(?=\s|$)", re.MULTILINE)


class TemplateError(ClaimsError):
    """The template cannot be read as one box."""


@dataclass(frozen=True)
class Template:
    text: str  # the whole file, as `publish --form` prints it
    labels: dict  # each label, in order, to the hints in its part of the template
    box_hints: tuple  # the hints of the box itself, above its first label

    def optional(self, label):
        hints = self.labels[label]
        return bool(hints) and hints[0].lower().startswith("optional")


def load(queue):
    """Return the template on the default branch, or None if there is none."""
    branch = queue.default_branch()
    where = f"{TEMPLATE_PATH} on {branch}"
    commit = queue.fetch_branch(branch)
    try:
        text = queue.read_file(commit, TEMPLATE_PATH)
    except UnicodeDecodeError as error:
        raise TemplateError(f"{where} is not UTF-8: {error}") from error
    return None if text is None else parse(text, where)


def parse(text, where=TEMPLATE_PATH):
    """Read `text` as a template, or raise TemplateError saying why it is not one box."""
    text = text.removeprefix("\ufeff")
    boxes = tasklib._read(text)
    if len(boxes) != 1:
        count = f"{len(boxes)} boxes" if boxes else "no box"
        raise TemplateError(f"{where} must be one unchecked box, but has {count}")
    [(task, box)] = boxes
    if task.checked or any(step.checked for step in task.steps):
        raise TemplateError(f"{where} must be one unchecked box, but it has a checked one")
    if task.nested or task.hidden:
        raise TemplateError(f"{where} has a box that is nested in a step or indented too far")
    lines = tasklib._LINE_END.split(text)
    outside = "\n".join(lines[:task.line - 1] + lines[box.end:])
    if _without_comments(outside).strip():
        raise TemplateError(f"{where} must be one unchecked box, but has text outside it")
    raw = lines[task.line - 1:box.end]
    labels = {}
    for offset, name, body in _parts(raw, None):
        if _after_a_step(task, offset):
            raise TemplateError(f"{where} has `{name}:` after a step; put it before the steps")
        labels[name] = labels.get(name, ()) + tuple(_comments(body))
    return Template(text, labels, tuple(_comments(_above_labels(raw, None))))


def check(template, task, raw):
    """Return what is wrong with a box, each as (lines below its first line, message).

    `raw` is the box's lines, from its checkbox to its end.
    """
    errors, found = [], set()
    if set(_comments(_above_labels(raw, template.labels))) & set(template.box_hints):
        errors.append((0, "the box still has the template's hint"))
    for offset, name, body in _parts(raw, template.labels):
        found.add(name)
        if _after_a_step(task, offset):
            errors.append((offset, f"`{name}:` comes after a step; put it before the steps, "
                                   "because it would become part of that step"))
        elif set(_comments(body)) & set(template.labels[name]):
            errors.append((offset, f"`{name}:` still has the template's hint"))
        elif not _content(body):
            errors.append((offset, f"`{name}:` has nothing after it"))
    errors += [(0, f"lacks the `{name}:` line that the template requires")
               for name in template.labels if name not in found and not template.optional(name)]
    return sorted(errors, key=lambda error: error[0])


def _after_a_step(task, offset):
    return any(step.line - task.line < offset for step in task.steps)


def _content(body):
    """What a label's part says, without comments, list markers, or `Needs:` and `Workq:` lines.

    Those lines are for workq to read, so one ends the part. Only steps below it still count.
    """
    lines = _without_comments(body).split("\n")
    for number, line in enumerate(lines):
        if number and (tasklib._NEEDS.match(line) or tasklib._FLOOR.match(line)):
            steps = [step for step in lines[number + 1:] if _BOX_MARK.match(step)]
            lines = lines[:number] + steps
            break
    return _MARKERS.sub("", "\n".join(lines)).strip()


def _above_labels(raw, names):
    """The text of a box from after its checkbox up to its first labelled line."""
    lines = [_BOX_MARK.sub("", raw[0]), *raw[1:]]
    parts = _parts(raw, names)
    return "\n".join(lines[:parts[0][0]] if parts else lines)


def _parts(raw, names):
    """Return (offset, label, what follows it up to the next label) for a box's labelled lines.

    With `names`, only those are labels. Lines inside comments and fenced code are never labels.
    """
    first = _BOX_MARK.sub("", raw[0])
    lines = [first, *raw[1:]]
    text = "\n".join(lines)
    comments = [match.span() for match in _comment_matches(text)]
    starts, position, fence = [], 0, None
    for offset, line in enumerate(lines):
        start, position = position, position + len(line) + 1
        if fence:
            if line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                fence = None
            continue
        if any(begin < start < end for begin, end in comments):
            continue
        if opened := _FENCE.match(line):
            fence = opened.group(1)
            continue
        label = _LABEL.match(line)
        if label and (names is None or label.group(1) in names):
            starts.append((offset, label.group(1), start, start + label.end()))
    ends = [start for _, _, start, _ in starts[1:]] + [len(text)]
    return [(offset, name, text[after:end]) for (offset, name, _, after), end in zip(starts, ends)]


def _comment_matches(text):
    """The HTML comments in `text`, leaving out any that are quoted in a code span."""
    return [match for match in tasklib._SPAN_OR_COMMENT.finditer(text)
            if match.group().startswith("<!--")]


def _comments(text):
    """What each comment says, leaving out the ID."""
    return [" ".join(match.group()[4:-3].split()) for match in _comment_matches(text)
            if not tasklib._ID.fullmatch(match.group())]


def _without_comments(text):
    for match in reversed(_comment_matches(text)):
        text = text[:match.start()] + text[match.end():]
    return text
