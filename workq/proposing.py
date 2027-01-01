"""Suggest tasks as a GitHub issue without publishing them to TASKS.md."""
import hashlib
import re
from dataclasses import dataclass

from workq import publishing, templates
from workq.claims import ClaimsError, Queue
from workq.completed import COMPLETED
from workq.github import GitHubError, Issues
from workq.tasks import parse_tasks, shorten

MARKER = re.compile(r"^\[workq-proposal ([0-9a-f]{12})\] ")
_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


class ProposeError(ClaimsError):
    """The tasks cannot be proposed as things stand. No issue was opened."""


@dataclass(frozen=True)
class Proposed:
    number: int
    already: bool
    edited: bool
    count: int
    closed: bool = False


@dataclass(frozen=True)
class ProposalSummary:
    number: int
    title: str
    author: str
    may_write: bool | None


def propose(repo, source):
    """Open one issue holding the boxes in `source`, or return the one already open."""
    text, incoming = _checked_source(repo, source)
    issues = Issues(repo)
    _check_issues_enabled(issues)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    marker = f"[workq-proposal {digest}] "
    title = marker + shorten(incoming[0].task.text, 60)
    try:
        open_issues = issues.list_open()
    except GitHubError as error:
        raise _translate(error) from error
    existing = next((issue for issue in open_issues if issue.title.startswith(marker)), None)
    if existing is None:
        existing = next((issue for issue in open_issues if same_text(issue.body, text)), None)
    if existing is not None:
        return Proposed(existing.number, already=True, edited=not same_text(existing.body, text),
                        count=len(incoming))
    try:
        closed_issues = issues.list_closed(f"workq-proposal {digest} in:title")
    except GitHubError as error:
        raise _translate(error) from error
    closed = next((issue for issue in closed_issues if issue.title.startswith(marker)), None)
    if closed is not None:
        return Proposed(closed.number, already=True, edited=False, count=len(incoming),
                        closed=True)
    try:
        number = issues.create(title, text)
    except GitHubError as error:
        raise _translate(error) from error
    return Proposed(number, already=False, edited=False, count=len(incoming))


def list_proposals(repo):
    """Return the open issues that look like workq proposals."""
    issues = Issues(repo)
    _check_issues_enabled(issues)
    try:
        open_issues = issues.list_open()
    except GitHubError as error:
        raise _translate(error) from error
    summaries = []
    access_cache = {}
    for issue in sorted((item for item in open_issues if MARKER.match(item.title)),
                        key=lambda item: item.number):
        if issue.author not in access_cache:
            try:
                access_cache[issue.author] = issues.may_write(issue.author)
            except GitHubError:
                access_cache[issue.author] = None
        summaries.append(ProposalSummary(
            issue.number, safe_line(issue.title), safe_line(issue.author),
            access_cache[issue.author]))
    return summaries


def proposal_issue(repo, number):
    """Return proposal issue `number` and whether its author may write to the repo."""
    issues = Issues(repo)
    _check_issues_enabled(issues)
    try:
        issue = issues.get(number)
    except GitHubError as error:
        raise _translate(error) from error
    if not MARKER.match(issue.title):
        raise ProposeError(f"issue #{number} is not a workq proposal")
    try:
        may_write = issues.may_write(issue.author)
    except GitHubError:
        may_write = None
    return issue, may_write


def show_proposal(repo, number):
    """Return the safely displayed boxes of proposal issue `number`."""
    issue, _ = proposal_issue(repo, number)
    return safe_body(issue.body)


def same_text(one, two):
    """Whether two Markdown texts differ in nothing but line endings or a final newline."""
    return normalize_text(one) == normalize_text(two)


def normalize_text(value):
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    return text.rstrip("\n")


def access_label(may_write):
    return {True: "has write access", False: "no write access",
            None: "write access unknown"}[may_write]


def safe_line(value):
    """Text from GitHub with every control character replaced, for one terminal line."""
    return _UNSAFE.sub(" ", str(value))


def safe_body(value):
    """Text from GitHub with control characters replaced, keeping line breaks."""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(safe_line(line) for line in text.split("\n"))


def _checked_source(repo, source):
    queue = Queue(repo)
    snapshot = queue.load()
    config = queue.config(snapshot)
    target = queue.default_branch() if config is None else config["target"]
    if target is None:
        raise ProposeError("no work is offered: the target in .workq/config.json is null")
    text = publishing._read_source(source)
    incoming, local_errors = publishing._incoming(text, None)
    if not incoming and not local_errors:
        raise ProposeError(f"no unchecked boxes in {source}")
    template = templates.load(queue)
    base_commit, target_text = queue.read_branch(target)
    completed_text = queue.read_file(base_commit, COMPLETED) or ""
    existing = parse_tasks(target_text)
    completed = parse_tasks(completed_text)
    target_errors = (publishing._validate_target(incoming, snapshot, existing, completed)
                     if incoming else [])
    form_errors = publishing._form_errors(template, incoming)
    errors = sorted(set(local_errors + target_errors + form_errors), key=publishing._line_number)
    if errors:
        raise ProposeError("\n".join(errors))
    return text, incoming


def _check_issues_enabled(issues):
    try:
        enabled = issues.has_issues()
    except GitHubError:
        enabled = None
    if enabled is False:
        raise ProposeError("issues are turned off for this repository; enable them on GitHub")


def _translate(error):
    text = str(error).lower()
    if (any(part in text for part in ("issues are disabled", "issues are turned off",
                                      "has issues disabled", "issues are not enabled",
                                      "issue creation is disabled"))
            or "issue" in text and ("disabled" in text or "turned off" in text)):
        return ProposeError("issues are turned off for this repository; enable them on GitHub")
    return error
