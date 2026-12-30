"""Check the Markdown docs against the workq command catalog and against the files they link."""
import re
import shlex
import unittest
from pathlib import Path
from urllib.parse import unquote

from workq import catalog

ROOT = Path(__file__).resolve().parent.parent
DOC_FILES = [
    ROOT / "README.md",
    ROOT / "AGENTS.md",
    ROOT / "CONTRIBUTING.md",
    *sorted((ROOT / "docs").rglob("*.md")),
]

# Commands that the docs plan for but workq does not build yet. The test fails if one is built or
# if the docs stop mentioning it.
PLANNED = {"worker"}

# argparse gives every workq command line these options, even though `workq commands --json` lists
# only subcommands and their own options.
GLOBAL_OPTIONS = {"--help", "--version"}

COMMAND_RE = re.compile(r"(?<![\w./:-])(?:python3?\s+-m\s+workq|workq)(?![\w./:-])")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\)")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def _markdown_text(path):
    """Return the lines outside fenced code, and the logical lines inside fenced code.

    Fenced code keeps its original line numbers. A trailing backslash joins the next line, so an
    option on a continuation line belongs to the command above it.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    plain = []
    fenced = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    block = []

    for number, line in enumerate(lines, 1):
        found = FENCE_RE.match(line)
        if found and (not in_fence or (found.group(1)[0] == fence_char
                                       and len(found.group(1)) >= fence_len)):
            if not in_fence:
                in_fence = True
                fence_char = found.group(1)[0]
                fence_len = len(found.group(1))
                block = []
            else:
                in_fence = False
                i = 0
                while i < len(block):
                    start, text = block[i]
                    while text.rstrip().endswith("\\") and i + 1 < len(block):
                        text = text.rstrip()[:-1] + " " + block[i + 1][1].lstrip()
                        i += 1
                    fenced.append((start, text))
                    i += 1
            plain.append("")
        elif in_fence:
            block.append((number, line))
            plain.append("")
        else:
            plain.append(line)
    # An unclosed fence should not happen in the docs, but keep its lines rather than lose them.
    if in_fence:
        for start, text in block:
            fenced.append((start, text))

    text = "\n".join(plain) + "\n"
    return lines, text, fenced


def _inline_spans(text):
    """Yield (start line, content) for each inline code span in `text`."""
    i = 0
    line = 1
    while i < len(text):
        if text[i] != "`":
            if text[i] == "\n":
                line += 1
            i += 1
            continue
        ticks = i
        while ticks < len(text) and text[ticks] == "`":
            ticks += 1
        length = ticks - i
        closing = text.find("`" * length, ticks)
        if closing == -1:
            i = ticks
            continue
        yield line, text[ticks:closing]
        line += text[i:closing + length].count("\n")
        i = closing + length


def _mask_inline(text):
    """Replace inline code spans with spaces, keeping newlines so line numbers still match."""
    chars = list(text)
    i = 0
    while i < len(text):
        if text[i] != "`":
            i += 1
            continue
        ticks = i
        while ticks < len(text) and text[ticks] == "`":
            ticks += 1
        length = ticks - i
        closing = text.find("`" * length, ticks)
        if closing == -1:
            i = ticks
            continue
        for j in range(i, closing + length):
            if chars[j] != "\n":
                chars[j] = " "
        i = closing + length
    return "".join(chars)


def _snippets(path):
    """Yield (line, text, kind) for inline spans and fenced-code logical lines."""
    _, text, fenced = _markdown_text(path)
    for number, line in fenced:
        yield number, line, "fence"
    for number, span in _inline_spans(text):
        yield number, span, "span"


def _tokens(text):
    """Split the arguments after `workq` into shell words, stopping at a shell operator."""
    try:
        words = shlex.split(text, comments=True, posix=True)
    except ValueError as error:
        raise ValueError(str(error)) from error
    result = []
    for word in words:
        if word in ("||", "&&", "|", ";", "&", ")", "("):
            if result:
                break
            continue
        result.append(word)
    return result


def _catalog():
    data = catalog.describe()
    commands = {command["name"]: command for command in data["commands"]}

    def options_of(nodes):
        options = set()
        for node in nodes:
            options.update(option["name"] for option in node["options"])
            options.update(options_of(node["actions"]))
        return options

    return commands, options_of(data["commands"])


def _invocations(text):
    """Yield (start offset, remaining text) for each workq command call in `text`."""
    matches = list(COMMAND_RE.finditer(text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        yield match, text[match.end():end]


def _parse_command(tokens, commands, where):
    """Return (problems, command name) for one workq call's argument words."""
    problems = []
    if not tokens:
        return problems, None
    if tokens[0].startswith("-"):
        for token in tokens:
            option = token.split("=", 1)[0]
            if option not in GLOBAL_OPTIONS:
                problems.append(f"{where}: workq has no option {option!r}")
        return problems, None

    name = tokens[0]
    if name not in commands:
        if name in PLANNED:
            return problems, name
        return [f"{where}: unknown workq command {name!r}"], name

    command = commands[name]
    node = command
    action = None
    action_name = None
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if node["actions"] and action is None:
            if not token.startswith("-"):
                actions = {item["name"]: item for item in node["actions"]}
                if token in actions:
                    action = actions[token]
                    action_name = token
                    node = action
                    index += 1
                    continue
                problems.append(f"{where}: workq {name} has no action {token!r}")
                index += 1
                continue
        if token.startswith("-"):
            option_name = token.split("=", 1)[0]
            options = {option["name"]: option for option in node["options"]}
            if option_name not in options:
                context = f"workq {name}" + (f" {action_name}" if action_name else "")
                problems.append(f"{where}: {context} has no option {option_name!r}")
                index += 1
                continue
            if ("=" not in token and options[option_name]["takes_value"]
                    and index + 1 < len(tokens)):
                index += 2
            else:
                index += 1
        else:
            index += 1
    return problems, name


