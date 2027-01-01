"""Give a claimed attempt its checkout, under `.workers/`, as `workq start` does."""
import os
import re
import subprocess
from pathlib import Path

from workq.claims import ClaimsError, GitError

WORKERS = ".workers"
_ATTEMPT = re.compile(r"at-[0-9a-f]{8}")


class CannotStart(ClaimsError):
    """There is no place for the checkout, or it cannot be made. Nothing in it was changed."""


def project_root(repo):
    """Return the folder that holds `.workers/` for the checkout at `repo`.

    That is the checkout's top folder, or, from a worker's own clone or one of its checkouts, the
    folder that its `.workers/` is in, so that nothing is nested inside another worker folder.
    """
    result = _run(repo, "rev-parse", "--show-toplevel")
    if result.returncode:
        raise CannotStart("start needs a Git checkout")
    top = Path(os.fsdecode(result.stdout.rstrip(b"\r\n")))
    # <root>/.workers/<worker>/repo or queue, or <root>/.workers/<worker>/attempts/<attempt>
    for folder, below in ((top, ("repo", "queue")), (top.parent, ("attempts",))):
        workers = folder.parent.parent
        if folder.name in below and workers.name == WORKERS:
            return workers.parent
    return top


def check_place(root, worker):
    """Return the folder of `worker`'s checkouts, or refuse an ID or a link that leaves
    `.workers/`."""
    if (worker in ("", ".", "..") or worker.endswith((".", " ")) or not worker.isprintable()
            or any(character in worker for character in '/\\:\0')):
        raise CannotStart(f"worker ID {worker!r} cannot be the name of a folder")
    attempts = root / WORKERS / worker / "attempts"
    _refuse_outside(root, attempts)
    return attempts


def _refuse_outside(root, path):
    workers = os.path.realpath(root / WORKERS)
    real = os.path.realpath(path)
    if os.path.commonpath([workers, real]) != workers:
        raise CannotStart(f"{path} leads to {real}, outside {root / WORKERS}: nothing is written "
                          "there")


def make_checkout(queue, root, claim, note=lambda message: None):
    """Return the checkout of the claim's attempt, making it if it is not there.

    A checkout that is there is left exactly as it is. A new one is on the attempt's branch, at
    the work saved there, or else at the claimed base.
    """
    attempts = check_place(root, claim.worker)
    if not _ATTEMPT.fullmatch(claim.attempt):
        raise CannotStart(f"not an attempt ID: {claim.attempt!r}")
    folder = attempts / claim.attempt
    _refuse_outside(root, folder)
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        _check_existing(folder, claim, note)
        _merge_earlier(queue, folder, claim, note)
        return folder
    start = _start_point(queue, claim, note)
    _forget_deleted(queue, folder)
    attempts.mkdir(parents=True, exist_ok=True)
    result = _run(queue.repo, "worktree", "add", "--quiet", *start[0], os.fspath(folder),
                  start[1])
    if result.returncode:
        raise CannotStart(f"cannot make the checkout {folder}: {_error(result)}")
    _merge_earlier(queue, folder, claim, note)
    return folder


def _merge_earlier(queue, folder, claim, note):
    """Merge the branch of the attempt that `claim` continues, if that is still to be done.

    It is done while the checkout is untouched: at the claimed base, with nothing changed. A
    conflict is left for the worker.
    """
    handover = claim.continues
    if handover is None:
        return
    head = _run(folder, "rev-parse", "HEAD")
    status = _run(folder, "status", "--porcelain")
    if (head.returncode or os.fsdecode(head.stdout).strip() != claim.base
            or status.returncode or status.stdout.strip()):
        return
    ref = queue.earlier_ref(claim)
    if ref is None:
        note(f"the work of PR {handover.pr} cannot be fetched: its branch was deleted, and "
             "the remote has no other copy. The checkout is at the base, without it")
        return
    branch = ref.removeprefix("refs/heads/")
    commit = queue.fetch_ref(ref)
    merged = _run(folder, "merge", "--ff", "--no-edit", "-m",
                  f"Continue PR #{handover.pr} ({handover.attempt})", commit)
    if not merged.returncode:
        return
    unmerged = _run(folder, "diff", "--name-only", "--diff-filter=U", "-z")
    paths = [path for path in os.fsdecode(unmerged.stdout).split("\0") if path]
    if not paths:
        raise CannotStart(f"cannot merge {branch} into {folder}: {_error(merged)}")
    note(f"merging {branch} conflicts in {', '.join(paths)}: the merge is left for you. Resolve "
         "it in the checkout and commit")


def _forget_deleted(queue, folder):
    """Let Git forget a checkout in `folder` that was deleted by hand, and no other one.

    `git worktree prune` would forget every checkout that is not there now, such as one on a disk
    that is not mounted, and `add --force` would check a branch out twice.
    """
    if folder.is_dir():
        folder.rmdir()  # it is empty
    # This fails, and changes nothing, if Git knows no checkout there or it is locked.
    _run(queue.repo, "worktree", "remove", os.fspath(folder))


def _check_existing(folder, claim, note):
    top = _run(folder, "rev-parse", "--show-toplevel") if folder.is_dir() else None
    # In a plain folder, Git answers for the checkout around it.
    if (top is None or top.returncode
            or not os.path.samefile(os.fsdecode(top.stdout.rstrip(b"\r\n")), folder)):
        raise CannotStart(f"{folder} is there already and is not a Git checkout: move it away")
    head = _run(folder, "symbolic-ref", "--quiet", "--short", "HEAD")
    branch = os.fsdecode(head.stdout.rstrip(b"\r\n"))
    if head.returncode:
        note(f"the checkout is on no branch, as during a rebase; {claim.attempt} works on "
             f"{claim.branch}")
    elif branch != claim.branch:
        raise CannotStart(f"{folder} is on {branch}, not {claim.branch}, so it belongs to other "
                          "work: move it away, or switch it back")


def _start_point(queue, claim, note):
    """Return the options and the commit or branch that `git worktree add` is to get."""
    saved = (queue.fetch_branch(claim.branch, fresh=True) if queue.has_branch(claim.branch)
             else None)
    ref = f"refs/heads/{claim.branch}"
    if _run(queue.repo, "rev-parse", "--verify", "--quiet", ref).returncode == 0:
        if saved is None or _contains(queue, ref, saved):
            return [], claim.branch  # it has everything, and perhaps more
        if _contains(queue, saved, ref):
            return ["-B", claim.branch], saved
        note(f"{claim.branch} here and on the remote have each moved on their own; the checkout "
             "has the one here")
        return [], claim.branch
    if saved is not None:
        return ["-b", claim.branch], saved
    if _run(queue.repo, "cat-file", "-e", f"{claim.base}^{{commit}}").returncode:
        queue.fetch_branch(claim.target or queue.default_branch())
    return ["-b", claim.branch], claim.base


def _contains(queue, commit, ancestor):
    """Whether `ancestor` is in the history of `commit`. Each is a commit or a full ref."""
    result = _run(queue.repo, "merge-base", "--is-ancestor", ancestor, commit)
    if result.returncode not in (0, 1):
        raise GitError(f"git merge-base failed: {_error(result)}")
    return result.returncode == 0


def _run(directory, *args):
    return subprocess.run(
        ["git", "-C", os.fspath(directory), *args], stdin=subprocess.DEVNULL, capture_output=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})


def _error(result):
    return result.stderr.decode(errors="replace").strip()
