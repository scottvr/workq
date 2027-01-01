"""Merge a worker's pull request with one command, after checking what it changes."""
import os
import subprocess
import tempfile
from pathlib import Path

from workq import check_wait, floors, reviewing
from workq import tasks as tasklib
from workq.claims import ClaimsError
from workq.github import GitHubError
from workq.tasks import matching, shorten

TASKS = "TASKS.md"


class CannotMerge(ClaimsError):
    """The pull request cannot be merged as things stand. Nothing was changed."""


def merge(queue, pulls, number, commit, *, test_command=None, merge_commit=False,
          wait=None, note=lambda message: None):
    """Merge pull request `number` at `commit`, checking the queue, checks and review.

    It is squashed, or with `merge_commit` merged with a merge commit, after the same checks.

    With `wait`, a number of minutes, first wait that long at most for the checks to be done.

    `test_command` is run on the merged result when given, and is required when the target moved
    since the checks ran. Return the target branch. Nothing is merged if any check refuses.
    """
    if wait is not None:
        # What waiting cannot change is refused first. Everything is checked again afterwards.
        _claim_and_pull(queue, pulls, number)
        _check_merge_commits(pulls, number, merge_commit)
        check_wait.wait(pulls, number, commit, wait, note)

    claim, pull = _claim_and_pull(queue, pulls, number)

    checks = list(pulls.checks(number))
    _check_checks(checks, number)
    if not checks:
        note(f"PR {number} has no checks reported")
    _check_merge_commits(pulls, number, merge_commit)
    repo = os.fspath(queue.repo)
    code, remote, err = reviewing._git(repo, "remote", "get-url", "origin")
    if code != 0:
        raise CannotMerge(f"cannot read the origin remote: {reviewing._clean(err)}")
    remote = remote.strip()

    with tempfile.TemporaryDirectory(prefix="workq-merge-") as parent:
        directory = Path(parent) / "checkout"
        directory.mkdir()
        code, _, err = reviewing._git(directory, "init", "--quiet")
        if code != 0:
            raise CannotMerge(f"cannot make a temporary checkout: {reviewing._clean(err)}")
        problem = reviewing._fetch_review(
            directory, remote, pull.branch, pull.base, number, pull.fork)
        if problem:
            raise CannotMerge(f"cannot fetch PR {number}: {problem}")

        target_sha = _rev_parse(directory, "review-target")
        head_sha = _rev_parse(directory, "review-head")
        if head_sha != commit:
            raise CannotMerge(f"PR {number} head is {head_sha}, not {commit}")

        code, out, err = reviewing._git(directory, "merge-base", "review-target", "review-head")
        if code != 0:
            raise CannotMerge(f"cannot find what PR {number} shares with {pull.base}: "
                              f"{reviewing._clean(err)}")
        base = out.strip()
        base_tasks = _file_at(directory, base, TASKS)
        head_tasks = _file_at(directory, "review-head", TASKS)
        problem = _tasks_problem(base_tasks, head_tasks, claim)
        if problem:
            raise CannotMerge(problem)
        own, _, _ = _own(list(tasklib._read(base_tasks)), claim, "target")
        warning = floors.warning(floors.minimum(own), claim)
        if warning:
            note(f"warning: {warning}")

        code, _, err = reviewing._git(directory, "checkout", "--quiet", "--detach",
                                      "review-target")
        if code != 0:
            raise CannotMerge(f"cannot check out {pull.base}: {reviewing._clean(err)}")
        code, out, err = reviewing._git(
            directory, "-c", "user.name=workq", "-c", "user.email=workq@example.invalid",
            "-c", "commit.gpgsign=false", "merge", "--no-ff", "--no-edit",
            "-m", f"Merge PR {number} for review", "review-head")
        if code != 0:
            _, names, _ = reviewing._git(directory, "diff", "--name-only", "--diff-filter=U")
            conflicts = reviewing._lines(names)
            if conflicts:
                paths = "\n".join(f"  {path}" for path in conflicts)
                raise CannotMerge(f"PR {number} conflicts with {pull.base} in:\n{paths}")
            raise CannotMerge(f"PR {number} does not merge cleanly with {pull.base}: "
                              f"{reviewing._clean(err or out) or 'merge failed'}")

        moved = reviewing._target_moved(directory, checks)
        if checks and moved is not False and test_command is None:
            if moved:
                raise CannotMerge(
                    f"target {pull.base} has moved since the checks ran; "
                    "run `workq merge` with --test COMMAND to test the merged result")
            raise CannotMerge(
                f"cannot tell whether target {pull.base} has moved since the checks ran; "
                "run `workq merge` with --test COMMAND to test the merged result")

        if test_command is not None:
            result = subprocess.run(test_command, shell=True, cwd=directory,
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    errors="replace")
            if result.returncode:
                output = ((result.stdout or "") + (result.stderr or "")).strip()
                detail = f": {output[-500:]}" if output else ""
                raise CannotMerge(f"test command failed with status {result.returncode} on the "
                                  f"merged result{detail}")

        _verify_unchanged(directory, remote, number, pull, commit, target_sha)

    try:
        pulls.merge(number, commit, merge_commit=merge_commit)
    except GitHubError as error:
        raise CannotMerge(f"GitHub refused to merge PR {number}: {error}") from error
    return pull.base


