"""Gather what a maintainer needs to judge a pull request, without changing anything."""
import locale
import os
import re
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from workq import floors
from workq.claims import ClaimsError, Queue
from workq.github import CheckResult, GitHubError, PullRequests
from workq.tasks import matching, parse_tasks

_TASK_ID = re.compile(r"wq-[0-9a-f]{8}")
# How much of a test's output the report shows: the last lines, each cut to a length.
_PASSED_LINES = 5
_FAILED_LINES = 40
_LINE_CHARACTERS = 500


class ReviewError(ClaimsError):
    """The pull request or task to review cannot be found."""


@dataclass
class Merge:
    clean: bool | None = None
    conflicts: list[str] = field(default_factory=list)

    def to_data(self):
        return {"clean": self.clean, "conflicts": list(self.conflicts)}


@dataclass
class TestRun:
    command: str
    exit_code: int | None
    output: str
    seconds: float | None = None
    log: str | None = None  # the file that has the whole output

    def to_data(self):
        return {"command": self.command, "exit_code": self.exit_code, "output": self.output,
                "seconds": self.seconds, "log": self.log}


@dataclass
class Review:
    number: int
    state: str | None = None
    branch: str | None = None
    target: str | None = None
    task_id: str | None = None
    heading: list[str] | None = None
    task_text: str | None = None
    worker: str | None = None
    attempt: str | None = None
    files: list[str] | None = None
    checks: list[CheckResult] | None = None
    report: str | None = None
    merge: Merge = field(default_factory=Merge)
    target_moved: bool | None = None
    warnings: list[str] = field(default_factory=list)
    test: TestRun | None = None
    diff: str | None = None
    errors: list[str] = field(default_factory=list)

    def to_data(self):
        task = None
        if self.task_id or self.task_text is not None:
            task = {"id": self.task_id, "heading": self.heading, "text": self.task_text}
        checks = None
        if self.checks is not None:
            checks = [{"name": check.name, "result": check.result, "url": check.url}
                      for check in self.checks]
        return {
            "number": self.number,
            "state": self.state,
            "branch": self.branch,
            "target": self.target,
            "task": task,
            "worker": self.worker,
            "attempt": self.attempt,
            "files": self.files,
            "checks": checks,
            "report": self.report,
            "merge": self.merge.to_data(),
            "target_moved_since_checks": self.target_moved,
            "warnings": list(self.warnings),
            "test": self.test and self.test.to_data(),
            "diff": self.diff,
            "errors": list(self.errors),
        }


def review(repo, pull, *, diff=False, test_command=None):
    """Return a Review of pull request `pull` (a number or task ID) in the clone at `repo`."""
    queue = Queue(repo)
    pulls = PullRequests(repo)
    result = Review(number=0)
    try:
        snapshot = queue.load()
        claims = snapshot.claims
    except ClaimsError as error:
        claims = {}
        result.errors.append(f"queue: {error}")

    claim = None
    if re.fullmatch(r"[1-9][0-9]*", str(pull)):
        result.number = int(pull)
    elif _TASK_ID.fullmatch(str(pull)):
        claim = claims.get(str(pull))
        if claim is None:
            raise ReviewError(f"no task {pull} is known")
        number = _number_for_task(pulls, claim)
        if number is None:
            raise ReviewError(f"no pull request is recorded for {pull}")
        result.number = number
    else:
        raise ReviewError(f"not a pull request number or task ID: {pull!r}")

    core = None
    try:
        core = pulls.get(result.number)
    except GitHubError as error:
        result.errors.append(f"pull request: {error}")

    if claim is None and claims:
        claim = _claim_for_pull(claims.values(), result.number, core)
    if claim is not None:
        result.task_id = claim.task
        result.heading = list(claim.heading)
        result.task_text = claim.text
        result.worker = claim.worker
        result.attempt = claim.attempt
    else:
        result.warnings.append("no task record belongs to this pull request")
    if core:
        result.state = core.state
        result.branch = core.branch
        result.target = core.base
    elif claim:
        result.state = claim.state
        result.branch = claim.branch
        result.target = claim.target or queue.default_branch()
    else:
        result.branch = None
        result.target = None

    if core:
        result.report = _find_report(core.comments, result.task_id, result.attempt)

    try:
        result.files = list(pulls.files(result.number))
    except GitHubError as error:
        result.errors.append(f"files: {error}")
    try:
        result.checks = list(pulls.checks(result.number))
    except GitHubError as error:
        result.errors.append(f"checks: {error}")

    if result.branch and result.target:
        fork = bool(core and core.fork)
        git = _inspect_git(repo, result, claim, diff, test_command, fork)
        result.merge = git["merge"]
        if result.merge.clean is False:
            result.warnings.append(
                "this pull request conflicts with its target; GitHub does not run checks on it "
                "until the conflict is solved")
        result.target_moved = git["target_moved"]
        result.diff = git["diff"]
        result.test = git["test"]
        result.errors += git["errors"]
        if result.files is None and git["files"] is not None:
            result.files = git["files"]
        if git["tasks_warning"]:
            result.warnings.append("changes boxes in TASKS.md other than its own")
        if git["version_warning"]:
            result.warnings.append(git["version_warning"])
        files_for_warnings = result.files or []
        _file_warnings(files_for_warnings, result.warnings)
    elif diff or test_command is not None:
        result.errors.append("merge: the branch or target branch is unknown")
        if diff:
            result.errors.append("diff: the branch or target branch is unknown")

    return result


