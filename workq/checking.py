"""Check that this machine and clone can run a workq worker, without changing anything."""
import os
import platform
import re
import secrets
import subprocess
import sys
from dataclasses import dataclass

from workq.github import GitHubError, Repo, login

GIT_FIX = "install Git 2.29 or later from https://git-scm.com/downloads"
PYTHON_FIX = "install Python 3.11 or later from https://www.python.org/downloads/"
GH_FIX = "install the GitHub CLI from https://cli.github.com"
LOGIN_FIX = "the operator runs `gh auth login` themselves"
CREDENTIALS_FIX = "run `gh auth setup-git` (safe to repeat)"
PUSH_FIX = ("make sure Git can push to origin with your SSH key or credential helper, then run "
            "`workq check-setup` again")
WRITE_FIX = "accept the invitation on GitHub, or ask the project's lead for write access"
REPO_FIX = "ask the maintainer to run `workq init` in a clone of the repo"
NETWORK_FIX = "check your network connection and run `workq check-setup` again"
PUSH_TIMEOUT = 15

_TOKENS = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{8,}|github_pat_[A-Za-z0-9_]{8,})\b")
_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/@\s]+@")
_NETWORK = re.compile(r"connect|resolve|network|timed out|timeout|offline|unreachable|tls|"
                      r"proxy|could not|failed to|no such host|api\.github\.com", re.I)
# What Git says if it has no login and is not allowed to ask for one. It is not a network problem.
_NO_GIT_LOGIN = re.compile(r"could not read (username|password)|terminal prompts disabled", re.I)
_NOT_LOGGED_IN = re.compile(r"not logged|auth login|no oauth|not authenticated|authentication", re.I)


@dataclass(frozen=True)
class Check:
    """The outcome of one setup check."""

    name: str
    status: str  # "ok", "failed" or "skipped"
    detail: str
    fix: str | None = None

    @property
    def ok(self):
        return self.status == "ok"

    @property
    def fixable(self):
        return self.status != "ok"

    def to_data(self):
        return {"name": self.name, "status": self.status, "detail": self.detail, "fix": self.fix}

    def line(self):
        label = {"ok": "ok", "failed": "FAIL", "skipped": "skip"}[self.status]
        text = f"{label:<4} {self.name}: {self.detail}"
        if self.fix:
            text += f" — fix: {self.fix}"
        return text


def _ok(name, detail):
    return Check(name, "ok", detail)


def _failed(name, detail, fix):
    return Check(name, "failed", detail, fix)


def _skipped(name, detail):
    return Check(name, "skipped", detail)


def _first_line(text):
    lines = [line.strip() for line in str(text).splitlines() if line.strip()]
    return lines[0] if lines else ""


def _redact(text):
    text = _USERINFO.sub(r"\1[redacted]@", str(text))
    return _TOKENS.sub("[redacted]", text)


def _looks_network(text):
    return bool(_NETWORK.search(text)) and not _NO_GIT_LOGIN.search(text)


def _run(command, repo=None, timeout=None, env=None):
    """Run a read-only command and return (code, stdout, stderr), with code None if it is missing."""
    settings = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1",
                **(env or {})}
    try:
        result = subprocess.run(
            command, cwd=repo, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            errors="replace", env=settings, timeout=timeout)
    except FileNotFoundError:
        return None, "", ""
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout} seconds"
    except OSError as error:
        return None, "", str(error)
    return result.returncode, result.stdout, result.stderr


def _push_env():
    env = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    ssh = env.get("GIT_SSH_COMMAND") or os.environ.get("GIT_SSH_COMMAND") or "ssh"
    if "BatchMode" not in ssh:
        env["GIT_SSH_COMMAND"] = ssh + " -o BatchMode=yes"
    return env


def _python_version():
    return tuple(sys.version_info[:3]), platform.python_version()


