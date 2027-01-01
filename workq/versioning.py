"""Find and report which version of workq this copy is, without network access."""
import os
import re
import subprocess
from pathlib import Path

from workq import __version__
from workq.updating import _direct_url, _installer, _update_command

UNKNOWN = f"{__version__}+unknown"
_COMMIT = re.compile(r"[0-9a-fA-F]{4,64}")
_VERSION_LABEL = re.compile(
    r"(?P<base>[0-9]+(?:\.[0-9A-Za-z-]+)*)\+(?:(?P<commit>[0-9a-fA-F]{4,40})(?:\.dirty)?|unknown)\Z")
_CACHE = {}
HOME = "https://github.com/scottvr/workq"  # where a copy comes from that does not say


def clear_cache():
    """Forget what was learned about other copies' versions in this process."""
    _CACHE.clear()


def _package_dir(package=None):
    path = Path(package or __file__).resolve()
    return path if path.is_dir() else path.parent


def _run_git(args):
    try:
        result = subprocess.run(
            ["git", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
            errors="replace",
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def current_version(package=None):
    """Return the version label, with a short commit and .dirty when relevant. Never raises."""
    try:
        package_dir = _package_dir(package)
        root = package_dir.parent
        if (root / ".git").exists():
            commit = _run_git(["-C", str(root), "rev-parse", "--short=7", "HEAD"])
            if commit is None:
                return UNKNOWN
            short = commit.strip()
            if not _COMMIT.fullmatch(short):
                return UNKNOWN
            dirty = ""
            status = _run_git(["-C", str(root), "status", "--porcelain",
                               "--untracked-files=no"])
            if status is not None and status.strip():
                dirty = ".dirty"
            return f"{__version__}+{short.lower()}{dirty}"
        direct = _direct_url(package_dir)
        if direct is not None:
            _, commit = direct
            short = commit[:7].lower()
            if re.fullmatch(r"[0-9a-f]{4,40}", short):
                return f"{__version__}+{short}"
        return UNKNOWN
    except Exception:
        return UNKNOWN


def commit_of(label):
    """Return the commit in a version label, or None when it has no usable commit."""
    if not isinstance(label, str):
        return None
    match = _VERSION_LABEL.fullmatch(label)
    if not match or match.group("commit") is None:
        return None
    return match.group("commit").lower()


def _clone_root(package=None):
    return _package_dir(package).parent


def behind_main(label, package=None):
    """Whether this clone knows `label`'s commit and has workq/ commits it lacks on origin/HEAD."""
    commit = commit_of(label)
    if commit is None:
        return False
    root = _clone_root(package)
    if not (root / ".git").exists():
        return False
    key = (str(root), commit)
    if key in _CACHE:
        return _CACHE[key]
    out = _run_git(["-C", str(root), "rev-list", "--max-count=1",
                    f"{commit}..origin/HEAD", "--", "workq/"])
    behind = bool(out is not None and out.strip())
    _CACHE[key] = behind
    return behind


def reported_version(claim):
    """Return the effective version label of `claim`, or None when none was reported."""
    if claim is None:
        return None
    version = getattr(claim, "worker_version", None)
    if not version:
        return None
    if not isinstance(version, str):
        return UNKNOWN
    match = _VERSION_LABEL.fullmatch(version)
    if match is None:
        return UNKNOWN
    if getattr(claim, "version_attempt", None) != claim.attempt:
        return f"{match.group('base')}+unknown"
    return version


def known_version(claim):
    """Return the version label that the worker of this very attempt reported, or None.

    Unlike `reported_version`, it gives no stand-in for text that is not a label, or for a version
    left by another attempt.
    """
    version = claim.worker_version
    if (not isinstance(version, str) or not _VERSION_LABEL.fullmatch(version)
            or claim.version_attempt != claim.attempt):
        return None
    return version


def update_command(package=None):
    """Return the command that updates this copy. It uses no network."""
    package_dir = _package_dir(package)
    if (package_dir.parent / ".git").exists():
        return _update_command()
    direct = _direct_url(package_dir)
    return _update_command(direct[0] if direct else HOME, _installer(package_dir))


def version_text(label, *, claimed=False, package=None):
    """Return the text shown beside a worker for an effective version `label`."""
    if label is None:
        return "not reported"
    if claimed and commit_of(label) is not None and behind_main(label, package):
        return f"{label} (behind main)"
    return label


def version_data(label, *, claimed=False, package=None):
    """Return the JSON facts for an effective version `label`."""
    if label is None:
        return {"version": None, "behind_main": None}
    if not claimed or commit_of(label) is None:
        return {"version": label, "behind_main": None}
    return {"version": label, "behind_main": bool(behind_main(label, package))}
