"""Read and resolve the repository and operator settings for workq."""
import json
import os
import re
import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from workq.claims import ClaimsError, Queue
from workq.github import pushed_repo

REPO_PATH = ".workq/settings.toml"
TLS_PORT = 6697
# The most characters in a channel name that workq makes, with its #.
CHANNEL_LIMIT = 64
_MOST_HOURS = 24 * 365
# With `tls` on, the default port is TLS_PORT. The default channel of an IRC chat is named after the
# GitHub repo, as `_repo_channel` does it.
DEFAULTS = {
    "enabled": False,
    "use": "announce",
    "protocol": "irc",
    "server": "",
    "port": 6667,
    "tls": False,
    "channel": "",
    "password_env": "",
}
# What a Discord chat has instead. Its webhook's URL says where it is.
_DISCORD_DEFAULTS = {**{key: DEFAULTS[key] for key in ("enabled", "use", "protocol")},
                     "webhook_env": ""}
_REPO_KEYS = tuple(key for key in DEFAULTS if key != "password_env")
_OPERATOR_KEYS = ("enabled", "server", "port", "tls", "password_env", "webhook_env")
# Where a password may go is up to the operator alone, so a chat with one is checked against the
# operator's own file. These count as said there if it leaves them out.
_PASSWORD_DEFAULTS = {"port": TLS_PORT, "tls": True}
# GitHub logins, including those of bots and of accounts that a company manages.
_LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(?:\[bot\])?")
# A name that TOML allows without quotes, so that messages and `chat.NAME.key` stay unambiguous.
_NAME = re.compile(r"[A-Za-z0-9_-]+")
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SECRET_WORDS = {"password", "passwd", "passphrase", "secret", "credential",
                 "authorization", "bearer", "webhook"}
_SECRET_PAIRS = {("api", "key"), ("access", "key"), ("private", "key")}
# Whoever has the URL of a webhook can post with it, so one is taken out of a file's text before
# anything else reads that.
_WEBHOOK = re.compile(r"(?:https?://)?(?:[a-z0-9-]+\.)?discord(?:app)?\.com(?::[0-9]+)?/+api/+"
                      r"(?:v[0-9]+/+)?webhooks/+[0-9]+/+[^\s\"'<>]+", re.IGNORECASE)
