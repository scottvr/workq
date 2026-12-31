"""Save work in progress on an attempt's branch, as `workq save` does."""
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from workq.claims import (ClaimsError, DEFAULT_LEASE, DeadlinePassed, GitError, NotOwner, Queue,
                          retrying)

_ATTEMPT_BRANCH = re.compile(r"^workq/(wq-[0-9a-f]{8})/(at-[0-9a-f]{8})$")
_SAFE_ENV_NAMES = {".env.example", ".env.sample", ".env.template"}
_KEY_SUFFIXES = (".p12", ".pfx", ".ppk", ".jks", ".keystore")
_SECRET_CONFIG_NAMES = {
    ".git-credentials", ".netrc", ".pypirc", "credentials.json", "secret.json",
    "secrets.json",
}
_PRIVATE_KEY = re.compile(
    rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----", re.IGNORECASE)
_TOKEN_PATTERNS = (
    re.compile(rb"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    re.compile(rb"\bnpm_[A-Za-z0-9]{36}\b"),
    re.compile(rb"(?i)_authToken\s*=\s*[A-Za-z0-9._~+/-]{8,}"),
    re.compile(rb"\bsk-(?:ant|proj|svcacct|admin)-[A-Za-z0-9_-]{20,}\b"),
)


class SaveError(ClaimsError):
    """The work cannot be saved as things stand. Nothing was committed or pushed."""


def save_work(repo, message, *, now=None, worker_version=None, note=lambda message: None):
    """Commit, push and, if due, renew the claim of the attempt checked out at `repo`."""
    if not isinstance(message, str) or not message.strip():
        raise SaveError("a commit message is required")
    top = _checkout(repo)
    queue = Queue(top)
    branch = _branch(top)
    _owned_claim(queue, branch)
    _refuse_conflicts(top)
    paths = _changed_paths(top)
    _refuse_secrets(top, paths)
    _refuse_committed_secrets(top, queue, branch, _owned_claim(queue, branch))
    if paths:
        _commit(top, message.strip())
    claim = _owned_claim(queue, branch)
    _push(queue, top, branch)
    when = datetime.now(timezone.utc) if now is None else now
    if claim.expires_at - when < DEFAULT_LEASE / 2:
        try:
            return retrying(lambda: queue.renew(
                claim.task, claim.attempt, lease=DEFAULT_LEASE, now=now,
                worker_version=worker_version))
        except DeadlinePassed as error:
            note(f"work was saved, but the claim could not be renewed: {error}")
        except NotOwner as error:
            raise SaveError(f"work was saved, but the claim is no longer yours: {error}") from error
    return claim


def _checkout(repo):
    result = _run(repo, "rev-parse", "--show-toplevel")
    if result.returncode != 0:
        raise SaveError("save needs a Git checkout")
    return Path(os.fsdecode(result.stdout.rstrip(b"\r\n")))


def _branch(top):
    result = _run(top, "symbolic-ref", "--quiet", "--short", "HEAD")
    if result.returncode != 0:
        raise SaveError("save only works on an attempt's branch; this checkout is detached")
    branch = os.fsdecode(result.stdout.rstrip(b"\r\n"))
    if not _ATTEMPT_BRANCH.fullmatch(branch):
        raise SaveError(f"save only works on an attempt's branch "
                        f"(workq/<task>/<attempt>), not {branch!r}")
    return branch


def _owned_claim(queue, branch):
    match = _ATTEMPT_BRANCH.fullmatch(branch)
    task, attempt = match.groups()
    snapshot = queue.load()
    claim = snapshot.claims.get(task)
    if claim is None:
        raise SaveError(f"{task} has no claim record, so {attempt} no longer owns it; "
                        "nothing was pushed")
    if claim.attempt != attempt or claim.branch != branch:
        raise SaveError(f"{task} belongs to {claim.attempt} ({claim.worker}), so {attempt} "
                        "no longer owns it; nothing was pushed")
    if claim.state == "submitted":
        where = f" as PR {claim.pr}" if claim.pr else ""
        raise SaveError(f"{task} is submitted{where}, so save changes nothing. Changes a "
                        "review asks for are committed and pushed with Git, as "
                        "docs/BOOTSTRAP.md describes.")
    if claim.state != "claimed":
        raise SaveError(f"{task} is {claim.state}, so {attempt} no longer owns it; "
                        "nothing was pushed")
    return claim


def _changed_paths(top):
    tracked = _git_bytes(top, "diff", "--name-only", "-z", "HEAD")
    untracked = _git_bytes(top, "ls-files", "--others", "--exclude-standard", "-z")
    return sorted({os.fsdecode(path) for path in (tracked + untracked).split(b"\0") if path})


def _refuse_conflicts(top):
    output = _git_bytes(top, "ls-files", "-u", "-z")
    paths = sorted({os.fsdecode(entry.partition(b"\t")[2]) for entry in output.split(b"\0")
                    if b"\t" in entry})
    if paths:
        raise SaveError(
            "cannot save with unresolved merge conflicts in " + ", ".join(paths)
            + "; resolve them first, then run save again")


def _refuse_secrets(top, paths):
    found = []
    for relative in paths:
        path = top / relative
        if not path.is_file():
            continue
        if _secret_by_name(path.name):
            found.append(relative)
            continue
        try:
            if _in_head(top, relative):
                result = _run(top, "diff", "--unified=0", "--no-color", "--no-ext-diff",
                              "HEAD", "--", relative)
                if result.returncode != 0:
                    raise GitError(f"git diff failed: {_error(result)}")
                content = _added_lines(result.stdout)
            else:
                content = path.read_bytes()
        except OSError:
            continue
        if _secret_by_content(content):
            found.append(relative)
    if found:
        names = ", ".join(found)
        raise SaveError(
            f"possible secret in {names}; nothing was committed or pushed. To fix, remove it "
            "from the changes or add it to .gitignore (keep a safe example such as "
            ".env.example), then run save again")


def _in_head(top, relative):
    result = _run(top, "ls-tree", "--name-only", "-z", "HEAD", "--", relative)
    if result.returncode != 0:
        raise GitError(f"git ls-tree failed: {_error(result)}")
    return bool(result.stdout.strip(b"\0"))


def _added_lines(patch):
    lines = []
    in_hunk = False
    for line in patch.splitlines():
        if line.startswith(b"@@"):
            in_hunk = True
        elif in_hunk and line.startswith(b"+"):
            lines.append(line[1:])
    return b"\n".join(lines)


def _refuse_committed_secrets(top, queue, branch, claim):
    if queue.has_branch(branch):
        remote = queue.fetch_branch(branch, fresh=True)
        revision_range = ["HEAD", f"^{remote}"]
    else:
        revision_range = [f"{claim.base}..HEAD"]
    commits = _git_bytes(top, "rev-list", "--reverse", *revision_range).decode().split()
    found = []
    for commit in commits:
        changed = _git_bytes(
            top, "diff-tree", "--no-commit-id", "--root", "-r", "--name-only",
            "--diff-filter=ACMR", "-z", commit)
        for raw in changed.split(b"\0"):
            if not raw:
                continue
            relative = os.fsdecode(raw)
            if _secret_by_name(Path(relative).name):
                found.append((commit, relative))
                continue
            result = _run(top, "show", "--format=", "--unified=0", "--no-color",
                          "--no-ext-diff", commit, "--", relative)
            if result.returncode != 0:
                raise GitError(f"git show failed: {_error(result)}")
            if _secret_by_content(_added_lines(result.stdout)):
                found.append((commit, relative))
    if found:
        details = ", ".join(f"{relative} in commit {commit[:12]}" for commit, relative in found)
        raise SaveError(
            f"a secret is committed in {details}; nothing was pushed. It has to be taken out "
            "of the commit before saving: amend or rewrite the commit, because a later commit "
            "that deletes it would still publish it")


def _secret_by_name(name):
    lower = name.lower()
    if lower in _SAFE_ENV_NAMES:
        return False
    if lower == ".env" or lower.startswith(".env.") or lower.endswith(".env"):
        return True
    if lower in _SECRET_CONFIG_NAMES:
        return True
    if lower.endswith(".pub"):
        return False
    if lower in {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}:
        return True
    if re.fullmatch(r"id_(?:rsa|dsa|ecdsa|ed25519)(?:\..*)?", lower):
        return True
    return lower.endswith(_KEY_SUFFIXES)


def _secret_by_content(content):
    return _PRIVATE_KEY.search(content) is not None or any(
        pattern.search(content) for pattern in _TOKEN_PATTERNS)


def _commit(top, message):
    added = _run(top, "add", "-A")
    if added.returncode != 0:
        raise GitError(f"git add failed: {_error(added)}")
    committed = _run(top, "commit", "--quiet", "-m", message)
    if committed.returncode != 0:
        raise GitError(f"git commit failed: {_error(committed)}")


def _push(queue, top, branch):
    head = _git_bytes(top, "rev-parse", "HEAD").decode().strip()
    try:
        queue.push_branch(head, branch)
    except GitError as error:
        raise GitError(f"{error}; the commit is kept locally, run save again") from error


def _git_bytes(top, *args):
    result = _run(top, *args)
    if result.returncode != 0:
        raise GitError(f"git {args[0]} failed: {_error(result)}")
    return result.stdout


def _run(directory, *args):
    return subprocess.run(
        ["git", "-C", os.fspath(directory), *args], capture_output=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})


def _error(result):
    return result.stderr.decode(errors="replace").strip()
