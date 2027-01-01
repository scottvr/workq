"""Check the Markdown docs against the workq command catalog and against the files they link."""
import re
import shlex
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

from tests import test_changelog, test_choosing, test_publishing
from workq import working
from tests.repos import link_program
from workq import catalog, templates
from workq.claims import ORDERS
from workq.tasks import add_id, check_box, parse_tasks

ROOT = Path(__file__).resolve().parent.parent
DOC_FILES = [
    ROOT / "README.md",
    ROOT / "AGENTS.md",
    ROOT / "CONTRIBUTING.md",
    *sorted((ROOT / "docs").rglob("*.md")),
    ROOT / "workq" / "dashboard" / "README.md",
]

# Commands that the docs plan for but workq does not build yet. The test fails if one is built or
# if the docs stop mentioning it.
PLANNED = set()

# argparse gives every workq command and action these help options, and the top-level program
# also has --version, even though `workq commands --json` lists only subcommands and their options.
HELP_OPTIONS = {"-h", "--help"}
GLOBAL_OPTIONS = HELP_OPTIONS | {"--version"}

COMMAND_RE = re.compile(r"(?<![\w./:-])(?:python3?\s+-m\s+workq|workq)(?![\w./:-])")
OTHER_COMMAND_RE = re.compile(
    r"(?<![\w./:-])(?:git|gh|gpg|security|uv|pip|python3?|bash|sh|curl|cat|read|export)\b")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
LINK_RE = re.compile(
    r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\)", re.DOTALL)
REFERENCE_LINK_RE = re.compile(r"!?\[[^\]]+\]\[[^\]]*\]")
REFERENCE_DEF_RE = re.compile(r"^\s*\[[^\]]+\]:\s*\S+.*$", re.MULTILINE)


def _markdown_parts(text):
    """Split Markdown `text` into its original lines, fenced-blanked text, and fenced snippets.

    Fenced code keeps its original line numbers. A trailing backslash joins the next line, so an
    option on a continuation line belongs to the command above it.
    """
    lines = text.splitlines()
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
                    start, content = block[i]
                    while content.rstrip().endswith("\\") and i + 1 < len(block):
                        content = content.rstrip()[:-1] + " " + block[i + 1][1].lstrip()
                        i += 1
                    fenced.append((start, content))
                    i += 1
            plain.append("")
        elif in_fence:
            block.append((number, line))
            plain.append("")
        else:
            plain.append(line)
    if in_fence:
        for start, content in block:
            fenced.append((start, content))

    return lines, "\n".join(plain) + "\n", fenced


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


def _snippets_from_text(text):
    """Yield (line, text, kind) for inline spans and fenced-code logical lines."""
    _, plain, fenced = _markdown_parts(text)
    for number, line in fenced:
        yield number, line, "fence"
    for number, span in _inline_spans(plain):
        yield number, span, "span"


def _shell_tokens(text):
    """Split shell words after `workq`, stopping at shell operators."""
    words = shlex.split(text, comments=True, posix=True)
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
        found = set()
        for node in nodes:
            found.update(option["name"] for option in node["options"])
            found.update(options_of(node["actions"]))
        return found

    return commands, options_of(data["commands"])


