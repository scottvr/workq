"""Notice when this copy of workq is behind the default branch of its remote.

The check runs at most once a day for each copy and remembers that beside the ledger, never in a
repo. It only runs `git ls-remote`, never updates anything, and any failure is silent.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from workq.ledger import default_path as ledger_path

DISABLE_ENV = "WORKQ_NO_UPDATE_CHECK"
TIMEOUT = 5  # seconds to wait for the remote
_STATE_NAME = "update-check.json"
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def notice(stream=None):
    """Print one line on `stream` (stderr by default) when this copy is outdated."""
    message = check_for_update()
    if message:
        print(message, file=stream or sys.stderr)


def check_for_update(now=None, package=None):
    """Return the warning line for this copy, or None. Never raises."""
    if os.environ.get(DISABLE_ENV) == "1":
        return None
    try:
        module = Path(package or __file__).resolve()
        return _check(now or datetime.now(timezone.utc), module)
    except Exception:
        return None


def _check(now, module):
    package_dir = module.parent
    root = package_dir.parent
    if (root / ".git").exists():
        key = f"clone:{root}"
        if not _due(key, now):
            return None
        _remember(key, now)
        remote = _remote_head("origin", root)
        if remote is None:
            return None
        if _has_local_commit(root, remote) is False:
            return _message()
        return None

    direct = _direct_url(package_dir)
    if direct is None:
        return None
    url, commit = direct
    key = f"installed:{package_dir}"
    if not _due(key, now):
        return None
    _remember(key, now)
    remote = _remote_head(url)
    if remote is None or remote.lower() == commit.lower():
        return None
    return _message(url, _installer(package_dir))


def _direct_url(package_dir):
    """Return (url, commit) from the installer's direct_url.json, or None."""
    for info in sorted(package_dir.parent.glob("workq-*.dist-info")):
        path = info / "direct_url.json"
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        vcs = data.get("vcs_info") if isinstance(data, dict) else None
        if not isinstance(vcs, dict):
            return None
        url, commit = data.get("url"), vcs.get("commit_id")
        if isinstance(url, str) and url and isinstance(commit, str) and commit:
            return url, commit
        return None
    return None


def _installer(package_dir):
    """Return the name of the program that installed this copy, such as "pip" or "uv", or None."""
    for info in sorted(package_dir.parent.glob("workq-*.dist-info")):
        try:
            return (info / "INSTALLER").read_text(encoding="utf-8").strip().lower() or None
        except (OSError, ValueError):
            return None
    return None


def _remote_head(source, cwd=None):
    args = ["git"]
    if cwd is not None:
        args += ["-C", str(cwd)]
    args += ["ls-remote", "--quiet", source, "HEAD"]
    result = _run(args)
    if result is None or result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "HEAD" and _SHA.fullmatch(parts[0]):
            return parts[0].lower()
    return None


def _has_local_commit(root, commit):
    """Whether HEAD contains `commit`; None if Git cannot tell."""
    exists = _run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet",
                   f"{commit}^{{commit}}"])
    if exists is None:
        return None
    if exists.returncode == 1:
        return False
    if exists.returncode != 0:
        return None
    ancestor = _run(["git", "-C", str(root), "merge-base", "--is-ancestor", commit, "HEAD"])
    if ancestor is None:
        return None
    if ancestor.returncode == 0:
        return True
    if ancestor.returncode == 1:
        return False
    return None


def _run(args):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        # Not through a pipe: after a timeout, Python on Windows reads a pipe to its end, and Git's
        # helper for the network can keep it open for much longer.
        with tempfile.TemporaryFile() as out:
            result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.DEVNULL, timeout=TIMEOUT, env=env)
            out.seek(0)
            text = out.read().decode(errors="replace")
        return subprocess.CompletedProcess(args, result.returncode, text)
    except (OSError, subprocess.SubprocessError):
        return None


def _state_path():
    return ledger_path().with_name(_STATE_NAME)


def _read_state(path=None):
    path = path or _state_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    copies = data.get("copies") if isinstance(data, dict) else None
    return copies if isinstance(copies, dict) else {}


def _due(key, now):
    stamp = _read_state().get(key)
    if not isinstance(stamp, str):
        return True
    try:
        last = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return last.astimezone(timezone.utc).date() != now.astimezone(timezone.utc).date()


def _remember(key, now):
    try:
        path = _state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        copies = _read_state(path)
        copies[key] = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"copies": copies}, indent=2, sort_keys=True) + "\n",
                             encoding="utf-8")
        os.replace(temporary, path)
    except (OSError, TypeError, ValueError):
        pass


def _message(url=None, installer=None):
    return f"workq: this copy is behind its remote; update with `{_update_command(url, installer)}`"


def _update_command(url=None, installer=None):
    """Return the command that updates a copy installed from `url`, or without one, a clone."""
    if url is None:
        return "git pull"
    source = url if url.startswith("git+") else f"git+{url}"
    # `pip install -U` keeps the installed copy if the version number is still the same.
    command = "pip install --force-reinstall" if installer == "pip" else "uv tool install --reinstall"
    return f"{command} {source}"