def _number_for_task(pulls, claim):
    if claim.pr is not None:
        return claim.pr
    try:
        results = pulls.results()
    except GitHubError:
        return None
    candidates = [result for result in results
                  if result.branch == claim.branch or result.branch.startswith(f"workq/{claim.task}/")]
    if not candidates:
        return None
    return candidates[-1].number


def _claim_for_pull(claims, number, core):
    if core is not None and core.fork:
        return None
    best = None
    best_score = -1
    for claim in claims:
        branch_match = bool(core and claim.branch == core.branch)
        number_match = claim.pr == number
        if not (branch_match or number_match):
            continue
        score = int(branch_match) + int(number_match)
        if score > best_score:
            best, best_score = claim, score
    return best


def _find_report(comments, task_id, attempt):
    if not comments or not task_id or not attempt:
        return None
    markers = (f"Task: {task_id}", f"Attempt: {attempt}")
    for comment in reversed(comments):
        lines = [line.strip() for line in comment.splitlines()]
        if all(marker in lines for marker in markers):
            return comment.strip()
    for comment in reversed(comments):
        if task_id in comment and attempt in comment:
            return comment.strip()
    return None


def _file_warnings(files, warnings):
    if any(path.startswith(".github/") for path in files):
        warnings.append("changes .github/")
    if any(path == "AGENTS.md" or path.endswith("/AGENTS.md") for path in files):
        warnings.append("changes AGENTS.md")
    if any(path == "CLAUDE.md" or path.endswith("/CLAUDE.md") for path in files):
        warnings.append("changes CLAUDE.md")


def _inspect_git(repo, result, claim, want_diff, test_command, fork=False):
    """Fetch and merge the PR in a temporary checkout, and return what was found."""
    info = {"merge": Merge(), "target_moved": None, "diff": None, "test": None,
            "tasks_warning": False, "version_warning": None, "files": None, "errors": []}
    code, remote, err = _git(repo, "remote", "get-url", "origin")
    if code != 0:
        info["errors"].append(f"merge: no origin remote: {_clean(err)}")
        return info
    remote = remote.strip()
    with tempfile.TemporaryDirectory(prefix="workq-review-") as directory:
        code, _, err = _git(directory, "init", "--quiet")
        if code != 0:
            info["errors"].append(f"merge: cannot make a temporary checkout: {_clean(err)}")
            return info
        fetch = _fetch_review(directory, remote, result.branch, result.target, result.number,
                              fork)
        if fetch:
            info["errors"].append(f"merge: {fetch}")
            return info

        code, names, _ = _git(directory, "diff", "--name-only",
                              "review-target...review-head")
        if code == 0:
            info["files"] = _lines(names)

        info["target_moved"] = _target_moved(directory, result.checks)
        base = _tasks_at(directory, _base_ref(directory))
        info["tasks_warning"] = _tasks_warning(directory, claim, base)
        info["version_warning"] = _version_warning(claim, base)

        if want_diff:
            code, out, err = _git(directory, "diff", "review-target...review-head")
            if code == 0:
                info["diff"] = out
            else:
                info["errors"].append(f"diff: {_clean(err)}")

        code, _, err = _git(directory, "checkout", "--quiet", "review-target")
        if code != 0:
            info["errors"].append(f"merge: cannot check out target: {_clean(err)}")
            return info
        code, out, err = _git(
            directory, "-c", "user.name=workq", "-c", "user.email=workq@example.invalid",
            "-c", "commit.gpgsign=false", "merge", "--no-ff", "--no-edit",
            "-m", "Merge pull request for review", "review-head")
        if code == 0:
            info["merge"] = Merge(True, [])
        else:
            _, conflicts, _ = _git(directory, "diff", "--name-only", "--diff-filter=U")
            info["merge"] = Merge(False, _lines(conflicts))
            if not info["merge"].conflicts:
                info["errors"].append(f"merge: {_clean(err or out) or 'merge failed'}")

        if test_command is not None:
            if info["merge"].clean:
                info["test"] = _run_test(test_command, directory)
            else:
                info["test"] = TestRun(
                    test_command, None, "not run: the pull request does not merge cleanly")
    return info


