"""Open, close and list sprints, as described under "Sprints" in `workq-v0.md`.

Opening and closing are lists of steps whose results can be seen on the remote. Each run looks at
the remote, skips what is already there and does the rest, so running a command again finishes an
interrupted one. Listing changes nothing.
Nothing in the clone's working tree, index or branches is touched. A sprint may open while the
last one's delivery pull request is open: it starts at that request's head, and `sync` then brings
the default branch into it.
"""
import contextlib
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime

from workq import check_wait
from workq.access import admin_needed
from workq.claims import CONFIG, TIME_FORMAT, ClaimsError, LostRace, NotAvailable
from workq.completed import MOVED, TASKS, move_finished, report_kept
from workq.github import GitHubError
from workq.status import (AVAILABLE, BLOCKED, CLAIMED, IN_REVIEW, PAUSED, WAITING,
                          read_status)
from workq.tasks import parse_tasks, shorten

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_COMMIT = re.compile(r"[0-9a-f]{40,64}")
_PREFIX = "sprint/"
_SIDE_PREFIX = "sprint-close/"
_SYNC_PREFIX = "sprint-sync/"


class SprintError(ClaimsError):
    """The sprint cannot be opened or closed as things stand."""


@dataclass
class Closing:
    """How far closing a sprint got. At most one of `unfinished` and `pr` is set."""

    branch: str
    unfinished: list = field(default_factory=list)  # claims that still have to finish
    pr: int | None = None  # the pull request, or None if there is nothing to deliver
    merged: bool = False


@dataclass
class Waiting:
    """What still keeps a closing sprint from being closed. It is closed if this is all empty."""

    unfinished: list = field(default_factory=list)  # claims that still have to finish
    pr: int | None = None  # its open pull request
    undelivered: bool = False  # it has work that the default branch lacks, and no pull request
    rejected: int | None = None  # its pull request if that was closed, which is not waited for

    def __bool__(self):
        return bool(self.unfinished or self.pr or self.undelivered)


@dataclass
class Sprint:
    branch: str
    opened_at: datetime  # when it first became the target
    pulls: list = field(default_factory=list)  # the Result of each pull request that delivers it
    tasks: dict | None = None  # how many tasks are in each state, for the open sprint
    waiting: Waiting | None = None  # for a closing sprint, or None if GitHub could not be asked

    def to_data(self):
        return {"branch": self.branch, "opened_at": _time(self.opened_at),
                "pull_requests": [{"number": pull.number, "state": pull.state,
                                   "merged_at": _time(pull.merged_at)} for pull in self.pulls]}


@dataclass
class Sprints:
    target: str | None  # where new work goes, or None if none is offered
    open: Sprint | None = None
    closing: Sprint | None = None
    past: list = field(default_factory=list)  # latest first, unless asked otherwise
    delivering: list = field(default_factory=list)  # closed, with their pull request still open
    advice: list = field(default_factory=list)  # what the lead should do now, one line each
    github_error: str | None = None  # why pull requests could not all be checked

    def to_data(self):
        """Return the same facts as plain JSON values."""
        opened = self.open and {**self.open.to_data(), "tasks": self.open.tasks}
        closing = self.closing and {**self.closing.to_data(), "waiting_for": None}
        if closing and self.closing.waiting:
            waiting = self.closing.waiting
            closing["waiting_for"] = {
                "claims": [{"task": claim.task, "state": claim.state, "worker": claim.worker,
                            "attempt": claim.attempt, "pr": claim.pr,
                            "expires_at": _time(claim.expires_at)}
                           for claim in waiting.unfinished],
                "pull_request": waiting.pr, "undelivered": waiting.undelivered}
        return {"target": self.target, "open": opened, "closing": closing,
                "delivering": [sprint.to_data() for sprint in self.delivering],
                "advice": list(self.advice),
                "past": [sprint.to_data() for sprint in self.past],
                "github_error": self.github_error}