def _claim_and_pull(queue, pulls, number):
    """Return the claim that names pull request `number`, and its details, if it can be merged."""
    snapshot = queue.load()
    claims = [claim for claim in snapshot.claims.values() if claim.pr == number]
    if not claims:
        raise CannotMerge(f"no claim record names PR {number}")
    if len(claims) > 1:
        tasks = ", ".join(sorted(claim.task for claim in claims))
        raise CannotMerge(f"more than one claim record names PR {number}: {tasks}")
    claim = claims[0]

    pull = pulls.get(number)
    if pull.state == "merged":
        raise CannotMerge(f"PR {number} is already merged")
    if pull.state != "open":
        raise CannotMerge(f"PR {number} is {pull.state}, not open")
    _check_claim_pull(claim, pull, queue)
    return claim, pull


def _check_merge_commits(pulls, number, merge_commit):
    if merge_commit and not pulls.allows_merge_commits():
        raise CannotMerge(f"this repo does not allow merge commits, so PR {number} was not merged; "
                          "allow them in the repo's settings on GitHub, or leave out "
                          "--merge-commit to squash")


def _check_claim_pull(claim, pull, queue):
    if pull.fork:
        raise CannotMerge(f"PR {pull.number} is from a fork, not the claim's branch "
                          f"{claim.branch}")
    if pull.branch != claim.branch:
        raise CannotMerge(f"PR {pull.number} is from branch {pull.branch}, not the claim's "
                          f"branch {claim.branch}")
    target = claim.target or queue.default_branch()
    if pull.base != target:
        raise CannotMerge(f"PR {pull.number} goes to {pull.base}, not the claim's target "
                          f"{target}")


def _check_checks(checks, number):
    pending, failed = check_wait.judge(checks)
    if pending and failed:
        raise CannotMerge(f"PR {number} has pending and failed checks: "
                          f"{'; '.join(pending + failed)}")
    if pending:
        raise CannotMerge(f"PR {number} has a pending check: {'; '.join(pending)}")
    if failed:
        raise CannotMerge(f"PR {number} has a failed check: {'; '.join(failed)}")