def _run_test(command, directory):
    """Run `command` in `directory` and keep its whole output in a file outside the checkout."""
    descriptor, log = tempfile.mkstemp(prefix="workq-review-test-", suffix=".log")
    with os.fdopen(descriptor, "wb") as file:
        started = time.monotonic()
        code = subprocess.run(command, shell=True, cwd=directory, stdin=subprocess.DEVNULL,
                              stdout=file, stderr=subprocess.STDOUT).returncode
        seconds = round(time.monotonic() - started, 1)
    with open(log, encoding=locale.getpreferredencoding(False), errors="replace") as file:
        output = file.read()
    return TestRun(command, code, output, seconds, log)


def _fetch_review(directory, remote, branch, target, number, fork):
    code, _, err = _git(directory, "fetch", "--quiet", "--no-tags", remote,
                        f"refs/heads/{target}:refs/heads/review-target")
    if code != 0:
        return f"cannot fetch target {target}: {_clean(err)}"
    code, _, err = _git(directory, "fetch", "--quiet", "--no-tags", remote,
                        f"refs/pull/{number}/head:refs/heads/review-head")
    if code != 0:
        first = _clean(err)
        if fork:
            return f"cannot fetch pull request {number} from the fork: {first}"
        code, _, err = _git(directory, "fetch", "--quiet", "--no-tags", remote,
                            f"refs/heads/{branch}:refs/heads/review-head")
        if code != 0:
            return f"cannot fetch branch {branch}: {_clean(err) or first}"
    return None


def _target_moved(directory, checks):
    earliest = _earliest_check_start(checks)
    if earliest is None:
        return None
    code, out, _ = _git(directory, "show", "-s", "--format=%ct", "review-target")
    if code != 0 or not out.strip().isdigit():
        return None
    target_time = datetime.fromtimestamp(int(out.strip()), timezone.utc)
    return target_time > earliest


def _earliest_check_start(checks):
    if checks is None:
        return None
    times = []
    for check in checks:
        if not check.time:
            continue
        text = check.time.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        times.append(moment)
    return min(times) if times else None


def _base_ref(directory):
    """Return the commit that the pull request started from, or else its target."""
    code, out, _ = _git(directory, "merge-base", "review-target", "review-head")
    return out.strip() if code == 0 and out.strip() else "review-target"


def _version_warning(claim, base):
    """Say if the claim's workq is older than its task asks for. Only TASKS.md has the line."""
    if claim is None:
        return None
    own = matching(base, claim.task, list(claim.heading), claim.text)
    return floors.warning(floors.minimum(own[0]), claim) if own else None


def _tasks_warning(directory, claim, base):
    head = _tasks_at(directory, "review-head")
    if claim is not None:
        base = _without_own(base, claim)
        head = _without_own(head, claim)
    return Counter(_box_signature(box) for box in base) != Counter(
        _box_signature(box) for box in head)


def _tasks_at(directory, ref):
    code, out, _ = _git(directory, "show", f"{ref}:TASKS.md")
    if code != 0:
        return []
    return parse_tasks(out)


def _without_own(tasks, claim):
    matches = matching(tasks, claim.task, list(claim.heading), claim.text)
    if not matches:
        return tasks
    own = matches[0]
    return [task for task in tasks if task is not own]


def _box_signature(task):
    return (tuple(task.heading), task.text, task.checked, task.id)


