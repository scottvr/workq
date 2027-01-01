"""Submit an attempt's result, by the rules under "Changing a record" in `docs/CLAIMS.md`.

Each step first looks at whether it has been done, so after a failure anywhere the whole thing can
be run again. What was done is read from the branch, GitHub and the record, never remembered.
"""
import os
import re
import subprocess
import tempfile

from workq.access import push_error
from workq.claims import ClaimsError, GitError, Queue, retrying
from workq.completed import TASKS
from workq.github import PullRequests
from workq.tasks import add_id, check_box, matching, parse_tasks, shorten

_TITLE_LIMIT = 100


class NotReady(ClaimsError):
    """The result cannot be submitted as things stand. Nothing was pushed or recorded."""


def submit_task(repo, task, attempt, description, *, answers=None, worker_version=None,
                note=lambda message: None):
    """Submit the result in the attempt's checkout at `repo`, and return the claim record.

    `description` is the text of the pull request, to which the task and attempt IDs are added. It
    is not used if the pull request is already open. `note` is told what was already done.
    `answers` is the ID of the change request that the worker has dealt with. An open request is
    marked answered only if this names it, so that nobody answers one they have not seen.
    """
    queue = Queue(repo)
    pulls = PullRequests(repo)
    claim = _submit(repo, queue, pulls, task, attempt, description, answers, worker_version,
                    note)
    if claim.continues is not None and claim.continues.attempt != claim.attempt:
        _close_earlier(pulls, claim, note)
    return claim


def _close_earlier(pulls, claim, note):
    """Close the pull request that this one continues, now that this one is open and recorded."""
    number = claim.continues.pr
    pull = pulls.get(number)
    if pull.state != "open":
        return
    comment = f"Continued in #{claim.pr}."
    if comment not in (text.strip() for text in pull.comments):
        pulls.comment(number, comment)
    pulls.close(number)
    note(f"closed PR {number}, which PR {claim.pr} continues")


def _submit(repo, queue, pulls, task, attempt, description, answers, worker_version, note):
    snapshot = queue.load()
    claim = snapshot.claims.get(task)
    recorded = claim and claim.attempt == attempt and claim.state == "submitted"
    if not recorded:
        claim = snapshot.held(task, attempt)
    _check_answer(claim, answers)
    if not recorded:
        description = description() if callable(description) else description
        if not description.strip():
            raise NotReady("the pull request needs a description")
    pending = bool(recorded and claim.revise is not None and not claim.revise.answered)
    pull = _existing(pulls, claim)
    if recorded and not pending:
        note(f"{task} was already submitted as PR {claim.pr}; nothing was changed")
        return claim
    target = claim.target or queue.default_branch()
    if pull and pull.base != target:
        raise NotReady(f"PR {pull.number} goes to {pull.base}, but {task} was claimed from "
                       f"{target}: the base of the pull request must be changed")
    if pull and pull.state == "merged":
        if pending:
            raise NotReady(f"PR {pull.number} was already merged, so the requested changes "
                           "cannot be answered with submit")
        note(f"PR {pull.number} was already merged; only the record was missing")
        return retrying(lambda: queue.submit(task, attempt, pull.number, worker_version=worker_version))

    checkout = _Checkout(repo)
    edited = checkout.check(claim)
    target_tip = _check_target(queue, claim, target)
    if not pull:
        conflicts = checkout.conflicts_with(target_tip, checkout.finished(claim))
        if conflicts:
            names = "\n".join(f"  {path}" for path in conflicts)
            raise NotReady(
                f"{claim.branch} conflicts with {target} in:\n{names}\n"
                f"merge {target} into the attempt's branch, run the tests, and submit again")
    checkout.finish_task(claim, edited)
    checkout.push(claim.branch)
    if pull:
        if not recorded:
            note(f"PR {pull.number} was already open; its description was not changed")
        number = pull.number
    else:
        queue.load().held(task, attempt)  # the push may have taken a while
        number = pulls.create(claim.branch, target, _title(claim.text),
                              _body(claim, description))
    if pending:
        answered = retrying(lambda: queue.answer_revision(
            task, attempt, number, revision_id=answers,
            worker_version=worker_version))
        if answered.revise is not None and not answered.revise.answered:
            note("a newer change request arrived while submit was running; it is still pending\n"
                 + _request(answered))
        return answered
    return retrying(lambda: queue.submit(task, attempt, number, worker_version=worker_version))


def _check_answer(claim, answers):
    """Refuse unless `answers` names the open change request on `claim`, if there is one."""
    revision = claim.revise
    if revision is not None and not revision.answered:
        if answers != revision.id:
            named = "" if answers is None else f"{answers!r} is not the open change request\n"
            raise NotReady(f"{named}{_request(claim)}\nnothing was changed")
    elif answers is not None and (revision is None or answers != revision.id):
        raise NotReady(f"{claim.task} has no change request {answers!r} for {claim.attempt}; "
                       "nothing was changed")