def _tasks_problem(base_text, head_text, claim):
    if base_text is None:
        return f"{TASKS} is missing on the target branch"
    if head_text is None:
        return f"PR deletes {TASKS}"
    base_entries = list(tasklib._read(base_text))
    head_entries = list(tasklib._read(head_text))
    base_task, base_box, problem = _own(base_entries, claim, "target")
    if problem:
        return problem
    head_task, head_box, problem = _own(head_entries, claim, "pull request")
    if problem:
        return problem

    problem = _own_problem(base_task, head_task, claim)
    if problem:
        return problem
    if base_text.startswith("\ufeff") != head_text.startswith("\ufeff"):
        return (f"{TASKS} changes more than {claim.task}'s own box, steps and ID: "
                "its byte order mark changed")
    if _outside(base_text, base_box) != _outside(head_text, head_box):
        return (f"{TASKS} changes more than {claim.task}'s own box, steps and ID: "
                "other boxes or text changed")
    return None


def _own(entries, claim, where):
    tasks = [task for task, _ in entries]
    found = matching(tasks, claim.task, claim.heading, claim.text)
    if len(found) != 1:
        return None, None, (f"{TASKS} in the {where} has {len(found)} boxes matching "
                            f"{claim.task}, not exactly one")
    task = found[0]
    index = next(i for i, (candidate, _) in enumerate(entries) if candidate is task)
    return task, entries[index][1], None


def _own_problem(base, head, claim):
    if list(base.heading) != list(claim.heading) or list(head.heading) != list(claim.heading):
        return f"{TASKS} changes more than {claim.task}'s own box, steps and ID: its heading changed"
    if base.text != claim.text or head.text != claim.text:
        return f"{TASKS} changes more than {claim.task}'s own box, steps and ID: its text or steps changed"
    if base.id not in (None, claim.task) or head.id not in (None, claim.task):
        return f"{TASKS} changes more than {claim.task}'s own box, steps and ID: its ID changed"
    if not head.checked:
        return f"{TASKS} leaves the box on line {head.line} unchecked"
    if len(base.steps) != len(head.steps):
        return f"{TASKS} changes more than {claim.task}'s own box, steps and ID: its steps changed"
    for before, after in zip(base.steps, head.steps):
        if before.text != after.text or before.id != after.id:
            return (f"{TASKS} changes more than {claim.task}'s own box, steps and ID: "
                    "its steps changed")
        if not after.checked:
            return (f"{TASKS} leaves the step on line {after.line} unchecked: "
                    f"{shorten(after.text)}")
    return None


def _outside(text, box):
    lines = text.splitlines(keepends=True)
    return "".join(lines[:box.line - 1] + lines[box.end:])


def _rev_parse(directory, ref):
    code, out, err = reviewing._git(directory, "rev-parse", ref)
    if code != 0 or not out.strip():
        raise CannotMerge(f"cannot read {ref}: {reviewing._clean(err)}")
    return out.strip()


def _file_at(directory, ref, path):
    result = subprocess.run(
        ["git", "-C", str(directory), "show", f"{ref}:{path}"],
        stdin=subprocess.DEVNULL, capture_output=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if result.returncode:
        return None
    return result.stdout.decode("utf-8", "replace")


def _verify_unchanged(directory, remote, number, pull, commit, target_sha):
    result = subprocess.run(
        ["git", "-C", str(directory), "ls-remote", remote,
         f"refs/heads/{pull.base}", f"refs/pull/{number}/head", f"refs/heads/{pull.branch}"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if result.returncode:
        raise CannotMerge(f"cannot check {pull.base} and PR {number} before merging: "
                          f"{reviewing._clean(result.stderr)}")
    refs = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2:
            refs[parts[1]] = parts[0]
    target = refs.get(f"refs/heads/{pull.base}")
    if target is None:
        raise CannotMerge(f"target {pull.base} is missing on the remote")
    if target != target_sha:
        raise CannotMerge(f"target {pull.base} moved during the run")
    heads = [refs[ref] for ref in (f"refs/pull/{number}/head", f"refs/heads/{pull.branch}")
             if ref in refs]
    if not heads:
        raise CannotMerge(f"cannot find the head of PR {number} on the remote")
    if any(head != commit for head in heads):
        raise CannotMerge(f"PR {number} head moved during the run")