def open_sprint(queue, pulls, github, name, note=lambda message: None):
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
    last = config.get("closing") if config else None
    head = delivery = None  # of the delivery that this sprint starts from, if there is one
    exists = queue.has_branch(branch)
    if last:
        waiting = _waiting(queue, pulls, snapshot, last, default)
        # An earlier run may have made the branch before that delivery was merged.
        left = (exists and queue.has_branch(_side(last))
                and queue.fetch_branch(branch) == queue.fetch_branch(_side(last)))
        if left or waiting.pr and not waiting.unfinished:
            head, delivery = queue.fetch_branch(_side(last)), waiting.pr
        else:
            _check_closed(queue, pulls, snapshot, last, default, note)

    # Everything the steps need is checked before the first of them.
    start = head or queue.read_branch(default)[0]
    if (any(claim.target == branch for claim in snapshot.claims.values())
            or queue.has_branch(_side(branch)) or pulls.from_branch(_side(branch))
            or exists and not _contains(queue.repo, start, queue.fetch_branch(branch))):
        raise SprintError(f"{branch} has been used before; choose another name")
    if not github.is_admin():
        raise SprintError(admin_needed("opening a sprint"))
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
    change = {"target": branch}
    if head:
        change["after"] = {"sprint": last, "head": head}
    _write_config(queue, config, change, f"Open {branch}")
    if delivery:
        note(f"PR {delivery}, which delivers {last}, is still open, so {branch} starts at its "
             f"head. Merge it with a merge commit, then run `workq sprint sync`")
    return branch


def end_sprint(queue, pulls, note=lambda message: None):
    """Make the default branch the target again, after a closed sprint has been delivered.

    Refuses while a sprint is open, or while the last closed sprint still has unfinished claims,
    an open delivery pull request, or work that has not been delivered. Running it when the
    default branch is already the target changes nothing.
    """
    snapshot = queue.load()
    config = queue.config(snapshot)
    default = queue.default_branch()
    target = default if config is None else config["target"]
    closing = config.get("closing") if config else None
    if target not in (None, default):
        if target.startswith(_PREFIX):
            raise SprintError(f"{target} is open; run `workq sprint close` before ending it")
        raise SprintError(f"the target, {target}, is not a sprint or the default branch")
    if closing:
        _check_closed(queue, pulls, snapshot, closing, default, note)
    if target == default and not closing:
        note(f"new work already goes to {default}; nothing was changed")
        return default
    _write_config(queue, config, {"target": default},
                  f"End sprint work; target {default}")
    return default


def close_sprint(queue, pulls, test, note=lambda message: None):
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
    delivery = {pull.state: pull.number for pull in pulls.from_branch(_side(branch))}
    if "merged" in delivery and config["target"] is None:
        return Closing(branch, pr=delivery["merged"], merged=True)
    if not queue.has_branch(branch):
        raise SprintError(f"{branch} does not exist")
    _git(queue.repo, "var", "GIT_COMMITTER_IDENT")  # merging needs a name and an email address
    if config["target"]:
        _check_predecessor(queue, pulls, config, branch, default)

    _write_config(queue, config, {"target": None, "closing": branch}, f"Close {branch}")
    # Loaded after that commit, so no claim made before it is missed and none can follow it.
    snapshot = queue.load()
    unfinished = _unfinished(snapshot, branch, pulls)
    if unfinished:
        return Closing(branch, unfinished)

    tip, base = queue.fetch_branch(branch), queue.fetch_branch(default)
    if _contains(queue.repo, base, tip):
        return Closing(branch)
    side = _side(branch)
    pushed = queue.fetch_branch(side) if queue.has_branch(side) else None
    # Boxes that an earlier run moved would conflict with changes beside them, so merge into what
    # was there before the move, and move them again.
    start = _before_move(queue.repo, pushed) if pushed else tip
    with _checkout(queue.repo, start) as directory:
        _merge(directory, tip, branch, f"Merge {branch} into {side}", branch, default)
        _merge(directory, base, default, f"Merge {default} into {branch}", branch, default)
        merged = result = _git(directory, "rev-parse", "HEAD").stdout.strip()
        move = move_finished(queue, merged, snapshot.claims, pulls, default)
        report_kept(move, note)
        replaced = pushed and start != pushed
        if move.moved or replaced:
            # `merged` comes last, where _before_move looks for it.
            result = queue.commit(merged, move.files, MOVED,
                                  [pushed, merged] if replaced else [merged])
        if replaced and merged == start and queue.same_files(result, pushed):
            result = pushed
        if result != pushed:
            _git(directory, "checkout", "--quiet", "--detach", result)
            note(f"running the tests on {branch} with {default}: {test}")
            status = subprocess.run(test, shell=True, cwd=directory,
                                    stdin=subprocess.DEVNULL).returncode
            if status:
                raise SprintError(f"the tests failed with status {status} on {branch} merged with "
                                  f"{default}; fix {branch} through a pull request, then run this "
                                  "again")
    if queue.fetch_branch(branch, fresh=True) != tip:
        raise SprintError(f"{branch} changed while its tests ran; run this again")
    if result != pushed:
        queue.push_branch(result, side)
    if "open" in delivery:
        return Closing(branch, pr=delivery["open"])
    body = _describe(snapshot, branch, default, test, pulls, move.moved)
    return Closing(branch, pr=pulls.create(side, default, f"Deliver {branch}", body))