_HIDDEN = "(webhook URL not shown)"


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
class Entry:
    """One chat, `[chat.NAME]`, resolved from the repo's and the operator's tables of that name."""
    name: str
    values: dict
    sources: dict
    repo_yes: bool
    operator_yes: bool
    # Which sides, "repo" or "operator", are off because something in them is wrong.
    wrong: list
    repo_file: str
    operator_file: str
    # What the operator's table says, whether or not the repo's overrules it.
    operator_values: dict = field(default_factory=dict)
    # Whether the variable that `webhook_env` names is set here, or None if it names none.
    webhook_set: bool | None = None

    @property
    def allowed(self):
        return not (self.wrong or self.missing_yes() or self.missing_settings()
                    or self.differing_settings())

    def speaks_irc(self):
        return self.values["protocol"].casefold() == "irc"

    def speaks_discord(self):
        return self.values["protocol"].casefold() == "discord"

    def unprintable(self):
        """Return the settings that could forge lines of output or hide text in a command."""
        return [key for key in ("server", "channel") if not self.values[key].isprintable()]

    def command(self):
        """Return the irc-stdio command for this chat, or None if there is none to give.

        It is quoted for a POSIX shell. irc-stdio takes a password only as an option, so the
        command leaves it out.
        """
        if not self.allowed or not self.speaks_irc() or self.unprintable():
            return None
        # `--name=value` also holds for a value that starts with a dash. The port is always there
        # because irc-stdio would otherwise take it from the environment variable IRC_PORT.
        words = ["irc-stdio", f"--host={self.values['server']}", f"--port={self.values['port']}"]
        if self.values["tls"]:
            words.append("--tls")
        words.append(f"--channel={self.values['channel']}")
        return shlex.join(words)

    def missing_yes(self):
        missing = []
        if not self.repo_yes:
            missing.append("repo")
        if not self.operator_yes:
            missing.append("operator")
        return missing

    def missing_settings(self):
        if self.missing_yes():
            return []
        if self.speaks_discord():
            return [] if self.values["webhook_env"] else [
                {"setting": "webhook_env", "files": [self.operator_file]}]
        missing = []
        if self.values["password_env"]:
            server, files = self.operator_values.get("server", ""), [self.operator_file]
        else:
            server, files = self.values["server"], [self.repo_file, self.operator_file]
        if not server.strip():
            missing.append({"setting": "server", "files": files})
        if not self.values["channel"].strip():
            missing.append({"setting": "channel", "files": [self.repo_file]})
        return missing

    def differing_settings(self):
        """Return where a chat with a password is not at the address in the operator's own file.

        Otherwise whoever can change the repo's file could have the password sent to them.
        """
        if self.speaks_discord():  # the webhook goes to no address that a file gives
            return []
        if not self.values["password_env"] or self.missing_yes():
            return []
        own = {**_PASSWORD_DEFAULTS, **self.operator_values}
        # A server that the operator did not name is missing, which missing_settings() says.
        return [{"setting": key, "value": self.values[key], "operator_value": own[key],
                 "file": self.operator_file}
                for key in ("server", "port", "tls")
                if str(own.get(key, "")).strip() and self.values[key] != own[key]]

    def setting_problems(self):
        """Return in words which settings are missing or differ, and in which files."""
        problems = []
        if missing := [f"{item['setting']} (set it in {' or '.join(item['files'])})"
                       for item in self.missing_settings()]:
            problems.append(f"missing: {', '.join(missing)}")
        # json.dumps escapes whatever could forge a line of output.
        if differing := [
                f"{item['setting']} ({json.dumps(item['value'])} in {self.repo_file}, but "
                f"{json.dumps(item['operator_value'])} "
                f"{'in' if item['setting'] in self.operator_values else 'if not set in'} "
                f"{item['file']})" for item in self.differing_settings()]:
            problems.append(f"differs: {', '.join(differing)}")
        if problems and self.values.get("password_env"):
            problems.append("a password goes only to the server, port and tls in the operator's "
                            "own file")
        return problems

    def to_data(self):
        discord = {"webhook_set": self.webhook_set} if self.speaks_discord() else {}
        return {"allowed": self.allowed, "repo_yes": self.repo_yes,
                "operator_yes": self.operator_yes, "wrong": list(self.wrong),
                "missing_yes": self.missing_yes(), "missing_settings": self.missing_settings(),
                "differing_settings": self.differing_settings(),
                "command": self.command(), **discord}


@dataclass(frozen=True)
class Lead:
    """The repo's `[lead]` table. With errors, nobody can tell who the leads are."""
    logins: tuple = ()
    errors: tuple = ()

    def includes(self, login):
        return login.casefold() in {name.casefold() for name in self.logins}


# The operator's `[worker]` table. `commands` gives a worker ID its own agent command, and a worker
# ID without one runs `command`. Without either there is no agent to run.
WORKER_DEFAULTS = {
    "command": (),
    "tasks_per_day": 3,
    "minutes_per_task": 120,
    "hours": "00:00-24:00",
    "save_every": 15,
    "look_every": 5,
    "commands": {},
    "presence": False,
    "take_over": False,
}
_COMMAND_EXAMPLE = 'command = ["claude", "-p"]'
_ID_EXAMPLE = 'alice-1 = ["claude", "-p"]'
_HOURS = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])-(?:([01][0-9]|2[0-3]):([0-5][0-9])|24:00)")


