"""Set a repo up for workq, as the maintainer.

Like opening a sprint, this is a list of steps whose results can be seen on the remote. Planning
looks at the remote and lists the steps still missing, so running it again finishes an interrupted
setup. Nothing in the clone's working tree, index or branches is touched.
"""
import functools
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from workq import settings
from workq.access import admin_needed
from workq.claims import ClaimsError
from workq.github import NotOffered, standard_protection

IGNORE = ".gitignore"
IGNORED = "/.workers/"
# Where each file goes in the repo, and where it is in workq's docs/.
STARTERS = {
    "TASKS.md": "quickstart/TASKS.md",
    "docs/CLAIMS.md": "CLAIMS.md",
    "docs/BOOTSTRAP.md": "BOOTSTRAP.md",
    ".claude/agents/workq-worker.md": "quickstart/workq-worker.md"}
_BRANCH = "workq-init/"
_MESSAGE = "Set up workq"
# Rules that refuse a plain push, which is what a claim is.
_NO_PUSH = {"pull_request", "update", "required_status_checks", "merge_queue"}


class SetupError(ClaimsError):
    """The repo cannot be set up as things stand."""


@dataclass
class Step:
    text: str  # what it will do
    run: Callable  # does it, and returns None or something to tell the maintainer


@dataclass
class Plan:
    default: str
    steps: list = field(default_factory=list)
    done: list = field(default_factory=list)  # what is already as it should be
    notes: list = field(default_factory=list)  # what the maintainer should know
    pr: int | None = None  # an open pull request that adds the files


def starter_files():
    """Return the text of each starter file, by its path in a repo."""
    package = Path(__file__).parent
    # An installed workq has its own copy. A checkout has the originals.
    source = next((directory for directory in (package / "starter", package.parent / "docs")
                   if (directory / "CLAIMS.md").exists()), None)
    if source is None:
        raise SetupError("this installation of workq lacks its starter files; install it again")
    return {path: (source / name).read_text(encoding="utf-8") for path, name in STARTERS.items()}


def plan_setup(queue, pulls, github):
    """Check everything that setting up needs, and return a Plan of what is missing."""
    if not github.is_admin():
        raise SetupError(admin_needed("setting up"))
    _git(queue.repo, "var", "GIT_COMMITTER_IDENT")  # commits need a name and an email address
    plan = Plan(github.default_branch())
    default = plan.default
    if queue.branch == default:
        raise SetupError(f"{default} is the default branch, but workq keeps its claims there; "
                         "choose another default branch on GitHub")
    base = queue.fetch_branch(default) if queue.has_branch(default) else None
    if base is None and (_git(queue.repo, "ls-files").stdout
                         or _git(queue.repo, "rev-parse", "--verify", "--quiet", "HEAD",
                                 ok=(0, 1)).returncode == 0):
        raise SetupError("the repo on GitHub is empty, but this clone has commits or staged files; "
                         f"commit and push them to {default} first")

    try:
        report, offered = github.protection_report(default), True
    except NotOffered:
        report, offered = None, False
    rules = _rules(github, default)
    _plan_files(plan, queue, pulls, base, direct=base is None or report is None and not rules)
    _suggest_lead(plan, queue, base)
    queue_rules = _rules(github, queue.branch)
    _plan_queue(plan, queue, queue_rules)
    if not offered:
        plan.notes.append(_not_offered(default, queue.branch))
        return plan
    if report is None and "pull_request" not in rules:
        plan.steps.append(Step(
            f"protect {default}: require a pull request for every change, also from admins, and "
            "block force pushes and deletion", functools.partial(
                _protect, github, default, True, _not_offered(default, queue.branch))))
    elif "pull_request" in rules or "required_pull_request_reviews" in report:
        plan.done.append(f"{default} is protected and requires pull requests")
    else:
        plan.done.append(f"{default} is protected")
        plan.notes.append(f"the protection of {default} does not require pull requests, so anyone "
                          "who can claim a task can also push there. workq leaves your settings "
                          "alone; change them on GitHub")
    _plan_queue_protection(plan, queue, github, queue_rules)
    return plan


def _suggest_lead(plan, queue, base):
    text = None if base is None else _read(queue, base, settings.REPO_PATH)
    if text is None or settings.lead_in(text) is None:
        plan.notes.append(f"to keep a lead's commands to the leads, add to {settings.REPO_PATH} "
                          f"on {plan.default} a [lead] table with logins = [\"YOUR-LOGIN\"]. "
                          "workq does not write it. It prevents mistakes and is not protection")