def check_git():
    code, out, err = _run(["git", "--version"])
    if code is None:
        return _failed("git", "git is not installed", GIT_FIX)
    if code != 0:
        return _failed("git", f"git --version failed: {_redact(_first_line(err)) or 'unknown error'}",
                       GIT_FIX)
    version = _first_line(out) or _first_line(err)
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", version)
    if not match or (int(match.group(1)), int(match.group(2))) < (2, 29):
        return _failed("git", f"{version or 'git version unknown'} is older than 2.29", GIT_FIX)
    return _ok("git", version)


def check_git_identity(repo, git_ok):
    if not git_ok:
        return _skipped("git-identity", "cannot check: git is not usable")
    name_code, name_out, _ = _run(["git", "-C", str(repo), "config", "--get", "user.name"])
    email_code, email_out, _ = _run(["git", "-C", str(repo), "config", "--get", "user.email"])
    name = name_out.strip() if name_code == 0 else ""
    email = email_out.strip() if email_code == 0 else ""
    missing = []
    if not name:
        missing.append("user.name")
    if not email:
        missing.append("user.email")
    if not missing:
        return _ok("git-identity", "user.name and user.email are set")
    fixes = []
    if not name:
        fixes.append('git config --global user.name "NAME"')
    if not email:
        fixes.append('git config --global user.email "YOU@example.com"')
    return _failed("git-identity", f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} "
                                   "not set", " and ".join(fixes))


def check_python(version=None, display=None):
    if version is None or display is None:
        version, display = _python_version()
    version = tuple(version[:3])
    if version >= (3, 11):
        return _ok("python", f"Python {display}")
    return _failed("python", f"Python {display} is older than 3.11", PYTHON_FIX)


def check_gh():
    code, out, err = _run(["gh", "--version"])
    if code is None:
        return _failed("gh", "gh is not installed", GH_FIX)
    if code != 0:
        return _failed("gh", f"gh --version failed: {_redact(_first_line(err)) or 'unknown error'}",
                       GH_FIX)
    return _ok("gh", _first_line(out) or _first_line(err) or "gh is installed")


def check_gh_login(gh_ok):
    if not gh_ok:
        return _skipped("gh-login", "cannot check: gh is not installed"), None
    try:
        name = login()
    except GitHubError as error:
        message = _redact(str(error))
        if _looks_network(message):
            return _failed("gh-login", f"cannot reach GitHub: {_first_line(message)}",
                           NETWORK_FIX), None
        if _NOT_LOGGED_IN.search(message):
            return _failed("gh-login", "gh is not logged in", LOGIN_FIX), None
        return _failed("gh-login", f"cannot tell who gh is logged in as: {_first_line(message)}",
                       LOGIN_FIX), None
    return _ok("gh-login", f"logged in as {name}"), name


def check_git_credentials(repo, git_ok):
    if not git_ok:
        return _skipped("git-credentials", "cannot check: git is not usable")
    code, out, err = _run(["git", "-C", str(repo), "remote", "get-url", "origin"])
    if code is None:
        return _skipped("git-credentials", "cannot check: git is not usable")
    if code != 0:
        return _failed("git-credentials", "this clone has no origin remote",
                       "run `workq check-setup` in a clone of the repo with an origin remote")
    url = _first_line(out)
    https = url.lower().startswith("https://")
    env = _push_env()
    code, out, err = _run(["git", "-C", str(repo), "ls-remote", "origin", "HEAD"],
                          timeout=PUSH_TIMEOUT, env=env)
    if code != 0:
        message = _redact(_first_line(err) or _first_line(out) or "unknown error")
        if code == 124 or _looks_network(message):
            fix = NETWORK_FIX
        elif https:
            fix = CREDENTIALS_FIX
        else:
            fix = PUSH_FIX
        return _failed("git-credentials", f"cannot reach origin: {message}", fix)
    commits = [line.split()[0] for line in out.splitlines() if line.strip()]
    commit = commits[0] if commits else ""
    if commit and _run(["git", "-C", str(repo), "cat-file", "-e", f"{commit}^{{commit}}"])[0] != 0:
        commit = ""
    if not commit:
        code, out, _ = _run(["git", "-C", str(repo), "rev-parse", "--verify", "HEAD"])
        commit = out.strip() if code == 0 else ""
    if not commit:
        return _failed("git-credentials", "origin has no commit to test a push with",
                       "ask the maintainer to push the repository's initial commit")
    branch = f"refs/heads/workq-check-setup-{secrets.token_hex(8)}"
    code, out, err = _run(
        ["git", "-C", str(repo), "push", "--dry-run", "origin", f"{commit}:{branch}"],
        timeout=PUSH_TIMEOUT, env=env)
    if code == 0:
        return _ok("git-credentials", "Git can push to origin")
    message = _redact(_first_line(err) or _first_line(out) or "unknown error")
    if code == 124 or _looks_network(message):
        return _failed("git-credentials", f"cannot push to origin: {message}", NETWORK_FIX)
    fix = CREDENTIALS_FIX if https else PUSH_FIX
    return _failed("git-credentials", f"cannot push to origin: {message}", fix)