@dataclass(frozen=True)
class Worker:
    """The operator's `[worker]` table. With errors it has only defaults, and so no command."""
    values: dict
    sources: dict
    operator_file: str
    errors: tuple = ()

    @property
    def allowed(self):
        """Whether there is an agent to run, at least for some worker ID."""
        return not self.errors and bool(self.values["command"] or self.values["commands"])

    def command_for(self, name):
        """Return the command that the worker ID `name` runs, which is empty if there is none."""
        return self.values["commands"].get(name, self.values["command"])

    def to_data(self):
        return {"allowed": self.allowed, "wrong": bool(self.errors),
                "settings": {**self.values, "command": list(self.values["command"]),
                             "commands": {name: list(command) for name, command
                                          in self.values["commands"].items()}},
                "sources": dict(self.sources)}


def parse_hours(text):
    """Return the start and end of `HH:MM-HH:MM` in minutes after midnight, or None if wrong.

    An end before the start is on the next day. The whole day is 00:00-24:00, so an end that equals
    the start is wrong, because it could mean all day or never.
    """
    match = _HOURS.fullmatch(text)
    if not match:
        return None
    start = int(match[1]) * 60 + int(match[2])
    end = 24 * 60 if match[3] is None else int(match[3]) * 60 + int(match[4])
    return None if start == end else (start, end)


def within_hours(hours, time):
    """Return whether the local `time` is in `hours`, which include their start and not their end."""
    start, end = parse_hours(hours)
    now = time.hour * 60 + time.minute
    return start <= now < end if start < end else now >= start or now < end