def _invocations(text):
    """Yield (match, remaining text) for each workq command call in `text`."""
    matches = list(COMMAND_RE.finditer(text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        yield match, text[match.end():end]


def _parse_command(tokens, commands, where):
    """Return (problems, command name) for one workq call's argument words."""
    problems = []
    if not tokens:
        return problems, None
    if tokens[0] != "-" and tokens[0].startswith("-"):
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

    node = commands[name]
    action = None
    action_name = None
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if node["actions"] and action is None and not token.startswith("-"):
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
        if token != "-" and token.startswith("-"):
            option_name = token.split("=", 1)[0]
            if option_name in HELP_OPTIONS:
                index += 1
                continue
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


def _paragraph_bounds(lines, number):
    """Return the start and end indexes of the blank-line block around 1-based `number`."""
    index = number - 1
    if index < 0 or index >= len(lines):
        return 0, 0
    start = index
    while start > 0 and lines[start - 1].strip():
        start -= 1
    end = index + 1
    while end < len(lines) and lines[end].strip():
        end += 1
    return start, end


def _context_lines(lines, number):
    """Return the paragraph, or the single list item, containing 1-based `number`."""
    start, end = _paragraph_bounds(lines, number)
    index = number - 1
    markers = [i for i in range(start, end) if LIST_RE.match(lines[i])]
    if not markers:
        return lines[start:end]
    before = [i for i in markers if i <= index]
    if not before:
        return lines[start:markers[0]]
    item_start = before[-1]
    after = [i for i in markers if i > index]
    item_end = after[0] if after else end
    return lines[item_start:item_end]


def _shows_workq_command(block):
    """Whether a block shows a workq command, not merely the word in a path."""
    snippets = [snippet for _, snippet, _ in _snippets_from_text(block)]
    return any(any(True for _ in _invocations(snippet)) for snippet in snippets)


def _shows_other_command(block):
    """Whether a block shows a command of another program, such as python3 -m tests.mutants."""
    for _, snippet, _ in _snippets_from_text(block):
        without_workq = COMMAND_RE.sub(" ", snippet)
        if OTHER_COMMAND_RE.search(without_workq):
            return True
    return False


def check_commands(text, name="<document>", commands=None, option_names=None):
    """Return every problem with workq commands, actions and options shown in `text`."""
    if commands is None or option_names is None:
        default_commands, default_options = _catalog()
        commands = default_commands if commands is None else commands
        option_names = default_options if option_names is None else option_names
    all_options = option_names | GLOBAL_OPTIONS
    lines, _, _ = _markdown_parts(text)
    problems = []
    for number, snippet, kind in _snippets_from_text(text):
        invocations = list(_invocations(snippet))
        if invocations:
            for _, rest in invocations:
                where = f"{name}:{number}"
                try:
                    tokens = _shell_tokens(rest)
                except ValueError as error:
                    problems.append(f"{where}: cannot read workq command: {error}")
                    continue
                found, _ = _parse_command(tokens, commands, where)
                problems.extend(found)
            continue
        if kind != "span" or not snippet.lstrip().startswith("--"):
            continue
        block = "\n".join(_context_lines(lines, number))
        if not _shows_workq_command(block) or _shows_other_command(block):
            continue
        try:
            tokens = _shell_tokens(snippet)
        except ValueError:
            continue
        for token in tokens:
            if not token.startswith("--"):
                continue
            option = token.split("=", 1)[0]
            if option not in all_options:
                problems.append(f"{name}:{number}: unknown workq option {option!r}")
    return problems


def command_names(text):
    """Return every command name called as `workq NAME` or `python3 -m workq NAME` in `text`."""
    names = set()
    for _, snippet, _ in _snippets_from_text(text):
        for _, rest in _invocations(snippet):
            try:
                tokens = _shell_tokens(rest)
            except ValueError:
                continue
            if tokens and not tokens[0].startswith("-"):
                names.add(tokens[0])
    return names


def planned_problems(mentioned, commands, planned=PLANNED):
    """Return problems with the list of unbuilt commands, given those mentioned in the docs."""
    problems = []
    for name in sorted(planned):
        if name in commands:
            problems.append(f"PLANNED lists {name!r}, but workq now builds that command")
        if name not in mentioned:
            problems.append(f"PLANNED lists {name!r}, but no doc mentions `workq {name}`")
    return problems


def _slug(title):
    """GitHub-style heading anchor for `title`."""
    title = re.sub(r"`([^`]*)`", r"\1", title)
    title = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", title)
    title = re.sub(r"<[^>]+>", "", title)
    title = title.strip().lower()
    title = re.sub(r"[^\w\s-]", "", title)
    return re.sub(r"\s", "-", title)


def headings(text):
    """Return every GitHub-style heading anchor in Markdown `text`."""
    _, plain, _ = _markdown_parts(text)
    seen = {}
    found = set()
    for line in plain.splitlines():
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


def _line_at(text, offset):
    return text.count("\n", 0, offset) + 1


def check_links(text, path, root, name=None):
    """Return every problem with relative links shown in Markdown `text`.

    `path` says where the document lives so relative targets can be resolved; `root` is the
    repository boundary. The document itself need not exist on disk.
    """
    path = Path(path)
    root = Path(root).resolve()
    if name is None:
        name = path.name
    _, plain, _ = _markdown_parts(text)
    masked = _mask_inline(plain)
    problems = []
    reference_lines = set()
    for match in REFERENCE_DEF_RE.finditer(masked):
        reference_lines.add(_line_at(masked, match.start()))
    for match in REFERENCE_LINK_RE.finditer(masked):
        line = _line_at(masked, match.start())
        if line not in reference_lines:
            problems.append(
                f"{name}:{line}: reference-style link {match.group(0)!r} is not supported; "
                "use an inline link")
    for match in REFERENCE_DEF_RE.finditer(masked):
        line = _line_at(masked, match.start())
        problems.append(
            f"{name}:{line}: reference-style link definition {match.group(0).strip()!r} is "
            "not supported; use an inline link")

    heading_cache = {path.resolve(): headings(text)}
    for match in LINK_RE.finditer(masked):
        line = _line_at(masked, match.start())
        target = match.group(1).strip("<>")
        if not target:
            continue
        if target.startswith("#"):
            anchor = unquote(target[1:])
            if anchor not in heading_cache[path.resolve()]:
                problems.append(f"{name}:{line}: heading #{anchor} does not exist")
            continue
        if target.startswith(("/", "//")):
            continue
        if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target):
            continue
        path_part, _, anchor = target.partition("#")
        path_part = unquote(path_part)
        anchor = unquote(anchor)
        destination = (path.parent / path_part).resolve()
        try:
            destination.relative_to(root)
        except ValueError:
            problems.append(f"{name}:{line}: relative link {target!r} leaves the repo")
            continue
        if not destination.exists():
            problems.append(f"{name}:{line}: relative link {target!r} has no file or folder")
            continue
        if anchor and destination.suffix.lower() == ".md":
            if destination not in heading_cache:
                heading_cache[destination] = headings(destination.read_text(encoding="utf-8"))
            if anchor not in heading_cache[destination]:
                problems.append(
                    f"{name}:{line}: relative link {target!r} has no heading #{anchor}")
    return problems


class CommandCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commands, cls.options = _catalog()

    def check(self, text):
        return check_commands(text, "doc.md", self.commands, self.options)

    def test_valid_commands_actions_options_and_help(self):
        text = (
            "`workq claim --worker ID`\n"
            "`workq sprint open NAME`\n"
            "`workq sprint close --test \"COMMAND\"`\n"
            "`workq prices set p m --input 1 --output 2 --cached-input`\n"
            "`workq claim --help` and `workq claim -h`\n"
            "`workq --help` and `workq --version`\n"
            "```sh\n"
            "workq check-backend --provider p \\\n"
            "  --model m --daily-usd 1 --per-task-usd 1\n"
            "```\n")
        self.assertEqual(self.check(text), [])

    def test_each_kind_of_bad_command_is_reported_with_file_and_line(self):
        cases = {
            "unknown command": ("`workq nonsense`", "unknown workq command 'nonsense'"),
            "unknown action": ("`workq sprint nonsense`", "has no action 'nonsense'"),
            "unknown option": ("`workq review --nonsense`", "has no option '--nonsense'"),
            "bad global option": ("`workq --nonsense`", "workq has no option '--nonsense'"),
            "continued option": (
                "```sh\nworkq check-backend --provider p \\\n  --nonsense v\n```",
                "has no option '--nonsense'"),
            "lone option": ("`workq watch` takes `--nonsense`.", "unknown workq option '--nonsense'"),
        }
        for label, (text, expected) in cases.items():
            with self.subTest(label):
                problems = self.check(text)
                self.assertTrue(problems, label)
                self.assertTrue(any(expected in problem for problem in problems), problems)
                self.assertTrue(any(problem.startswith("doc.md:") for problem in problems),
                                problems)

    def test_lone_options_need_a_workq_command_and_no_other_program(self):
        text = (
            "- Run `python3 -m tests.mutants --file x` on `workq/sprints.py`.\n"
            "- `workq status`\n"
            "- `--nonsense`\n"
            "- Use `workq status` and `python3 -m tests.mutants --file x` with `--nonsense`.\n"
        )
        self.assertEqual(self.check(text), [])
        self.assertEqual(self.check("- `workq status`\n- `--nonsense`\n"), [])
        self.assertEqual(self.check(text), [])


class LinkCheckTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "folder").mkdir()
        (self.root / "other.md").write_text("# Cats & dogs\n\n## Heading\n", encoding="utf-8")
        self.path = self.root / "doc.md"

    def check(self, text):
        return check_links(text, self.path, self.root, "doc.md")

    def test_valid_links_include_folders_and_github_heading_anchors(self):
        text = (
            "# Cats & dogs\n\n"
            "[folder](folder/)\n"
            "[other](other.md)\n"
            "[same](#cats--dogs)\n"
            "[other heading](other.md#cats--dogs)\n")
        self.assertEqual(self.check(text), [])

    def test_broken_file_heading_and_bad_slug_are_reported(self):
        text = (
            "# Cats & dogs\n\n"
            "[missing](nope.md)\n"
            "[heading](other.md#nope)\n"
            "[wrong slug](#cats-dogs)\n")
        problems = self.check(text)
        self.assertTrue(any("doc.md:3:" in p and "nope.md" in p for p in problems), problems)
        self.assertTrue(any("doc.md:4:" in p and "no heading" in p for p in problems), problems)
        self.assertTrue(any("doc.md:5:" in p and "cats-dogs" in p for p in problems), problems)

    def test_a_link_whose_text_runs_over_two_lines_is_checked(self):
        problems = self.check("[some\ntext](nope.md)\n")
        self.assertTrue(any("doc.md:1:" in p and "nope.md" in p for p in problems), problems)

    def test_reference_links_are_refused_with_a_clear_message(self):
        problems = self.check("[x][y]\n\n[y]: nope.md\n")
        self.assertTrue(any("reference-style" in p and p.startswith("doc.md:") for p in problems),
                        problems)

    def test_a_link_may_not_leave_the_repo(self):
        outside = self.root.parent / "outside-doc-test.md"
        outside.write_text("# Outside\n", encoding="utf-8")
        self.addCleanup(outside.unlink)
        problems = self.check("[outside](../outside-doc-test.md)\n")
        self.assertTrue(any("leaves the repo" in p for p in problems), problems)


class PlannedCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commands, _ = _catalog()

    def test_a_planned_command_that_is_built_is_reported(self):
        problems = planned_problems({"claim"}, self.commands, {"claim"})
        self.assertTrue(any("now builds" in p for p in problems), problems)

    def test_a_planned_command_that_is_no_longer_mentioned_is_reported(self):
        problems = planned_problems(set(), self.commands, {"later"})
        self.assertTrue(any("no doc mentions" in p for p in problems), problems)

    def test_a_planned_command_that_is_unbuilt_and_mentioned_passes(self):
        self.assertEqual(planned_problems({"later"}, self.commands, {"later"}), [])


class WorkerPromptTest(unittest.TestCase):
    """The prompt of `workq worker` and the one in docs/BOOTSTRAP.md say the same."""

    # How each part of the manual prompt begins. workq does 1 to 4 itself, and the other rules
    # are in `working.RULES`. A new part fails here until somebody decides which it is.
    PARTS = (
        "You are a workq worker", "The words MUST", "You are the worker.", "Nobody will choose",
        "**If the CLI", "**The branch you start", "**Heads up", "| Needed", "Never ask for", "1. **Set up.**",
        "2. **Look for your own", "3. **Claim.**", "4. **Work in isolation.**", "5. **Keep the",
        "6. **Verify.**", "7. **Submit.**", "8. **If you cannot", "Other workers might share",
        "Never push to", "A repo can name", "**Chat is not")

    def text(self):
        return (ROOT / "docs" / "BOOTSTRAP.md").read_text(encoding="utf-8")

    def test_every_rule_given_to_the_agent_is_in_the_manual_prompt(self):
        text = " ".join(self.text().split())
        missing = [rule for rule in working.RULES + working.FEEDBACK_RULES if " ".join(rule.split()) not in text]
        self.assertEqual(missing, [], "change working.RULES as docs/BOOTSTRAP.md changed")

    def test_the_manual_prompt_has_no_part_that_nobody_has_looked_at(self):
        prompt = self.text().partition("\n## Prompt\n")[2].partition("\n## Look for feedback")[0]
        parts = [part.strip() for part in re.split(r"\n\n(?=\S)", prompt) if part.strip()]
        unknown = [part[:60] for part in parts if not part.startswith(self.PARTS)]
        self.assertEqual(unknown, [], "decide whether working.RULES needs it, then list it here")


class DocsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commands, cls.option_names = _catalog()

    def test_commands_actions_and_options_in_code_exist(self):
        problems = []
        for path in DOC_FILES:
            rel = path.relative_to(ROOT).as_posix()
            problems.extend(check_commands(path.read_text(encoding="utf-8"), rel,
                                           self.commands, self.option_names))
        self.assertFalse(problems, "\n".join(problems))

    def test_planned_commands_are_not_built_and_are_still_mentioned(self):
        mentioned = set()
        for path in DOC_FILES:
            mentioned.update(command_names(path.read_text(encoding="utf-8")))
        problems = planned_problems(mentioned, self.commands)
        self.assertFalse(problems, "\n".join(problems))

    def test_relative_links_and_headings_exist(self):
        problems = []
        for path in DOC_FILES:
            rel = path.relative_to(ROOT).as_posix()
            problems.extend(check_links(path.read_text(encoding="utf-8"), path, ROOT, rel))
        self.assertFalse(problems, "\n".join(problems))


class StandingOrdersDocsTest(unittest.TestCase):
    def test_the_prompt_says_that_standing_orders_cannot_overrule_it(self):
        text = (ROOT / "docs" / "BOOTSTRAP.md").read_text(encoding="utf-8")
        self.assertIn(ORDERS, text)
        self.assertIn("cannot overrule either of them or give you permissions", text)