def deliver_sprint(queue, pulls, yes, show, note):
    """Deliver the closing sprint or the predecessor that the open sprint started from."""
    config = queue.config(queue.load()) or {}
    default = queue.default_branch()
    target = config.get("target")
    after = _after(config) if target and target.startswith(_PREFIX) else None
    branch = config.get("closing") if target is None else None
    if after:
        branch = after["sprint"]
    if not branch or not branch.startswith(_PREFIX):
        raise SprintError("no closed sprint to deliver; run `workq sprint close` first")
    side = _side(branch)
    candidates = [pull for pull in pulls.from_branch(side) if pull.state in ("open", "merged")]
    if len(candidates) != 1 or candidates[0].base != default:
        raise SprintError(f"expected one open or merged pull request from {side} into {default}; "
                          "check `workq sprint` and run `workq sprint close` if needed")
    pull = candidates[0]
    state, base, head, _, _ = pulls.progress(pull.number)
    if base != default or state not in ("open", "merged") or not _COMMIT.fullmatch(head):
        raise SprintError(f"PR {pull.number} changed; check it and run this again")
    if after and head != after["head"]:
        raise SprintError(f"PR {pull.number} changed since {target} opened; check its head")
    if state == "open":
        if queue.fetch_branch(side) != head:
            raise SprintError(f"PR {pull.number} does not match {side}")
        if not _contains(queue.repo, head, queue.fetch_branch(branch)):
            raise SprintError(f"{branch} changed since testing; check PR {pull.number}")
        if not yes:
            _check_delivery_base(queue, default, head)
        show(f"Merge PR {pull.number} from {side} into {default} at {head}")
    else:
        show(f"PR {pull.number} from {side} was merged into {default} at head {head}")
    show(f"Verify the delivery merge commit on {default} against {head}")
    if not yes:
        if after:
            existing = _open_sync(pulls, target)
            if existing:
                show(f"Merge PR {existing.number} from {existing.branch} into {target} "
                     f"to bring in {default}")
            else:
                show(f"Bring {default} into {target} with a merge commit if needed")
        show("Run with --yes to proceed")
        return
    if state == "open":
        _deliver_merge(queue, pulls, pull.number, side, default, head, note)
    commit = pulls.merge_commit(pull.number)
    main = queue.fetch_branch(default, fresh=True)
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise SprintError(f"PR {pull.number} has no merge commit yet; check it and run again")
    if not _contains(queue.repo, main, commit) or not _contains(queue.repo, commit, head):
        raise SprintError(f"Check that the merge of PR {pull.number} on {default} contains {head}")
    if not queue.same_files(commit, head):
        raise SprintError(f"PR {pull.number} merged at {commit} without exactly the tested files; "
                          "check the merge before syncing")
    show(f"Verified the tested files at {commit} on {default}")
    current = queue.config(queue.load()) or {}
    if current.get("target") != target or _after(current) != after:
        raise SprintError("the sprint changed during delivery; run this again")
    if not after:
        return
    if queue.fetch_branch(default, fresh=True) != main:
        raise SprintError(f"{default} changed during delivery; run this again")
    number = sync_sprint(queue, pulls, note, expected=(target, main))
    if number is None:
        return
    sync = pulls.get(number)
    prefix = _SYNC_PREFIX + target.removeprefix(_PREFIX) + "-"
    if sync.fork or sync.base != target or not sync.branch.startswith(prefix):
        raise SprintError(f"PR {number} is not a sync into {target}")
    source = queue.fetch_branch(sync.branch, fresh=True)
    if source != main:
        raise SprintError(f"PR {number} must point at {main}; check the sync before merging")
    show(f"Merge PR {number} from {sync.branch} into {target} at {source}")
    _deliver_merge(queue, pulls, number, sync.branch, target, source, note, default=default)
    if not _contains(queue.repo, queue.fetch_branch(target, fresh=True), source):
        raise SprintError(f"{target} does not yet contain PR {number}; check it and run again")
    show(f"Synced {default} into {target}")


