"""Read and resolve the repository and operator settings for workq."""
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from workq.claims import Queue

REPO_PATH = ".workq/settings.toml"
DEFAULTS = {
    "enabled": False,
    "use": "announce",
    "protocol": "irc",
    "server": "",
    "port": 6667,
    "channel": "",
}
_CHAT_KEYS = tuple(DEFAULTS)
_OPERATOR_KEYS = ("enabled", "server", "port")
_SECRET_WORDS = {"password", "passwd", "passphrase", "secret", "credential",
                 "authorization", "bearer"}
_SECRET_PAIRS = {("api", "key"), ("access", "key"), ("private", "key")}


def _looks_secret(key):
    words = [part for part in re.split(r"[._\-\s]+", key.lower()) if part]
    if not words:
        return False
    if any(word in _SECRET_WORDS for word in words):
        return True
    if words[-1] == "token":
        return True
    return any(pair in _SECRET_PAIRS for pair in zip(words, words[1:]))


@dataclass
class Settings:
    default_branch: str
    repo_present: bool = False
    operator_present: bool = False
    operator_path: str = ""
    chat: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    allowed: bool = False
    repo_yes: bool = False
    operator_yes: bool = False
    warnings: list = field(default_factory=list)
    errors: list = field(default_factory=list)

    def to_data(self):
        return {
            "repo": {"branch": self.default_branch, "path": REPO_PATH,
                     "present": self.repo_present},
            "operator": {"path": self.operator_path, "present": self.operator_present},
            "settings": {"chat": dict(self.chat)},
            "sources": {f"chat.{key}": self.sources[key] for key in _CHAT_KEYS},
            "chat": {"allowed": self.allowed, "repo_yes": self.repo_yes,
                     "operator_yes": self.operator_yes,
                     "missing_yes": self.missing_yes(),
                     "missing_settings": self.missing_settings()},
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }

    def missing_yes(self):
        missing = []
        if not self.repo_yes:
            missing.append("repo")
        if not self.operator_yes:
            missing.append("operator")
        return missing

    def missing_settings(self):
        if not (self.repo_yes and self.operator_yes):
            return []
        missing = []
        repo_file = f"{REPO_PATH} on {self.default_branch}"
        if not str(self.chat.get("server", "")).strip():
            missing.append({"setting": "server", "files": [repo_file, self.operator_path]})
        if not str(self.chat.get("channel", "")).strip():
            missing.append({"setting": "channel", "files": [repo_file]})
        return missing


def operator_path(env=None):
    """Return the operator's workq settings path under XDG_CONFIG_HOME or ~/.config."""
    env = os.environ if env is None else env
    base = env.get("XDG_CONFIG_HOME", "")
    # The XDG specification says to ignore a relative path, which here could land inside a repo.
    root = Path(base) if os.path.isabs(base) else Path.home() / ".config"
    return root / "workq" / "settings.toml"