@dataclass
class Settings:
    default_branch: str
    repo_present: bool = False
    operator_present: bool = False
    operator_path: str = ""
    chats: list = field(default_factory=list)
    lead: Lead | None = None  # None if the repo's file has no [lead] table
    worker: Worker | None = None  # None if the operator's file has no [worker] table
    takeover_after: int | None = None  # hours; None if nothing is offered
    warnings: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    # The names of the variables that the operator's file gives a chat's password or webhook in.
    chat_secrets: tuple = ()

    def to_data(self):
        return {
            "repo": {"branch": self.default_branch, "path": REPO_PATH,
                     "present": self.repo_present},
            "operator": {"path": self.operator_path, "present": self.operator_present},
            "settings": {"chat": {chat.name: dict(chat.values) for chat in self.chats}},
            "sources": {f"chat.{chat.name}.{key}": source
                        for chat in self.chats for key, source in chat.sources.items()},
            "chat": {chat.name: chat.to_data() for chat in self.chats},
            "worker": self.worker.to_data() if self.worker else None,
            "takeover_after": self.takeover_after,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


@dataclass
class _File:
    """What one settings file says. `chats` has an entry for every name, also for a wrong one."""
    chats: dict = field(default_factory=dict)
    wrong: set = field(default_factory=set)
    unreadable: bool = False
    warnings: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    lead: Lead | None = None
    worker: Worker | None = None
    chat_secrets: tuple = ()
    takeover_after: int | None = None  # hours, from the repo's [takeover] table

    @classmethod
    def broken(cls, error):
        # A file that cannot be read may well hold a [lead] table.
        return cls(unreadable=True, errors=[error], lead=Lead(errors=(error,)))

    def is_wrong(self, name):
        return self.unreadable or name in self.wrong


def read_lead(queue):
    """Return the default branch and the Lead in its settings, which is None without `[lead]`."""
    try:
        branch = queue.default_branch()
    except ClaimsError:
        if queue.has_head():
            raise
        return None, None  # the default branch has no commits, so it holds no settings
    repo, _ = _read_repo(queue, branch)
    return branch, repo.lead


def read_takeover(queue):
    """Return after how many hours the repo puts an unanswered request on offer, or None."""
    repo, _ = _read_repo(queue, queue.default_branch())
    return repo.takeover_after


def read_take_over(env=None):
    """Whether the operator's own file lets their workers take a task over without being told."""
    path = operator_path(env)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    worker = _parse_file(text, str(path), operator=True).worker
    return worker is not None and worker.values["take_over"]


def lead_in(text):
    """Return the Lead that a repo's settings file holds, or None if it has no `[lead]` table."""
    return _parse_file(text, REPO_PATH, operator=False).lead


def _read_repo(queue, branch):
    """Return what the repo's settings file says, and whether there is one."""
    label = f"{REPO_PATH} on {branch}"
    try:
        commit = queue.fetch_branch(branch)
        text = queue.read_file(commit, REPO_PATH)
    except (UnicodeDecodeError, ValueError) as error:
        return _File.broken(f"{label}: not valid UTF-8: {error}"), True
    if text is None:
        return _File(), False
    return _parse_file(text, label, operator=False), True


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
    repo, repo_present = _read_repo(queue, branch)

    path = operator_path(env)
    op_label = str(path)
    operator, op_present = _File(), path.exists()
    if op_present:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            operator = _File.broken(f"{op_label}: cannot read: {error}")
        except UnicodeDecodeError as error:
            operator = _File.broken(f"{op_label}: not valid UTF-8: {error}")
        else:
            operator = _parse_file(text, op_label, operator=True)

    orphans = [name for name in operator.chats if name not in repo.chats]
    # If the repo's file cannot be read, nobody knows which names it has.
    unmatched = [] if repo.unreadable else [
        f"{op_label}: [chat.{name}] allows nothing, because {repo_label} has no [chat.{name}]"
        for name in orphans]
    if operator.unreadable:
        operator.worker = _worker(op_label, {}, operator.errors)
    chats = [_resolve(name, repo, operator, repo_label, op_label, env)
             for name in [*repo.chats, *orphans]]
    channel_errors = _name_channels(chats, queue)
    return Settings(
        default_branch=branch,
        repo_present=repo_present,
        lead=repo.lead,
        worker=operator.worker,
        takeover_after=repo.takeover_after,
        chat_secrets=operator.chat_secrets,
        operator_present=op_present,
        operator_path=op_label,
        chats=chats,
        warnings=repo.warnings + operator.warnings + unmatched + _unused(chats, repo, operator),
        errors=repo.errors + operator.errors + channel_errors,
    )


def _resolve(name, repo, operator, repo_label, op_label, env):
    repo_values = repo.chats.get(name, {})
    op_values = operator.chats.get(name, {})
    values, sources = {}, {}
    discord = repo_values.get("protocol", "").casefold() == "discord"
    if discord:
        defaults = _DISCORD_DEFAULTS
    else:
        defaults = {**DEFAULTS, **_PASSWORD_DEFAULTS} if "password_env" in op_values else DEFAULTS
    for key, default in defaults.items():
        if key in repo_values:
            values[key], sources[key] = repo_values[key], "repo"
        elif key in op_values and key != "enabled":
            values[key], sources[key] = op_values[key], "operator"
        else:
            values[key], sources[key] = default, "default"
    if not discord and sources["port"] == "default" and values["tls"]:
        values["port"] = TLS_PORT
    variable = values.get("webhook_env")
    return Entry(
        name=name,
        values=values,
        sources=sources,
        repo_yes=repo_values.get("enabled", False),
        operator_yes=op_values.get("enabled", False),
        wrong=[side for side, file in (("repo", repo), ("operator", operator))
               if file.is_wrong(name)],
        repo_file=repo_label,
        operator_file=op_label,
        operator_values=op_values,
        webhook_set=bool((os.environ if env is None else env).get(variable)) if variable else None,
    )


def _unused(chats, repo, operator):
    """Return a warning for each setting that means nothing with the protocol of its chat."""
    return [f"{label}: chat.{chat.name}.{key} is not used, because the protocol in "
            f"{chat.repo_file} is {json.dumps(chat.values['protocol'])}"
            for chat in chats if chat.name in repo.chats and not repo.is_wrong(chat.name)
            for file, label in ((repo, chat.repo_file), (operator, chat.operator_file))
            for key in file.chats.get(chat.name, {}) if key not in chat.values]


def _name_channels(chats, queue):
    """Give each IRC chat without a channel the one named after the GitHub repo, if there is one.

    Return the errors. A name that is too long is not cut, because two repos could then share one.
    """
    unnamed = [chat for chat in chats
               if chat.speaks_irc() and chat.sources["channel"] == "default"]
    channel = _repo_channel(queue) if unnamed else ""
    if len(channel) <= CHANNEL_LIMIT:
        for chat in unnamed:
            chat.values["channel"] = channel
        return []
    errors = []
    for chat in unnamed:
        # Without the project's yes the chat is off anyway. That is also how a table looks here
        # that has an error, and it may well set a channel.
        if chat.repo_yes:
            chat.wrong.append("repo")
            errors.append(f"{chat.repo_file}: chat.{chat.name}.channel is not set, and the name "
                          f"made from the GitHub repo, {channel}, has {len(channel)} characters. "
                          f"The most is {CHANNEL_LIMIT}, so set `channel` there")
    return errors


def _repo_channel(queue):
    """Return `#OWNER_REPO` in lower case, or "" if the clone does not push to a GitHub repo."""
    names = pushed_repo(queue.repo, queue.remote)
    return f"#{'_'.join(names)}".lower() if names else ""


def _parse_file(text, display, *, operator):
    lines = [text.count("\n", 0, match.start()) + 1 for match in _WEBHOOK.finditer(text)]
    result = _parse_text(_WEBHOOK.sub(_HIDDEN, text), display, operator=operator)
    if lines:
        # Also in a comment: whoever reads the file could post with it.
        result.errors.append(
            f"{display}: there is a webhook URL on line {', '.join(map(str, lines))}. It is a "
            "secret, because whoever has it can post, so it belongs only in an environment "
            "variable, which webhook_env in the operator's own file names. If others could read "
            "it here, delete that webhook in Discord and make a new one")
    return result


def _parse_text(text, display, *, operator):
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        return _File.broken(f"{display}: invalid TOML: {error}")
    result = _File()
    if operator:
        # Also from a table that is wrong in some way: the variable may be set all the same.
        result.chat_secrets = tuple(sorted(set(_named_variables(data.get("chat")))))
    for key, value in data.items():
        if key == "chat":
            continue
        if key == "lead" and not operator:
            _parse_lead(result, value, display)
            continue
        if key == "takeover" and not operator:
            _parse_takeover(result, value, display)
            continue
        if key == "worker":
            if operator:
                _parse_worker(result, value, display)
            else:
                result.errors += [
                    f"{display}: [worker] belongs only in the operator's own file, "
                    "~/.config/workq/settings.toml, because whoever runs an agent decides which "
                    "one and how much it may do. Nothing in it is used",
                    *_secret_errors({key: value}, "", display)]
            continue
        result.errors += _secret_errors({key: value}, "", display)
        if _looks_secret(key):
            continue
        kind = f"section [{key}]" if isinstance(value, dict) else f"key {key}"
        result.warnings.append(f"{display}: unknown {kind} ignored")
    chat = data.get("chat", {})
    if not isinstance(chat, dict):
        result.errors.append(f"{display}: chat must hold one table for each chat, such as "
                             "[chat.main]")
        return result
    plain = []
    for name, table in chat.items():
        if isinstance(table, dict):
            _parse_chat(result, name, table, display, operator)
        elif (name in DEFAULTS or name == "webhook_env") and (
                operator or name not in ("password_env", "webhook_env")):
            plain.append(name)
        elif _looks_secret(name):
            result.errors += _secret_errors({name: table}, "chat", display)
        elif isinstance(table, list) and any(isinstance(item, dict) for item in table):
            if not _NAME.fullmatch(name):
                result.errors.append(_name_error(name, display))
                continue
            result.errors += [f"{display}: chat.{name} must be a table, [chat.{name}], not a list",
                              *_secret_errors({name: table}, "chat", display)]
            result.chats[name] = {}
            result.wrong.add(name)
        else:
            result.warnings.append(f"{display}: unknown key chat.{name} ignored")
    if plain:
        result.errors.append(
            f"{display}: [chat] has settings directly in it ({', '.join(plain)}). Give the chat a "
            "name and put them in a table of its own, such as [chat.main]. The repo's and the "
            "operator's file must use the same name.")
    return result


def _named_variables(value):
    """Yield every name that a password_env or webhook_env holds, however deep in `value`."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ("password_env", "webhook_env") and isinstance(item, str):
                yield item
            else:
                yield from _named_variables(item)
    elif isinstance(value, list):
        for item in value:
            yield from _named_variables(item)


def _parse_lead(result, table, display):
    example = 'logins = ["name"]'
    errors = []
    logins = table.get("logins") if isinstance(table, dict) else None
    if not isinstance(table, dict):
        errors.append(f"{display}: lead must be a table, [lead], with {example}")
    else:
        for key, value in table.items():
            if key == "logins":
                continue
            errors += _secret_errors({key: value}, "lead", display)
            if not _looks_secret(key):
                result.warnings.append(f"{display}: unknown key lead.{key} ignored")
        if not isinstance(logins, list) or not logins:
            errors.append(f"{display}: lead.logins must be a list of GitHub logins that is not "
                          f"empty, such as {example}")
        elif not all(isinstance(name, str) and _LOGIN.fullmatch(name) for name in logins):
            errors.append(f"{display}: lead.logins must hold only GitHub logins, without @ or "
                          f"spaces, such as {example}")
    result.errors += errors
    result.lead = Lead(errors=tuple(errors)) if errors else Lead(logins=tuple(logins))


def _parse_takeover(result, table, display):
    example = "takeover_after = 24"
    if not isinstance(table, dict):
        result.errors.append(f"{display}: takeover must be a table, [takeover], with {example}")
        return
    for key, value in table.items():
        if key != "takeover_after":
            result.errors += _secret_errors({key: value}, "takeover", display)
            if not _looks_secret(key):
                result.warnings.append(f"{display}: unknown key takeover.{key} ignored")
    hours = table.get("takeover_after")
    if hours is None:
        return
    if type(hours) is not int or not 1 <= hours <= _MOST_HOURS:
        result.errors.append(f"{display}: takeover.takeover_after must be a number of hours from "
                             f"1 to {_MOST_HOURS}, such as {example}. Nothing is offered")
        return
    result.takeover_after = hours


def _worker(display, values, errors=()):
    return Worker(values={**WORKER_DEFAULTS, **values},
                  sources={key: "operator" if key in values else "default"
                           for key in WORKER_DEFAULTS},
                  operator_file=display, errors=tuple(errors))


def _parse_worker(result, table, display):
    values, errors = {}, []
    if not isinstance(table, dict):
        errors.append(f"{display}: worker must be a table, [worker], with {_COMMAND_EXAMPLE}")
        table = {}
    if _HIDDEN in str(table):
        errors.append(f"{display}: nothing in [worker] is used, because a webhook URL is in it")
        table = {}
    for key, value in table.items():
        secrets = _secret_errors({key: value}, "worker", display)
        errors += secrets
        if key not in WORKER_DEFAULTS:
            if not secrets:
                # A misspelled limit, or one that only a later workq knows, must not go unnoticed.
                errors.append(f"{display}: unknown key worker.{key}. The keys are "
                              f"{', '.join(WORKER_DEFAULTS)}")
        elif key == "commands":
            values[key] = _parse_commands(value, display, errors)
        elif problem := _validate_worker(key, value):
            errors.append(f"{display}: worker.{key} {problem}")
        else:
            values[key] = tuple(value) if key == "command" else value
    result.errors += errors
    result.worker = _worker(display, {} if errors else values, errors)


def _parse_commands(table, display, errors):
    """Return the commands of `[worker.commands]` by worker ID, adding what is wrong to `errors`."""
    if not isinstance(table, dict):
        errors.append(f"{display}: worker.commands must be a table, [worker.commands], with such a "
                      f"line for each worker ID as {_ID_EXAMPLE}")
        return {}
    commands = {}
    for name, command in table.items():
        field_name = f"worker.commands.{json.dumps(name, ensure_ascii=False)}"
        if not name.isprintable() or name != name.strip() or not name:
            errors.append(f"{display}: {field_name} is not a worker ID, which has no control "
                          "characters and no space at either end")
        elif problem := _validate_worker("command", command):
            errors.append(f"{display}: {field_name} {problem}")
        else:
            commands[name] = tuple(command)
    return commands


def _validate_worker(key, value):
    """Return what is wrong with the value, without repeating it, or None."""
    if key == "command":
        if not isinstance(value, list) or not all(isinstance(word, str) for word in value):
            return f"must be a list of strings, the program and its options, such as {_COMMAND_EXAMPLE}"
        if not value or not value[0].strip():
            return f"must start with the name of a program, such as {_COMMAND_EXAMPLE}"
        if any("\0" in word for word in value):
            return "must not hold a null character"
    elif key == "hours":
        if not isinstance(value, str) or parse_hours(value) is None:
            return ('must be a start and a different end in local time, such as "22:00-07:00", '
                    f'and "{WORKER_DEFAULTS["hours"]}" for the whole day')
    elif key in ("presence", "take_over"):
        if type(value) is not bool:
            return f"must be a boolean, not {type(value).__name__}"
    elif type(value) is not int:
        return f"must be an integer, not {type(value).__name__}"
    elif value < 1:
        return "must be at least 1"
    return None


def _name_error(name, display):
    return (f"{display}: chat name {json.dumps(name)} must be made of the letters a to z, "
            "digits, - and _, such as [chat.main] or [chat.2]")


def _parse_chat(result, name, table, display, operator):
    if not _NAME.fullmatch(name):
        result.errors.append(_name_error(name, display))
        return
    if _HIDDEN in str(table):  # _parse_file says so
        result.wrong.add(name)
        result.chats[name] = {}
        return
    allowed = _OPERATOR_KEYS if operator else _REPO_KEYS
    values, errors = {}, []
    for key, value in table.items():
        field_name = f"chat.{name}.{key}"
        if key == "password_env" and not operator:
            errors.append(f"{display}: {field_name} belongs only in the operator's own file, "
                          "because each operator has their own password")
        elif key == "webhook_env" and not operator:
            errors.append(f"{display}: {field_name} belongs only in the operator's own file, "
                          "~/.config/workq/settings.toml, because only whoever announces has the "
                          "webhook's URL")
        elif key in allowed:
            problem = _validate(key, value)
            if problem:
                errors.append(f"{display}: {field_name} {problem}")
            else:
                values[key] = value
        else:
            errors += _secret_errors({key: value}, f"chat.{name}", display)
            if not _looks_secret(key):
                result.warnings.append(f"{display}: unknown key {field_name} ignored")
    result.errors += errors
    if errors:
        result.wrong.add(name)
    result.chats[name] = {} if errors else values


def _secret_errors(table, prefix, display):
    return [f"{display}: {path} looks like a secret; settings files must not hold "
            "passwords, tokens or webhook URLs. Keep secrets in the environment or a keychain."
            for path in _secret_paths(table, prefix)]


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
    if key in ("enabled", "tls"):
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
    elif key in ("password_env", "webhook_env"):
        secret = "password" if key == "password_env" else "webhook's URL"
        # Somebody may have pasted the secret itself, so never repeat the value.
        if not isinstance(value, str) or not _VARIABLE.fullmatch(value):
            return ("must be the name of an environment variable, made of the letters a to z, "
                    f"digits and _, and not starting with a digit. Put the {secret} in that "
                    "variable, not in this file. The value is not shown here in case it is the "
                    f"{secret}")
    return None