def _plan_files(plan, queue, pulls, base, direct):
    default = plan.default
    files, new = {}, []
    for path, content in starter_files().items():
        there = None if base is None else _read(queue, base, path)
        if there is None:
            files[path] = content
            new.append(path)
        elif path != "TASKS.md" and there.splitlines() != content.splitlines():
            plan.notes.append(f"{path} is not the same as in this version of workq. It stays as "
                              "it is")
    ignore = "" if base is None else _read(queue, base, IGNORE) or ""
    if not {line.strip().strip("/") for line in ignore.splitlines()} & {".workers"}:
        ending = "\r\n" if "\r\n" in ignore else "\n"
        gap = ending if ignore and not ignore.endswith("\n") else ""
        files[IGNORE] = f"{ignore}{gap}{IGNORED}{ending}"
    if not files:
        plan.done.append(f"{default} has the starter files")
        return
    plan.pr = None if direct else pulls.open_under(_BRANCH)
    if plan.pr:
        plan.done.append(f"PR {plan.pr} adds the starter files")
        return
    top = _git(queue.repo, "rev-parse", "--show-toplevel").stdout.rstrip("\n")
    unpushed = [path for path in new if os.path.lexists(os.path.join(top, path))]
    if unpushed:
        raise SetupError(f"this checkout has {', '.join(unpushed)}, but {default} on GitHub does "
                         f"not. Get your version into {default} first, or move it away to get "
                         "the starter file")
    # Made now, because Git refuses files that cannot be added, such as one in place of docs/.
    if base is None:
        commit = queue.commit_root(files, _MESSAGE)
    else:
        commit = queue.commit(base, files, _MESSAGE)
    names = ", ".join(new)
    if IGNORE in files:
        names += f"{' and ' if new else ''}a line for {IGNORED} in {IGNORE}"
    if direct:
        plan.steps.append(Step(f"push to {default}: {names}",
                               functools.partial(_push_files, queue, commit, default)))
    else:
        plan.steps.append(Step(f"open a pull request to {default} that adds {names}",
                               functools.partial(_propose, plan, queue, pulls, base, files,
                                                 commit, names)))


def _push_files(queue, commit, default):
    queue.push_branch(commit, default)
    return f"{default} on GitHub has new files; run `git pull` to get them"


def _propose(plan, queue, pulls, base, files, commit, names):
    # Named after the commit it starts from, so a later run never meets the branch of an older one.
    branch = _BRANCH + base[:12]
    if queue.has_branch(branch):
        # An earlier run stopped before it opened the pull request.
        pushed = queue.fetch_branch(branch)
        if not queue.same_files(commit, pushed):
            queue.push_branch(queue.commit(base, files, _MESSAGE, [pushed]), branch)
    else:
        queue.push_branch(commit, branch)
    plan.pr = pulls.create(branch, plan.default, _MESSAGE,
                           f"Adds {names}, so that agents can work on this repo with "
                           "[workq](https://github.com/scottvr/workq). No existing file is "
                           "replaced.\n")


def _plan_queue(plan, queue, rules):
    blocking = sorted(rules & _NO_PUSH)
    if blocking:
        raise SetupError(f"a ruleset stops pushes to {queue.branch}, which is how tasks are "
                         f"claimed ({', '.join(blocking)}). Exclude that branch from it on GitHub")
    if queue.has_branch(queue.branch):
        plan.done.append(f"{queue.branch} exists")
        return

    def create():
        queue.push_branch(queue.commit_root({}, "Start work queue"), queue.branch)
    plan.steps.append(Step(f"create {queue.branch}, the branch that holds claims", create))


def _plan_queue_protection(plan, queue, github, rules):
    branch = queue.branch
    report = github.protection_report(branch)
    if report is None and not {"deletion", "non_fast_forward"} <= rules:
        plan.steps.append(Step(f"protect {branch}: block force pushes and deletion",
                               functools.partial(_protect, github, branch, False,
                                                 _not_offered(plan.default, branch))))
        return
    report = report or {}
    if ("required_pull_request_reviews" in report or "required_status_checks" in report
            or report.get("lock_branch", {}).get("enabled")):
        raise SetupError(f"the protection of {branch} stops pushes, which is how tasks are "
                         "claimed. On GitHub, turn off required pull requests, required status "
                         "checks and the lock for it")
    plan.done.append(f"{branch} is protected")
    if any(report.get(name, {}).get("enabled") for name in ("allow_force_pushes",
                                                            "allow_deletions")):
        plan.notes.append(f"the protection of {branch} allows force pushes or deletion, which can "
                          "lose claims. workq leaves your settings alone; change them on GitHub")


def _protect(github, branch, pull_requests, not_offered):
    try:
        github.protect(branch, standard_protection(pull_requests))
    except NotOffered:
        return f"{branch} was not protected: {not_offered}"


def _not_offered(default, queue):
    return ("GitHub has no branch protection for this repo on its current plan. workq works "
            f"without it, but nothing stops a mistaken push to {default}, which is where workers "
            f"get their instructions, or a force push that loses claims on {queue}. If you "
            "upgrade the plan or make the repo public, run `workq init` again")


def _rules(github, branch):
    return {rule["type"] for rule in github.rules(branch)}


def _read(queue, commit, path):
    try:
        return queue.read_file(commit, path)
    except UnicodeDecodeError:
        raise SetupError(f"{path} is not UTF-8 text") from None


def _git(directory, *args, ok=(0,)):
    result = subprocess.run(["git", "-C", directory, *args], stdin=subprocess.DEVNULL,
                            capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode not in ok:
        raise SetupError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result
