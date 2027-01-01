"""Keep the dashboard of this workq in Claude Code, through the commands of `claude plugin`.

Claude Code reads the dashboard in place from `workq/dashboard/` of the workq that installed it. So
it stays with that workq when it is updated, and is lost if that workq is deleted or moves.
"""
import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from workq.claims import ClaimsError
from workq.working import own_command

FOLDER = Path(__file__).resolve().parent / "dashboard"
MARKETPLACE = "workq"
PLUGIN = f"workq-pane@{MARKETPLACE}"
OLD_MARKETPLACE = "workq-contrib"  # until 0.5.7
OLD_PLUGIN = f"workq-pane@{OLD_MARKETPLACE}"
# The option of the plugin that says how to run workq.
OPTION = "workq"
# What Claude Code runs. It writes other files beside them, and the tests are not installed.
_PARTS = (".claude-plugin/*.json", "hooks/*", "types/*")
_TIMEOUT = 120  # seconds


class DashboardError(ClaimsError):
    """Claude Code is missing, or did not do what was asked."""


@dataclass(frozen=True)
class Step:
    """A command of `claude` to run, and the values that it reads as JSON, if any."""

    args: tuple
    values: dict | None = None

    def line(self):
        words = " ".join(f'"{word}"' if " " in word else word for word in ("claude", *self.args))
        return words + (f"  (reads {json.dumps(self.values)})" if self.values else "")


@dataclass(frozen=True)
class Installed:
    """How the dashboard is installed in Claude Code."""

    scope: str
    enabled: bool
    folder: str | None  # where its files are read from, if Claude Code says so
    version: str | None
    current: bool  # its files are the same as those of this workq
    runs: str  # the command with which it runs workq


@dataclass(frozen=True)
class State:
    """What Claude Code says about the dashboard. Without Claude Code, `claude` is None."""

    claude: str | None
    installed: Installed | None = None
    marketplaces: dict = field(default_factory=dict)  # the folder of each by name, or None
    plugins: tuple = ()  # the (ID, scope) of each installed dashboard, old or new

    @property
    def has_old(self):
        return OLD_MARKETPLACE in self.marketplaces or any(
            plugin == OLD_PLUGIN for plugin, _ in self.plugins)

    def to_install(self):
        """Return the steps that are left until Claude Code has the dashboard of this workq."""
        steps = []
        now = self.installed
        if not _same_folder(self.marketplaces.get(MARKETPLACE), FOLDER):
            steps.append(Step(("plugin", "marketplace", "add", str(FOLDER))))
        if now is None or not now.enabled:
            steps.append(Step(("plugin", "install", PLUGIN)))
        if now is not None and not now.current:
            # A Claude Code that keeps a copy of the files makes a new one.
            steps.append(Step(("plugin", "update", PLUGIN, "--scope", now.scope)))
        if now is None or now.runs != own_command():
            steps.append(Step(("plugin", "configure", PLUGIN, "--values-stdin"),
                              {OPTION: own_command()}))
        # It goes last, so that a failure before it does not leave the person without a dashboard.
        return steps + self._to_remove(OLD_MARKETPLACE, OLD_PLUGIN)

    def to_remove(self):
        """Return the steps that are left until Claude Code has no dashboard of workq."""
        return (self._to_remove(MARKETPLACE, PLUGIN)
                + self._to_remove(OLD_MARKETPLACE, OLD_PLUGIN))

    def _to_remove(self, marketplace, plugin):
        if marketplace in self.marketplaces:
            # This uninstalls its plugins too, in every scope and even if its folder is gone.
            return [Step(("plugin", "marketplace", "remove", marketplace))]
        return [Step(("plugin", "uninstall", plugin, "--scope", scope))
                for found, scope in self.plugins if found == plugin]

    def to_data(self):
        now = self.installed
        return {
            "claude": self.claude,
            "installed": None if now is None else {
                "scope": now.scope, "enabled": now.enabled, "folder": now.folder,
                "version": now.version, "current": now.current, "runs": now.runs},
            "own": {"folder": str(FOLDER), "version": version(FOLDER), "runs": own_command()},
            "has_old": self.has_old,
            "up_to_date": self.claude is not None and not self.to_install(),
        }


def version(folder):
    """Return the version of the dashboard in `folder`, or None if there is none to read."""
    try:
        manifest = json.loads((Path(folder) / ".claude-plugin" / "plugin.json").read_bytes())
        return str(manifest["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def find():
    """Ask Claude Code about the dashboard. This changes nothing."""
    claude = shutil.which("claude")
    if claude is None:
        return State(None)
    claude = os.path.abspath(claude)
    try:
        marketplaces = {
            one["name"]: one.get("path")
            for one in _ask(claude, "plugin", "marketplace", "list", "--json")}
        entries = [one for one in _ask(claude, "plugin", "list", "--json")
                   if one["id"] in (PLUGIN, OLD_PLUGIN)]
        plugins = tuple((one["id"], one["scope"]) for one in entries)
        # One that is installed only for another project is listed too, and is not enabled here.
        here = [one for one in entries if one["id"] == PLUGIN
                and (one["scope"] == "user" or one["enabled"])]
        installed = None
        if here:
            entry = next((one for one in here if one["scope"] == "user"), here[0])
            installed = _installed(claude, entry)
    except (KeyError, TypeError, AttributeError) as error:
        raise DashboardError("Claude Code describes its plugins in a way that this workq does not "
                             "know; update both") from error
    return State(claude, installed, marketplaces, plugins)


def run(claude, step):
    """Run one step, or raise DashboardError with what Claude Code said."""
    _run(claude, step.args, None if step.values is None else json.dumps(step.values))


def _installed(claude, entry):
    folder = entry.get("readFromFolder")
    broken = bool(entry.get("errors"))  # such as a folder that is gone
    runs = "workq"  # the default in plugin.json
    if not broken:
        options = _ask(claude, "plugin", "configure", entry["id"], "--json")
        runs = options["inputs"].get(OPTION) or runs
    used = folder or (None if broken else entry.get("installPath"))
    return Installed(entry["scope"], entry["enabled"], used,
                     version(used) if used else entry.get("version"),
                     used is not None and _files(used) == _files(FOLDER), runs)


def _files(folder):
    """Return the contents of the files that Claude Code runs, with the same line ends anywhere."""
    folder = Path(folder)
    try:
        return {path.relative_to(folder).as_posix(): path.read_bytes().replace(b"\r\n", b"\n")
                for part in _PARTS for path in folder.glob(part) if path.is_file()}
    except OSError:
        return {}


def _same_folder(one, other):
    return one is not None and os.path.normcase(os.path.realpath(one)) == os.path.normcase(
        os.path.realpath(other))


def _ask(claude, *args):
    try:
        return json.loads(_run(claude, args))
    except ValueError as error:
        raise DashboardError(f"`claude {' '.join(args)}` did not answer with JSON; "
                             "update Claude Code") from error


def _run(claude, args, text=None):
    line = f"`claude {' '.join(args)}`"
    try:
        # Without `input` it gets an empty one, so that it never waits for an answer.
        result = subprocess.run([claude, *args], input=text or "", capture_output=True,
                                encoding="utf-8", errors="replace", timeout=_TIMEOUT)
    except subprocess.TimeoutExpired as error:
        raise DashboardError(f"{line} did not end within {_TIMEOUT} seconds") from error
    except OSError as error:
        raise DashboardError(f"{line} cannot be run: {error}") from error
    if result.returncode:
        said = (result.stderr.strip() or result.stdout.strip()
                or f"exit status {result.returncode}")
        raise DashboardError(f"{line} failed: {said}")
    return result.stdout