def _check_delivery_base(queue, default, head):
    main = queue.fetch_branch(default, fresh=True)
    if not _contains(queue.repo, head, main):
        raise SprintError(f"{default} advanced to {main} after testing; close the delivery PR "
                          "without merging it. If the next sprint is open, it will deliver the "
                          "work when it closes. Otherwise run `workq sprint close` again to test "
                          "the updated delivery")


def _deliver_merge(queue, pulls, number, branch, base, head, note, *, default=None):
    if not pulls.allows_merge_commits():
        raise SprintError("enable merge commits on GitHub before delivering a sprint")
    check_wait.wait(pulls, number, head, check_wait.MINUTES, note)
    pull = pulls.get(number)
    if pull.fork or pull.branch != branch or pull.base != base or pull.state != "open":
        raise SprintError(f"PR {number} changed while waiting; check it and run this again")
    if default is None:
        _check_delivery_base(queue, base, head)
    elif queue.fetch_branch(default, fresh=True) != head:
        raise SprintError(f"{default} changed while waiting; check PR {number}")
    pulls.merge(number, head, merge_commit=True)
    if pulls.get(number).state != "merged":
        raise SprintError(f"PR {number} is not merged yet; run this again once it is")


def _open_sync(pulls, branch):
    prefix = _SYNC_PREFIX + branch.removeprefix(_PREFIX) + "-"
    return next((pull for pull in pulls.results()
                 if pull.state == "open" and pull.branch.startswith(prefix)), None)