def _request(claim):
    """Return the open change request on `claim` in full, and how to answer it."""
    return (f"PR {claim.pr} has an open change request, {claim.revise.id}:\n\n"
            f"{claim.revise.reason}\n\n"
            "Make these changes, or say in a comment on the pull request why not. "
            "Then answer the request with:\n"
            f"  workq submit {claim.task} --attempt {claim.attempt} --answers {claim.revise.id}")


def _existing(pulls, claim):
    """Return the attempt's pull request, or None. Refuse if it was closed without merging."""
    found = {pull.state: pull for pull in pulls.from_branch(claim.branch)}
    pull = found.get("open") or found.get("merged") or found.get("closed")
    if pull and pull.state == "closed":
        raise NotReady(f"PR {pull.number} for {claim.task} was closed without merging, so another "
                       "one was not opened: the maintainer must release or pause the task")
    return pull


def _check_target(queue, claim, target):
    """Refuse unless the task still stands, unchecked and word for word, on its target branch."""
    commit, source = queue.read_branch(target, TASKS)
    locator = (claim.heading, claim.text)
    matches = matching(parse_tasks(source), claim.task, *locator)
    where = f"{TASKS} on {target}"
    if len(matches) != 1:
        raise NotReady(f"{len(matches)} boxes in {where} match {claim.task}, not exactly one: "
                       "the task might have been edited or removed since it was claimed")
    if (tuple(matches[0].heading), matches[0].text) != locator:
        raise NotReady(f"{claim.task} has changed in {where} since it was claimed")
    if matches[0].checked:
        raise NotReady(f"{claim.task} is already checked in {where}")
    return commit


