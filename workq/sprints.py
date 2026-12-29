"""Open and close sprints, as described under "Sprints" in `workq-v0.md`.

Both are lists of steps whose results can be seen on the remote. Each run looks at the remote, skips
what is already there and does the rest, so running a command again finishes an interrupted one.
Nothing in the clone's working tree, index or branches is touched.
"""
import contextlib
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field

from workq.claims import CONFIG, ClaimsError, LostRace
from workq.github import PullRequests

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_PREFIX = "sprint/"


class SprintError(ClaimsError):
    """The sprint cannot be opened or closed as things stand."""


@dataclass
class Closing:
    """How far closing a sprint got. At most one of `unfinished` and `url` is set."""

    branch: str
    unfinished: list = field(default_factory=list)  # claims that still have to finish
    url: str | None = None  # the pull request, or None if there is nothing to deliver
    merged: bool = False


def open_sprint(queue, github, name, note=lambda message: None):
    """Open sprint `name` and return its branch. `note` is called with each thing worth telling."""
    branch = _PREFIX + name
    if not _NAME.fullmatch(name) or _git(queue.repo, "check-ref-format", f"refs/heads/{branch}",
                                         ok=(0, 1)).returncode:
        raise SprintError(f"not a sprint name: {name!r}; use letters, digits, '.', '_' and '-'")
    snapshot = queue.load()
    config = queue.config(snapshot)
    default = queue.default_branch()
    target = default if config is None else config["target"]
    if target == branch:
        if not queue.has_branch(branch):
            raise SprintError(f"{CONFIG} names {branch}, which does not exist")
        note(f"{branch} is already open")
        return branch
    if target not in (None, default):
        raise SprintError(f"{target} is open; close it before opening another sprint")
    if config and config.get("closing"):
        _check_closed(queue, github, snapshot, config["closing"], default, note)

    # Everything the steps need is checked before the first of them.
    start, _ = queue.read_branch(default)
    exists = queue.has_branch(branch)
    if (any(claim.target == branch for claim in snapshot.claims.values())
            or queue.has_branch(_side(branch)) or github.pulls_from(_side(branch))
            or exists and not _contains(queue.repo, start, queue.fetch_branch(branch))):
        raise SprintError(f"{branch} has been used before; choose another name")
    if not github.is_admin():
        raise SprintError("opening a sprint needs admin access to the GitHub repo, to protect its "
                          "branch")
    protection = github.protection(default)
    missing = github.rulesets(default) - github.rulesets(branch)
    if missing:
        raise SprintError(f"rulesets protect {default} but not {branch}: add {_PREFIX}* to "
                          f"ruleset {', '.join(map(str, sorted(missing)))} on GitHub")

    _create(queue, branch, start, default, note)
    if protection is None:
        note(f"{default} has no branch protection, so {branch} has none either")
    else:
        github.protect(branch, protection)
    _write_config(queue, config, {"target": branch}, f"Open {branch}")
    return branch


def close_sprint(queue, github, test, note=lambda message: None):
    """Close the open sprint, or go on closing it, and return a `Closing`.

    `test` is the shell command that runs the repo's tests. It never comes from the repo or the
    queue, because this machine runs it.
    """
    config = queue.config(queue.load())
    default = queue.default_branch()
    branch = config and (config["target"] or config.get("closing"))
    if not branch or branch == default:
        raise SprintError("no sprint is open")
    if not branch.startswith(_PREFIX):
        raise SprintError(f"the target, {branch}, is not a sprint")
    pulls = github.pulls_from(_side(branch))
    merged = next((pull for pull in pulls if pull["state"] == "MERGED"), None)
    if merged and config["target"] is None:
        return Closing(branch, url=merged["url"], merged=True)
    if not queue.has_branch(branch):
        raise SprintError(f"{branch} does not exist")
    _git(queue.repo, "var", "GIT_COMMITTER_IDENT")  # merging needs a name and an email address

    _write_config(queue, config, {"target": None, "closing": branch}, f"Close {branch}")
    # Loaded after that commit, so no claim made before it is missed and none can follow it.
    snapshot = queue.load()
    results = PullRequests(queue.repo, queue.remote)
    unfinished = _unfinished(snapshot, branch, results)
    if unfinished:
        return Closing(branch, unfinished)

    tip, base = queue.fetch_branch(branch), queue.fetch_branch(default)
    if _contains(queue.repo, base, tip):
        return Closing(branch)
    side = _side(branch)
    pushed = queue.fetch_branch(side) if queue.has_branch(side) else None
    with _checkout(queue.repo, pushed or tip) as directory:
        _merge(directory, tip, branch, f"Merge {branch} into {side}", branch, default)
        _merge(directory, base, default, f"Merge {default} into {branch}", branch, default)
        result = _git(directory, "rev-parse", "HEAD").stdout.strip()
        if result != pushed:
            note(f"running the tests on {branch} with {default}: {test}")
            status = subprocess.run(test, shell=True, cwd=directory,
                                    stdin=subprocess.DEVNULL).returncode
            if status:
                raise SprintError(f"the tests failed with status {status} on {branch} merged with "
                                  f"{default}; fix {branch} through a pull request, then run this "
                                  "again")
    if queue.fetch_branch(branch) != tip:
        raise SprintError(f"{branch} changed while its tests ran; run this again")
    if result != pushed:
        queue.push_branch(result, side)
    for pull in pulls:
        if pull["state"] == "OPEN":
            return Closing(branch, url=pull["url"])
    body = _describe(snapshot, branch, default, test, results)
    return Closing(branch, url=github.open_pull(side, default, f"Deliver {branch}", body))