def sync_sprint(queue, pulls, note=lambda message: None, *, expected=None):
    """Open a pull request that brings the default branch into the open sprint.

    Return its number, or None if there is nothing to bring. Running it again while that pull
    request is open changes nothing.
    """
    config = queue.config(queue.load())
    default = queue.default_branch()
    branch = config and config["target"]
    if not branch or not branch.startswith(_PREFIX):
        raise SprintError("no sprint is open")
    after = _after(config)
    state, number = _delivery(pulls, after)
    if state == "open":
        raise SprintError(f"PR {number}, which delivers {after['sprint']}, is not merged yet; "
                          "merge it with a merge commit, then run this again")
    main, tip = queue.fetch_branch(default), queue.fetch_branch(branch)
    if expected is not None and expected != (branch, main):
        raise SprintError("the sprint or default branch changed during delivery; run this again")
    if _contains(queue.repo, tip, main):
        note(f"{branch} has everything that {default} has; nothing was changed")
        return None
    prefix = _SYNC_PREFIX + branch.removeprefix(_PREFIX) + "-"
    pull = _open_sync(pulls, branch)
    if pull:
        if _contains(queue.repo, queue.fetch_branch(pull.branch), main):
            note(f"PR {pull.number} already brings {default} into {branch}; merge it with a "
                 "merge commit")
        else:
            note(f"PR {pull.number} is open but lacks the newest commits of {default}; merge "
                 "it with a merge commit, then run this again")
        return pull.number

    _git(queue.repo, "var", "GIT_COMMITTER_IDENT")
    side = prefix + main[:8]
    if queue.has_branch(side):  # from an earlier run
        source = queue.fetch_branch(side)
    else:
        source = main
        if state == "merged" and _squashed(queue.repo, after["head"], main, tip):
            # The delivery was squashed, so Git would take its work for new changes on both
            # sides. This commit has the files of the default branch, and says that it holds
            # the delivery's head, which leaves only what was changed after that.
            source = _git(queue.repo, "commit-tree", f"{main}^{{tree}}", "-p", main, "-p",
                          after["head"], "-m", f"Merge what {default} has of "
                          f"{after['sprint']}, which was squashed").stdout.strip()
            note(f"the delivery of {after['sprint']} was squashed; the pull request makes up "
                 "for that")
        queue.push_branch(source, side)
    conflicts = _conflicts(queue.repo, tip, source)
    body = (f"Brings `{default}` into `{branch}`.\n\n**Merge it with a merge commit**, as with "
            f"`gh pr merge --merge`. After a squash, Git does not know that `{branch}` has "
            "these changes.\n")
    number = pulls.create(side, branch, f"Bring {default} into {branch}", body)
    if conflicts:
        note(f"it conflicts in {', '.join(conflicts)}. Solve it on {side}: git fetch, git switch "
             f"{side}, git merge origin/{branch}, then commit and push")
    return number


def _after(config):
    """Return what the config says about the sprint that the open one started behind, or None."""
    after = config.get("after") if config else None
    if (isinstance(after, dict) and isinstance(after.get("sprint"), str)
            and isinstance(after.get("head"), str) and _COMMIT.fullmatch(after["head"])):
        return after
    return None


def _delivery(pulls, after):
    """Return (state, number) of the pull request that delivers the sprint in `after`."""
    if not after:
        return None, None
    found = {pull.state: pull.number for pull in pulls.from_branch(_side(after["sprint"]))}
    for state in ("open", "merged", "closed"):
        if state in found:
            return state, found[state]
    return None, None


def _squashed(repo, head, main, tip):
    """Whether the delivery at `head` reached `main` without its commits, and `tip` has nothing
    of `main` since then."""
    if _contains(repo, main, head):
        return False
    base = _git(repo, "merge-base", main, tip).stdout.strip()
    return _contains(repo, head, base)


def _check_predecessor(queue, pulls, config, branch, default):
    """Raise if the sprint before this one still stands in the way of closing it."""
    after = _after(config)
    state, number = _delivery(pulls, after)
    if state == "open":
        raise SprintError(f"PR {number}, which delivers {after['sprint']}, is still open; merge or "
                          "close it first")
    if state == "merged" and _squashed(queue.repo, after["head"], queue.fetch_branch(default),
                                       queue.fetch_branch(branch)):
        raise SprintError(f"{after['sprint']} was delivered by a squash; run `workq sprint sync` "
                          "and merge its pull request first")


def _conflicts(repo, tip, commit):
    """Return the files in which merging `commit` into `tip` conflicts."""
    with _checkout(repo, tip) as directory:
        merged = _git(directory, "merge", "--quiet", "--no-ff", "--no-commit", commit, ok=(0, 1))
        if not merged.returncode:
            return []
        files = _git(directory, "diff", "--name-only", "--diff-filter=U").stdout.split("\n")[:-1]
        if not files:
            raise SprintError(f"git merge failed: {merged.stderr.strip()}")
        return files