def _git(directory, *args):
    result = subprocess.run(
        ["git", "-C", str(directory), *args], stdin=subprocess.DEVNULL, capture_output=True,
        text=True, errors="replace",
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    return result.returncode, result.stdout, result.stderr


def _clean(text):
    return " ".join(text.strip().split())[:300]


def _lines(text):
    return [line for line in text.splitlines() if line]


def format_review(result):
    """Return the human-readable report for `result`."""
    lines = []
    where = ""
    if result.branch or result.target:
        where = f" {result.branch or '?'} -> {result.target or '?'}"
    lines.append(f"PR {result.number}: {result.state or 'unknown'}{where}")
    if result.task_id is not None or result.task_text is not None:
        lines.append(f"Task: {result.task_id or 'unknown'}")
        if result.task_text:
            for line in result.task_text.splitlines():
                lines.append(f"  {line}")
    else:
        lines.append("Task: none")
    lines.append(f"Worker: {result.worker or 'unknown'}")
    lines.append(f"Attempt: {result.attempt or 'unknown'}")
    if result.files is None:
        lines.append("Files changed: could not read")
    elif not result.files:
        lines.append("Files changed: none")
    else:
        lines.append("Files changed:")
        lines += [f"  {path}" for path in result.files]
    if result.checks is None:
        lines.append("Checks: could not read")
    elif not result.checks:
        lines.append("Checks: none reported")
    else:
        lines.append("Checks:")
        for check in result.checks:
            suffix = f" ({check.url})" if check.url else ""
            lines.append(f"  {check.name}: {check.result}{suffix}")
    if result.report is not None:
        lines.append("Worker report:")
        lines += [f"  {line}" for line in result.report.splitlines()]
    elif result.errors and any(error.startswith("pull request:") for error in result.errors):
        lines.append("Worker report: could not read")
    else:
        lines.append("Worker report: none found")
    if result.merge.clean is None:
        lines.append("Merge: could not check")
    elif result.merge.clean:
        lines.append("Merge: clean")
    else:
        lines.append("Merge: conflict")
        if result.merge.conflicts:
            lines += [f"  {path}" for path in result.merge.conflicts]
        lines.append("GitHub does not run checks on a pull request that conflicts with its "
                     "target until the conflict is solved.")
    if result.target_moved is None:
        lines.append("Target moved since checks ran: unknown")
    else:
        lines.append("Target moved since checks ran: " + ("yes" if result.target_moved else "no"))
    for warning in result.warnings:
        lines.append(f"Warning: {warning}")
    if result.test is not None:
        if result.test.exit_code is None:
            lines.append(f"Test: {result.test.command} — {result.test.output}")
        else:
            lines += _test_lines(result.test)
    if result.diff is not None:
        lines.append("Diff:")
        lines.append(result.diff.rstrip("\n"))
    if result.errors:
        lines.append("Could not read:")
        lines += [f"  {error}" for error in result.errors]
    return "\n".join(lines)


def _test_lines(test):
    """Return whether the test passed, on one line, and then the end of its output."""
    verdict = "passed" if test.exit_code == 0 else "FAILED"
    lines = [f"Test: {test.command} — {verdict}, exit {test.exit_code}, in {test.seconds}s"]
    # Only "\n" ends a line here: any other break is a control character, and is shown as one.
    output = test.output.removesuffix("\n").split("\n") if test.output else []
    keep = _PASSED_LINES if test.exit_code == 0 else _FAILED_LINES
    shown, cut = [], 0
    for line in output[-keep:]:
        cut += max(0, len(line) - _LINE_CHARACTERS)
        end = " [cut]" if len(line) > _LINE_CHARACTERS else ""
        shown.append(f"  {_visible(line[:_LINE_CHARACTERS])}{end}")
    left_out = []
    if len(output) > keep:
        left_out.append(f"{len(output) - keep} earlier lines")
    if cut:
        left_out.append(f"{cut} characters of long lines")
    what = f"left out {' and '.join(left_out)}" if left_out else "nothing left out"
    if not output:
        what = "no output"
    return [*lines, f"  ({what}; the whole output is in {test.log})", *shown]


def _visible(text):
    """Return `text` with each control or invisible character written out, except tabs."""
    return "".join(character if character.isprintable() or character == "\t"
                   else character.encode("unicode_escape").decode("ascii") for character in text)