class _Checkout:
    """The working tree that holds an attempt's result."""

    def __init__(self, repo):
        self.top = os.fspath(repo)
        self.top = self._git("rev-parse", "--show-toplevel").decode().removesuffix("\n")

    def check(self, claim):
        """Refuse a checkout that is not ready. Return whether TASKS.md has been edited but not
        committed, which is how a failed commit leaves it."""
        branch = self._run("symbolic-ref", "--quiet", "--short", "HEAD").stdout.decode().strip()
        if branch != claim.branch:
            raise NotReady(f"run this in the attempt's checkout: {self.top} is on "
                           f"{branch or 'no branch'}, not {claim.branch}")
        if self._git("rev-parse", "HEAD").decode().strip() == claim.base:
            raise NotReady(f"{branch} has no commits, so there is nothing to submit")
        if self._run("merge-base", "--is-ancestor", claim.base, "HEAD").returncode:
            raise NotReady(f"{branch} does not contain {claim.base}, the commit it was claimed at")
        done = self.finished(claim)
        changes = self._git("status", "--porcelain", "-z", "--untracked-files=normal").decode(
            errors="replace")
        if not changes:
            return False
        if changes in (f" M {TASKS}\0", f"M  {TASKS}\0"):
            # Accept a checkoff by hand, with or without the ID, but nothing else.
            if _finished(self._as_committed(), claim) == done:
                return True
        names = "\n".join(f"  {line}" for line in changes.split("\0") if line)
        raise NotReady(f"commit or remove these changes first:\n{names}")

    def finished(self, claim):
        """Return TASKS.md as it will be committed, with the box checked and its ID added."""
        return _finished(self._git("cat-file", "blob", f"HEAD:{TASKS}"), claim)

    def _as_committed(self):
        """Return TASKS.md as Git would commit it, which can have other line endings.

        A temporary index that starts from HEAD gets the file, as in a real commit. `hash-object
        --path` would not do: with `core.autocrlf` it converts a file that was committed with CRLF
        line endings, which a commit leaves alone.
        """
        with tempfile.TemporaryDirectory(prefix="workq-index-") as directory:
            env = {"GIT_INDEX_FILE": os.path.join(directory, "index")}
            self._git("read-tree", "HEAD", env=env)
            self._git("update-index", "--", TASKS, env=env)
            return self._git("cat-file", "blob", f":{TASKS}", env=env)

    def conflicts_with(self, target, content):
        """Return the paths that conflict when `target` is merged into the commit to be pushed.

        `content` is the TASKS.md that will be committed. The merge runs in a temporary index and
        tree, so neither the checkout nor any branch changes. It uses plumbing available in git
        2.29, which lacks `merge-tree --write-tree`.
        """
        base = self._run("merge-base", "HEAD", target)
        if base.returncode:
            error = base.stderr.decode(errors="replace").strip()
            raise NotReady(f"cannot find what HEAD shares with {target}: {error}")
        base = base.stdout.decode().strip()
        git_dir = self._git("rev-parse", "--absolute-git-dir").decode().strip()
        with tempfile.TemporaryDirectory(prefix="workq-merge-") as directory:
            work = os.path.join(directory, "tree")
            index = os.path.join(directory, "index")
            os.mkdir(work)
            env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_INDEX_FILE": index}

            def run(*args):
                return subprocess.run(
                    ["git", "--git-dir", git_dir, "--work-tree", work, "-c",
                     "rerere.enabled=false", *args],
                    cwd=work, stdin=subprocess.DEVNULL, capture_output=True, env=env)

            read = run("read-tree", "HEAD")
            if read.returncode:
                error = read.stderr.decode(errors="replace").strip()
                raise NotReady(f"cannot read HEAD for a merge check: {error}")
            stored = self._run("hash-object", "-w", "--stdin", stdin=content)
            if stored.returncode:
                error = stored.stderr.decode(errors="replace").strip()
                raise NotReady(f"cannot store TASKS.md for a merge check: {error}")
            blob = stored.stdout.decode().strip()
            update = run("update-index", "--add", "--cacheinfo", f"100644,{blob},{TASKS}")
            if update.returncode:
                error = update.stderr.decode(errors="replace").strip()
                raise NotReady(f"cannot check the box for a merge check: {error}")
            tree = run("write-tree")
            if tree.returncode:
                error = tree.stderr.decode(errors="replace").strip()
                raise NotReady(f"cannot build the result tree for a merge check: {error}")
            tree = tree.stdout.decode().strip()
            reset = run("read-tree", "--reset", "-u", tree)
            if reset.returncode:
                error = reset.stderr.decode(errors="replace").strip()
                raise NotReady(f"cannot read the result tree for a merge check: {error}")
            merge = run("merge-recursive", base, "--", tree, target)
            if merge.returncode not in (0, 1):
                error = merge.stderr.decode(errors="replace").strip()
                raise NotReady(f"cannot check whether the result merges cleanly with {target}: "
                               f"{error}")
            unmerged = run("ls-files", "-u", "-z")
            if unmerged.returncode:
                error = unmerged.stderr.decode(errors="replace").strip()
                raise NotReady(f"cannot list conflicted files: {error}")
            paths = set()
            for entry in unmerged.stdout.split(b"\0"):
                if entry:
                    _, tab, path = entry.partition(b"\t")
                    if tab:
                        paths.add(path.decode(errors="replace"))
            if merge.returncode and not paths:
                error = merge.stderr.decode(errors="replace").strip()
                raise NotReady(f"cannot check whether the result merges cleanly with {target}: "
                               f"{error}")
            return sorted(paths)

    def finish_task(self, claim, edited):
        """Check the box, add the ID, and commit that, unless it is there already.

        This edits the file as it is in the checkout, so it keeps its line endings.
        """
        path = os.path.join(self.top, TASKS)
        with open(path, "rb") as file:
            before = file.read()
        after = _finished(before, claim)
        if not edited and after == before:
            return
        if after != before:
            with open(path, "wb") as file:
                file.write(after)
        self._git("commit", "--quiet", "-m", f"Check off {claim.task}", "--", TASKS)

    def push(self, branch):
        pushed = self._run("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}")
        if pushed.returncode != 0:
            error = pushed.stderr.decode(errors="replace").strip()
            raise GitError(push_error(self.top, "origin", error))

    def _run(self, *args, stdin=b"", env=None):
        return subprocess.run(["git", "-C", self.top, *args], input=stdin, capture_output=True,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})})

    def _git(self, *args, stdin=b"", env=None):
        result = self._run(*args, stdin=stdin, env=env)
        if result.returncode != 0:
            error = result.stderr.decode(errors="replace").strip()
            raise GitError(f"git {args[0]} failed: {error}")
        return result.stdout


def _finished(content, claim):
    """Return the bytes of a TASKS.md with the claimed task checked and carrying its ID."""
    locator = claim.task, claim.heading, claim.text
    try:
        return add_id(check_box(content.decode(), *locator), *locator).encode()
    except ValueError as error:
        raise NotReady(f"cannot check the box in the {TASKS} committed here: {error}") from error


def _title(text):
    """Return the first sentence of a task, which is what it is called."""
    text = shorten(text, len(text))
    sentence = re.match(r".+?[.!?](?=\s|$)", text)
    return shorten((sentence.group() if sentence else text).removesuffix("."), _TITLE_LIMIT)


def _body(claim, description):
    """Add each ID on a line of its own, unless the description has that line."""
    lines = [line.strip() for line in description.splitlines()]
    missing = [line for line in (f"Task: {claim.task}", f"Attempt: {claim.attempt}")
               if line not in lines]
    if claim.continues is not None:
        line = f"Continues #{claim.continues.pr}."
        if line not in lines:
            missing.append(line)
    return "\n".join(missing) + ("\n\n" if missing else "") + description.strip() + "\n"