def _advise(queue, pulls, config, found):
    """Add to `found` what the lead should do about deliveries and the default branch."""
    default = queue.default_branch()
    after = _after(config)
    state, number = _delivery(pulls, after)
    if state == "closed":
        found.advice.append(
            f"PR {number}, which delivers {after['sprint']}, was closed without merging. Nothing "
            f"is lost: {found.target} has that work and delivers it when it closes. To deliver it "
            f"now, reopen PR {number} and merge it with a merge commit")
    closing = config.get("closing")
    if closing:
        pulled = {pull.state: pull.number for pull in pulls.from_branch(_side(closing))}
        if set(pulled) == {"closed"}:
            found.advice.append(
                f"PR {pulled['closed']}, which delivers {closing}, was closed without merging. "
                "Run `workq sprint close` again to open a new one. To go on without that work, "
                f"run `workq sprint open NAME`; {closing} and {_side(closing)} keep it")
    if (found.target and found.target.startswith(_PREFIX) and state != "open"
            and queue.has_branch(found.target)
            and not _contains(queue.repo, queue.fetch_branch(found.target),
                              queue.fetch_branch(default))):
        found.advice.append(f"{default} has commits that {found.target} lacks: run "
                            "`workq sprint sync`")


def list_sprints(queue, pulls, *, reverse=False, status=None, snapshot=None):
    """Return the Sprints there have been. This changes no branch, record or pull request.

    Which there were, and in which order, comes from the history of the config, because one with
    nothing to deliver has no pull request. A caller that has already looked at the queue passes
    the `snapshot` and the `status` read from it.
    """
    snapshot = snapshot or queue.load()
    config = queue.config(snapshot) or {"target": queue.default_branch()}
    target, closing = config["target"], config.get("closing")
    found = Sprints(target)
    sprints = {}  # by branch, oldest first
    for time, version in queue.config_history(snapshot):
        for branch in (version.get("closing"), version.get("target")):
            if isinstance(branch, str) and branch.startswith(_PREFIX):
                sprints.setdefault(branch, Sprint(branch, time))
    try:
        for pull in sorted(pulls.results(), key=lambda pull: pull.number):
            branch = _PREFIX + pull.branch.removeprefix(_SIDE_PREFIX)
            if pull.branch.startswith(_SIDE_PREFIX) and branch in sprints:
                sprints[branch].pulls.append(pull)
    except GitHubError as error:
        found.github_error = str(error)

    if target in sprints:
        found.open = sprints.pop(target)
        found.open.tasks, error = _count_tasks(queue, pulls, snapshot, target, status)
        found.github_error = found.github_error or error
    if closing in sprints:
        try:
            waiting = _waiting(queue, pulls, snapshot, closing, queue.default_branch())
        except GitHubError as error:
            waiting, found.github_error = None, found.github_error or str(error)
        if waiting is None or waiting:
            found.closing = sprints.pop(closing)
            found.closing.waiting = waiting
    if not found.github_error:
        try:
            _advise(queue, pulls, config, found)
        except GitHubError as error:
            found.github_error = str(error)
    for branch, sprint in list(sprints.items()):
        if any(pull.state == "open" for pull in sprint.pulls):
            found.delivering.append(sprints.pop(branch))
    found.past = list(sprints.values())
    if not reverse:
        found.past.reverse()
    return found


def _count_tasks(queue, pulls, snapshot, branch, status=None):
    """Return how many tasks of the open sprint are in each state, and any error from GitHub.

    The unchecked ones are counted as `workq status` shows them. A checked one counts if it was
    claimed from the sprint, because the branch starts with those finished before it.
    """
    status = status or read_status(queue, pulls, snapshot=snapshot)
    counts = dict.fromkeys((AVAILABLE, WAITING, CLAIMED, IN_REVIEW, PAUSED, BLOCKED,
                            "finished"), 0)
    for entry in status.tasks:
        counts[entry.state] += 1
    for task in parse_tasks(queue.read_file(status.base, TASKS)):
        if task.checked:
            try:
                claim = snapshot.find(task.heading, task.text, task.id)
            except NotAvailable:
                continue
            counts["finished"] += bool(claim and claim.target == branch)
    return counts, status.github_error