def check_write_access(repo, git_ok, gh_ok, login_ok, login_name):
    if not git_ok:
        return _skipped("write-access", "cannot check: git is not usable")
    if not gh_ok:
        return _skipped("write-access", "cannot check: gh is not installed")
    if not login_ok:
        return _skipped("write-access", "cannot check: gh is not logged in")
    try:
        access = Repo(repo).access()
    except GitHubError as error:
        message = _redact(str(error))
        if _looks_network(message):
            return _failed("write-access", f"cannot reach GitHub: {_first_line(message)}",
                           NETWORK_FIX)
        return _failed("write-access",
                       f"cannot read repository access: {_first_line(message)}",
                       "run this in a clone of the repo whose origin is on GitHub")
    who = login_name or "the GitHub login"
    if access.can_write:
        return _ok("write-access", f"{who} has write access to {access.name}")
    if access.can_write is False:
        detail = f"{who} does not have write access to {access.name}"
    else:
        detail = f"GitHub did not say whether {who} has write access to {access.name}"
    return _failed("write-access", detail,
                   f"accept the invitation at {access.url}/invitations, or ask the project's lead "
                   "for write access")


def check_workq_repo(repo, git_ok):
    if not git_ok:
        return _skipped("workq-repo", "cannot check: git is not usable")
    code, out, err = _run(["git", "-C", str(repo), "remote", "get-url", "origin"])
    if code is None:
        return _skipped("workq-repo", "cannot check: git is not usable")
    if code != 0:
        return _failed("workq-repo", "this clone has no origin remote",
                       "run `workq check-setup` in a clone of the repo with an origin remote")
    remote = _first_line(out)
    code, out, err = _run(["git", "-C", str(repo), "ls-remote", remote, "refs/heads/work-queue"])
    if code is None:
        return _skipped("workq-repo", "cannot check: git is not usable")
    if code != 0:
        message = _redact(_first_line(err) or _first_line(out) or "unknown error")
        if _looks_network(message):
            return _failed("workq-repo", f"cannot reach origin: {message}", NETWORK_FIX)
        return _failed("workq-repo", f"cannot read origin: {message}",
                       "check the origin remote of this clone, then run `workq check-setup` again")
    if not out.strip():
        return _failed("workq-repo", "origin has no work-queue branch", REPO_FIX)
    return _ok("workq-repo", "work-queue branch exists on origin")


def check_setup(repo="."):
    """Run every setup check and return the results in the order of docs/BOOTSTRAP.md."""
    git = check_git()
    git_ok = git.ok
    gh = check_gh()
    gh_ok = gh.ok
    gh_login, login_name = check_gh_login(gh_ok)
    return [
        git,
        check_git_identity(repo, git_ok),
        check_python(),
        gh,
        gh_login,
        check_git_credentials(repo, git_ok),
        check_write_access(repo, git_ok, gh_ok, gh_login.ok, login_name),
        check_workq_repo(repo, git_ok),
    ]


def to_data(checks):
    """Return the JSON facts for `checks`, matching what the text lines say."""
    return {"ok": all(check.ok for check in checks),
            "checks": [check.to_data() for check in checks]}