def build_settings(queue, *, env=None):
    """Read the repo default branch and operator settings and resolve the effective values."""
    branch = queue.default_branch()
    repo_label = f"{REPO_PATH} on {branch}"
    repo_text = None
    repo_present = False
    repo_values, repo_warnings, repo_errors = {}, [], []
    try:
        commit = queue.fetch_branch(branch)
        raw = queue.read_file(commit, REPO_PATH)
    except (UnicodeDecodeError, ValueError) as error:
        repo_present = True
        repo_errors.append(f"{repo_label}: not valid UTF-8: {error}")
    else:
        if raw is not None:
            repo_present = True
            repo_text = raw
    if repo_text is not None:
        repo_values, repo_warnings, repo_errors = _parse_file(
            repo_text, repo_label, operator=False)

    path = operator_path(env)
    op_label = str(path)
    op_present = path.exists()
    op_values, op_warnings, op_errors = {}, [], []
    if op_present:
        try:
            op_text = path.read_text(encoding="utf-8")
        except OSError as error:
            op_errors.append(f"{op_label}: cannot read: {error}")
        except UnicodeDecodeError as error:
            op_errors.append(f"{op_label}: not valid UTF-8: {error}")
        else:
            op_values, op_warnings, op_errors = _parse_file(
                op_text, op_label, operator=True)

    if repo_errors:
        repo_values = {}
    if op_errors:
        op_values = {}
    repo_yes = bool(repo_values.get("enabled", False)) and not repo_errors
    operator_yes = bool(op_values.get("enabled", False)) and not op_errors

    resolved, sources = {}, {}
    for key in _CHAT_KEYS:
        if key == "enabled":
            if key in repo_values:
                resolved[key], sources[key] = repo_values[key], "repo"
            else:
                resolved[key], sources[key] = DEFAULTS[key], "default"
        elif key in repo_values:
            resolved[key], sources[key] = repo_values[key], "repo"
        elif key in ("server", "port") and key in op_values:
            resolved[key], sources[key] = op_values[key], "operator"
        else:
            resolved[key], sources[key] = DEFAULTS[key], "default"

    result = Settings(
        default_branch=branch,
        repo_present=repo_present,
        operator_present=op_present,
        operator_path=op_label,
        chat=resolved,
        sources=sources,
        allowed=False,
        repo_yes=repo_yes,
        operator_yes=operator_yes,
        warnings=repo_warnings + op_warnings,
        errors=repo_errors + op_errors,
    )
    result.allowed = repo_yes and operator_yes and not result.missing_settings()
    return result


def _parse_file(text, display, *, operator):
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        return {}, [], [f"{display}: invalid TOML: {error}"]
    errors = []
    secret_keys = set()
    for path in _secret_paths(data, ""):
        secret_keys.add(path)
        errors.append(f"{display}: {path} looks like a secret; settings files must not hold "
                      "passwords or tokens. Keep secrets in the environment or a keychain.")
    warnings = []
    allowed = _OPERATOR_KEYS if operator else _CHAT_KEYS
    for key, value in data.items():
        if key != "chat":
            if _looks_secret(key):
                continue
            if isinstance(value, dict):
                warnings.append(f"{display}: unknown section [{key}] ignored")
            else:
                warnings.append(f"{display}: unknown key {key} ignored")
    chat = data.get("chat")
    if chat is None:
        return {}, warnings, errors
    if not isinstance(chat, dict):
        errors.append(f"{display}: chat must be a table")
        return {}, warnings, errors
    values = {}
    for key, value in chat.items():
        field_name = f"chat.{key}"
        if _looks_secret(key):
            continue
        if key not in allowed:
            warnings.append(f"{display}: unknown key {field_name} ignored")
            continue
        problem = _validate(key, value)
        if problem:
            errors.append(f"{display}: {field_name} {problem}")
        else:
            values[key] = value
    if errors:
        values = {}
    return values, warnings, errors


def _secret_paths(table, prefix):
    for key, value in table.items():
        path = f"{prefix}.{key}" if prefix else key
        if _looks_secret(key):
            yield path
        elif isinstance(value, dict):
            yield from _secret_paths(value, path)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                if isinstance(item, dict):
                    yield from _secret_paths(item, f"{path}[{index}]")


def _validate(key, value):
    if key == "enabled":
        if type(value) is not bool:
            return f"must be a boolean, not {type(value).__name__}"
    elif key == "use":
        if not isinstance(value, str):
            return f"must be a string, not {type(value).__name__}"
        if value != "announce":
            return 'must be "announce" for now'
    elif key in ("protocol", "server", "channel"):
        if not isinstance(value, str):
            return f"must be a string, not {type(value).__name__}"
        if key == "protocol" and not value:
            return "must not be empty"
    elif key == "port":
        if type(value) is not int:
            return f"must be an integer, not {type(value).__name__}"
        if not 1 <= value <= 65535:
            return "must be between 1 and 65535"
    return None