def _side(branch):
    """The branch that delivers a sprint: the sprint merged with the default branch.

    The sprint branch is protected like the default branch, so the merge cannot be pushed to it.
    """
    return _SIDE_PREFIX + branch.removeprefix(_PREFIX)


def _before_move(repo, commit):
    """Return the commit whose finished tasks `commit` moved, or `commit` if it did not do that."""
    subject, parents = _git(repo, "log", "-1", "--no-show-signature", "--format=%s%n%P",
                            commit).stdout.splitlines()
    return parents.split()[-1] if subject == MOVED else commit


def check_no_sprint(queue, pulls, snapshot, default, note=lambda message: None):
    """Raise if a sprint is open or its work has not reached the default branch."""
    config = queue.config(snapshot) or {"target": default}
    if config["target"] not in (None, default):
        raise SprintError(f"{config['target']} is open, and `workq sprint close` will move its "
                          "finished tasks")
    if config.get("closing"):
        _check_closed(queue, pulls, snapshot, config["closing"], default, note)


def _check_closed(queue, pulls, snapshot, last, default, note):
    """Raise unless the last sprint has closed, so that the default branch has what it did."""
    waiting = _waiting(queue, pulls, snapshot, last, default)
    if waiting.unfinished:
        raise SprintError(f"{last} still has unfinished claims; run `workq sprint close` again")
    if waiting.pr:
        raise SprintError(f"{last} is not closed until PR {waiting.pr} is merged or closed")
    if waiting.undelivered:
        raise SprintError(f"{last} has not been delivered; run `workq sprint close` again")
    if waiting.rejected:
        note(f"PR {waiting.rejected} was closed without merging, so {default} lacks the work of "
             f"{last}")


def _waiting(queue, pulls, snapshot, branch, default):
    """Return the Waiting of a sprint that takes no new claims."""
    waiting = Waiting(_unfinished(snapshot, branch, pulls))
    delivery = {pull.state: pull.number for pull in pulls.from_branch(_side(branch))}
    if "open" in delivery:
        waiting.pr = delivery["open"]
    elif "merged" in delivery or not queue.has_branch(branch):
        pass
    elif delivery:
        waiting.rejected = delivery["closed"]
    else:
        waiting.undelivered = not _contains(queue.repo, queue.fetch_branch(default),
                                            queue.fetch_branch(branch))
    return waiting


def _unfinished(snapshot, branch, pulls):
    """Return the claims on `branch` that are running or await review. A paused task has stopped."""
    return [claim for claim in snapshot.claims.values()
            if claim.target == branch and claim.state in ("claimed", "submitted")
            and not pulls.merged(claim)]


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
    wanted = {**{name: value for name, value in (seen or {}).items()
                 if name not in ("closing", "after")},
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


def _describe(snapshot, branch, default, test, pulls, moved):
    lines = [f"The work of `{branch}`, merged with `{default}`.", ""]
    lines += [f"- {claim.task}{f' (#{claim.pr})' if claim.pr else ''}: {shorten(claim.text, 100)}"
              for claim in snapshot.claims.values()
              if claim.target == branch and pulls.merged(claim)]
    if moved:
        lines += ["", f"{len(moved)} finished tasks move to `COMPLETED.md`."]
    return "\n".join([*lines, "", f"`{test}` passed on the result.", "",
                      "**Merge this with a merge commit**, not a squash, so that Git knows that "
                      f"`{default}` has the sprint's commits.", ""])


def _time(value):
    return value and value.strftime(TIME_FORMAT)


def _contains(repo, tip, commit):
    return _git(repo, "merge-base", "--is-ancestor", commit, tip, ok=(0, 1)).returncode == 0


def _git(directory, *args, ok=(0,)):
    result = subprocess.run(["git", "-C", directory, *args], stdin=subprocess.DEVNULL,
                            capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode not in ok:
        raise SprintError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result