def _side(branch):
    """The branch that delivers a sprint: the sprint merged with the default branch.

    The sprint branch is protected like the default branch, so the merge cannot be pushed to it.
    """
    return f"sprint-close/{branch.removeprefix(_PREFIX)}"


def _check_closed(queue, github, snapshot, last, default, note):
    """Raise unless the last sprint has closed, so that the default branch has what it did."""
    if _unfinished(snapshot, last, PullRequests(queue.repo, queue.remote)):
        raise SprintError(f"{last} still has unfinished claims; run `workq sprint close` again")
    pulls = github.pulls_from(_side(last))
    for pull in pulls:
        if pull["state"] == "OPEN":
            raise SprintError(f"{last} is not closed until its pull request is: {pull['url']}")
    if any(pull["state"] == "MERGED" for pull in pulls) or not queue.has_branch(last):
        return
    if pulls:
        note(f"{pulls[0]['url']} was closed without merging, so {default} lacks the work of {last}")
    elif not _contains(queue.repo, queue.fetch_branch(default), queue.fetch_branch(last)):
        raise SprintError(f"{last} has not been delivered; run `workq sprint close` again")


def _unfinished(snapshot, branch, results):
    """Return the claims on `branch` that are running or await review. A paused task has stopped."""
    return [claim for claim in snapshot.claims.values()
            if claim.target == branch and claim.state in ("claimed", "submitted")
            and not results.merged(claim)]


def _create(queue, branch, commit, default, note):
    """Start `branch` at `commit`, or move up one that an earlier run left behind.

    If that run got as far as protecting it, it cannot be moved or deleted, and stays where it is.
    Closing merges the rest, and tasks finished since then have records, so nobody repeats them.
    """
    if queue.has_branch(branch) and queue.fetch_branch(branch) == commit:
        return
    try:
        queue.push_branch(commit, branch)
    except ClaimsError:
        if not queue.has_branch(branch):
            raise
        note(f"{branch} was left by an earlier run and is protected, so it starts from an older "
             f"commit of {default}. Closing it merges the rest")


def _write_config(queue, seen, change, message):
    """Change the config from what it was when it was checked, however often the queue moves."""
    wanted = {**{name: value for name, value in (seen or {}).items() if name != "closing"},
              **change}
    while seen != wanted:
        snapshot = queue.load()
        if queue.config(snapshot) != seen:
            raise SprintError(f"{CONFIG} has just changed; run this again")
        try:
            return queue.write_config(snapshot, wanted, message)
        except LostRace:
            pass


@contextlib.contextmanager
def _checkout(repo, commit):
    """A temporary checkout of `commit` on no branch."""
    with tempfile.TemporaryDirectory(prefix="workq-sprint-") as parent:
        directory = os.path.join(parent, "checkout")
        _git(repo, "worktree", "add", "--quiet", "--detach", directory, commit)
        try:
            yield directory
        finally:
            _git(repo, "worktree", "remove", "--force", directory)


def _merge(directory, commit, name, message, branch, default):
    """Merge `commit`, the tip of `name`, into the checkout. Raises SprintError on a conflict."""
    merged = _git(directory, "merge", "--quiet", "--ff", "-m", message, commit, ok=(0, 1))
    if merged.returncode:
        files = _git(directory, "diff", "--name-only", "--diff-filter=U").stdout.split("\n")[:-1]
        if not files:
            raise SprintError(f"git merge failed: {merged.stderr.strip()}")
        raise SprintError(f"{name} conflicts in {', '.join(files)}; merge {default} into {branch} "
                          "through a pull request, then run this again")


def _describe(snapshot, branch, default, test, results):
    lines = [f"The work of `{branch}`, merged with `{default}`.", ""]
    lines += [f"- {claim.task}{f' (#{claim.pr})' if claim.pr else ''}: {claim.text[:100]}"
              for claim in snapshot.claims.values()
              if claim.target == branch and results.merged(claim)]
    return "\n".join([*lines, "", f"`{test}` passed on the result.", ""])


def _contains(repo, tip, commit):
    return _git(repo, "merge-base", "--is-ancestor", commit, tip, ok=(0, 1)).returncode == 0


def _git(directory, *args, ok=(0,)):
    result = subprocess.run(["git", "-C", directory, *args], stdin=subprocess.DEVNULL,
                            capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode not in ok:
        raise SprintError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result