class IdCommentExampleTest(unittest.TestCase):
    def test_the_example_with_needs_and_steps_is_what_submit_writes(self):
        text = (ROOT / "docs" / "CLAIMS.md").read_text(encoding="utf-8")
        examples = [block for block in re.findall(r"```markdown\n(.*?)```", text, re.DOTALL)
                    if "Needs:" in block and "<!-- workq:" in block]
        self.assertEqual(len(examples), 1, "one example of a finished task with a Needs: line")
        example = examples[0]
        task, = parse_tasks(example)
        self.assertEqual((task.checked, task.needs, len(task.steps)),
                         (True, ("reader", "fixtures"), 2))
        claimed = example.replace("- [x]", "- [ ]", 1).replace(f" <!-- workq:{task.id} -->", "")
        before, = parse_tasks(claimed)
        self.assertEqual((before.checked, before.id, before.text), (False, None, task.text))
        locator = task.id, task.heading, task.text
        self.assertEqual(add_id(check_box(claimed, *locator), *locator), example)


class ChangelogEntriesTest(unittest.TestCase):
    def test_every_entry_here_can_be_read(self):
        try:
            test_changelog.script.read_entries(ROOT)
        except test_changelog.script.BadEntry as error:
            self.fail(f"fix these entries:\n{error}")

    def test_the_changelog_says_where_unreleased_changes_are(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        unreleased = text.partition("## Unreleased\n")[2].partition("\n## ")[0]
        self.assertIn("(changelog/)", unreleased)


class TaskTemplateExamplesTest(test_choosing.ChoosingTest):
    """The templates that the docs offer to copy, and this repo's own."""

    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", test_publishing.FAKE_GH)
        (self.bin / "gh.json").write_text('{"pulls": []}')

    def publish(self, task, *args):
        path = self.root / "task.md"
        path.write_text(task, encoding="utf-8", newline="\n")
        return self.workq("publish", str(path), "--dry-run", *args)

    def test_each_makes_a_task_once_its_hints_are_filled_in(self):
        self.tasks("- [ ] Existing.")
        for name in ("docs/quickstart/task-template.md",
                     "docs/quickstart/task-template-story.md", templates.TEMPLATE_PATH):
            with self.subTest(name=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.push("trunk", templates.TEMPLATE_PATH, text)
                task = re.sub(r"<!--.*?-->", "Something.", text)
                self.assertEqual(len(parse_tasks(task)), 1)
                code, _, err = self.publish(task, "--section", "Work")
                self.assertEqual((code, err), (0, ""))
                code, _, err = self.publish(text.replace("<!-- the", "Do <!-- the"),
                                            "--section", "Work")
                self.assertEqual(code, 1)
                self.assertIn("still has the template's hint", err)


class RuleWordsTest(unittest.TestCase):
    """Rules use the words of RFC 2119 in capitals, so that a doubt is never read as a ban."""

    INSTRUCTIONS = ("README.md", "AGENTS.md", "CONTRIBUTING.md", "workq-v0.md", "docs/BOOTSTRAP.md",
                    "docs/CLAIMS.md", "docs/FORK.md", "docs/HUMANS.md", "docs/LEAD.md",
                    "docs/quickstart/README.md")
    HISTORY = {"DOGFOOD.md", "workq-0.2.0-ARCHITECTURE.md"}  # records of what was, not rules

    @staticmethod
    def plain(path):
        """Return the text of `path` without code, which quotes other things."""
        lines, fence = [], None
        for line in path.read_text(encoding="utf-8").splitlines():
            mark = FENCE_RE.match(line)
            if mark and (fence is None or mark[1].startswith(fence)):
                fence = mark[1] if fence is None else None
            elif fence is None:
                lines.append(line)
        return re.sub(r"`[^`\n]*`", "`code`", "\n".join(lines))

    def found(self, pattern, path):
        text = self.plain(path)
        return [f"{path.name}: {text[max(0, match.start() - 50):match.end() + 30]!r}"
                for match in re.finditer(pattern, text)]

    def test_instructions_say_what_their_rule_words_mean(self):
        for name in self.INSTRUCTIONS:
            with self.subTest(name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertEqual(text.count(working.RULE_WORDS), 1)

    def test_instructions_have_rule_words_only_in_capitals(self):
        found = [problem for name in self.INSTRUCTIONS
                 for problem in self.found(r"\b(may|must|shall|should)\b", ROOT / name)]
        self.assertEqual(found, [], "use capitals for a rule, and might or can for a possibility")

    def test_no_document_says_may_not_in_lower_case(self):
        found = [problem for path in [*DOC_FILES, ROOT / "workq-v0.md"]
                 if path.name not in self.HISTORY
                 for problem in self.found(r"\bmay\s+not\b", path)]
        self.assertEqual(found, [], "say must not, might not, or what is so")

    def test_the_check_sees_prose_and_not_code(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as folder:
            path = Path(folder) / "page.md"
            path.write_text("You may\nnot. `may not`\n```\nmay not\n```\nMAY NOT\n",
                            encoding="utf-8")
            self.assertEqual(len(self.found(r"\bmay\s+not\b", path)), 1)


if __name__ == "__main__":
    unittest.main()