def _paragraph_at(lines, number):
    """Return the lines of the blank-line block containing 1-based `number`."""
    index = number - 1
    if index < 0 or index >= len(lines):
        return []
    start = index
    while start > 0 and lines[start - 1].strip():
        start -= 1
    end = index
    while end + 1 < len(lines) and lines[end + 1].strip():
        end += 1
    return lines[start:end + 1]


def _section_at(lines, number):
    """Return the lines of the section containing 1-based `number`."""
    index = number - 1
    start = index
    while start > 0 and not HEADING_RE.match(lines[start]):
        start -= 1
    end = index + 1
    while end < len(lines) and not HEADING_RE.match(lines[end]):
        end += 1
    return lines[start:end]


def _workq_context(lines, number):
    """Whether a standalone option on this line is describing a workq command."""
    paragraph = "\n".join(_paragraph_at(lines, number))
    if re.search(r"\bworkq\b", paragraph):
        return True
    # A later paragraph in a workq section can talk about an option without repeating the command.
    # Do not treat options of other programs (gpg, security, git, ...) in the same section as workq's.
    if re.search(r"\b(?:gpg|security|git|gh|uv|pip|python3?|tests\.parallel)\b", paragraph):
        return False
    return bool(re.search(r"\bworkq\b", "\n".join(_section_at(lines, number))))


def _slug(title):
    """GitHub-style heading anchor for `title`."""
    title = re.sub(r"`([^`]*)`", r"\1", title)
    title = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", title)
    title = re.sub(r"<[^>]+>", "", title)
    title = title.strip().lower()
    title = re.sub(r"[^\w\s-]", "", title)
    return re.sub(r"\s+", "-", title)


def _headings(path):
    _, text, _ = _markdown_text(path)
    seen = {}
    found = set()
    for line in text.splitlines():
        match = HEADING_RE.match(line)
        if not match:
            continue
        slug = _slug(match.group(2))
        if slug in seen:
            seen[slug] += 1
            slug = f"{slug}-{seen[slug]}"
        else:
            seen[slug] = 0
        found.add(slug)
    return found


class DocsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commands, cls.option_names = _catalog()

    def test_commands_actions_and_options_in_code_exist(self):
        problems = []
        for path in DOC_FILES:
            rel = path.relative_to(ROOT).as_posix()
            lines, _, _ = _markdown_text(path)
            for number, snippet, kind in _snippets(path):
                matches = list(_invocations(snippet))
                if matches:
                    for match, rest in matches:
                        where = f"{rel}:{number}"
                        try:
                            tokens = _tokens(rest)
                        except ValueError as error:
                            problems.append(f"{where}: cannot read workq command: {error}")
                            continue
                        found, _ = _parse_command(tokens, self.commands, where)
                        problems.extend(found)
                    continue
                if kind != "span" or not snippet.lstrip().startswith("--"):
                    continue
                if not _workq_context(lines, number):
                    continue
                try:
                    tokens = _tokens(snippet)
                except ValueError:
                    continue
                for token in tokens:
                    if not token.startswith("--"):
                        continue
                    option = token.split("=", 1)[0]
                    if option not in self.option_names:
                        problems.append(f"{rel}:{number}: unknown workq option {option!r}")
        self.assertFalse(problems, "\n".join(problems))

    def test_planned_commands_are_not_built_and_are_still_mentioned(self):
        mentioned = set()
        for path in DOC_FILES:
            for _, snippet, _ in _snippets(path):
                for _, rest in _invocations(snippet):
                    try:
                        tokens = _tokens(rest)
                    except ValueError:
                        continue
                    if tokens and not tokens[0].startswith("-"):
                        mentioned.add(tokens[0])
        problems = []
        for name in sorted(PLANNED):
            if name in self.commands:
                problems.append(f"PLANNED lists {name!r}, but workq now builds that command")
            if name not in mentioned:
                problems.append(f"PLANNED lists {name!r}, but no doc mentions `workq {name}`")
        self.assertFalse(problems, "\n".join(problems))

    def test_relative_links_and_headings_exist(self):
        problems = []
        heading_cache = {}
        for path in DOC_FILES:
            rel = path.relative_to(ROOT).as_posix()
            _, text, _ = _markdown_text(path)
            plain = _mask_inline(text)
            for number, line in enumerate(plain.splitlines(), 1):
                for match in LINK_RE.finditer(line):
                    target = match.group(1).strip("<>")
                    if not target or target.startswith(("#", "/", "//")):
                        if target.startswith("#"):
                            local = target[1:]
                            if local not in _headings(path):
                                problems.append(
                                    f"{rel}:{number}: heading #{local} does not exist")
                        continue
                    if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target):
                        continue
                    path_part, _, anchor = target.partition("#")
                    path_part = unquote(path_part)
                    anchor = unquote(anchor)
                    destination = (path.parent / path_part).resolve()
                    try:
                        destination.relative_to(ROOT)
                    except ValueError:
                        problems.append(
                            f"{rel}:{number}: relative link {target!r} leaves the repo")
                        continue
                    if not destination.is_file():
                        problems.append(
                            f"{rel}:{number}: relative link {target!r} has no file")
                        continue
                    if anchor and destination.suffix.lower() == ".md":
                        if destination not in heading_cache:
                            heading_cache[destination] = _headings(destination)
                        if anchor not in heading_cache[destination]:
                            problems.append(
                                f"{rel}:{number}: relative link {target!r} has no heading "
                                f"#{anchor}")
        self.assertFalse(problems, "\n".join(problems))


if __name__ == "__main__":
    unittest.main()
