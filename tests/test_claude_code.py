"""`workq dashboard` with a stand-in for `claude`, which keeps what it was told in a file."""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from tests.repos import link_program
from workq import claude_code, cli, working

ROOT = Path(__file__).resolve().parent.parent

# It answers as Claude Code 2.1.358 does, and adds each command that changes something to "ran".
# "fails" is the start of a command that fails, and "ignores" of one that does nothing.
# With "copies" it keeps a copy of the files, and does not read them in place.
FAKE_CLAUDE = f"#!{sys.executable} -IS\n" + '''
import json, os, sys
path = os.environ["FAKE_CLAUDE_STATE"]
with open(path, encoding="utf-8") as file:
    state = json.load(file)
markets, plugins, options = state["markets"], state["plugins"], state["options"]
args = sys.argv[1:]
line = " ".join(args)

def version(folder):
    with open(os.path.join(folder, ".claude-plugin", "plugin.json"), encoding="utf-8") as file:
        return json.load(file)["version"]

if line == "plugin marketplace list --json":
    print(json.dumps([{"name": name, "source": "directory", "path": folder}
                      for name, folder in markets.items()]))
    sys.exit()
if line == "plugin list --json":
    found = [{"id": "other@builtin", "version": "unknown", "scope": "user", "enabled": True}]
    for name, plugin in plugins.items():
        entry = {"id": name, "scope": "user", "version": "0.0.1", "installPath": "nowhere", **plugin}
        folder = markets.get(name.split("@")[1])
        if state.get("copies"):
            pass
        elif folder and os.path.isdir(folder):
            entry["readFromFolder"] = folder
        else:
            entry["errors"] = ["Marketplace failed to load: cache-miss"]
        found.append(entry)
    print(json.dumps(found))
    sys.exit()
if args[1] == "configure" and args[3] == "--json":
    print(json.dumps({"inputs": options.get(args[2], {})}))
    sys.exit()

if state.get("fails") and line.startswith(state["fails"]):
    sys.exit("no luck today")
state["ran"].append(line)
if state.get("ignores") and line.startswith(state["ignores"]):
    pass
elif args[1:3] == ["marketplace", "add"]:
    with open(os.path.join(args[3], ".claude-plugin", "marketplace.json"), encoding="utf-8") as file:
        markets[json.load(file)["name"]] = args[3]
elif args[1:3] == ["marketplace", "remove"]:
    if args[3] not in markets:
        sys.exit("not found")
    del markets[args[3]]
    for name in [name for name in plugins if name.endswith("@" + args[3])]:
        del plugins[name]
        options.pop(name, None)
elif args[1] == "install":
    if args[2].split("@")[1] not in markets:
        sys.exit("not found")
    plugins.setdefault(args[2], {})["enabled"] = True
    plugins[args[2]].setdefault("installPath", markets[args[2].split("@")[1]])
elif args[1] == "update":
    plugins[args[2]]["installPath"] = markets[args[2].split("@")[1]]
elif args[1] == "uninstall":
    del plugins[args[2]]
elif args[1] == "configure":
    options.setdefault(args[2], {}).update(json.loads(sys.stdin.read()))
else:
    sys.exit("unexpected: " + line)
with open(path, "w", encoding="utf-8") as file:
    json.dump(state, file)
'''

NEW, OLD = "workq-pane@workq", "workq-pane@workq-contrib"
ADD = f"plugin marketplace add {claude_code.FOLDER}"
INSTALL = f"plugin install {NEW}"
CONFIGURE = f"plugin configure {NEW} --values-stdin"
REMOVE, REMOVE_OLD = "plugin marketplace remove workq", "plugin marketplace remove workq-contrib"


def split(command):
    """Split `command` into words as hooks/register.tsx does, which knows only double quotes."""
    return [word.replace('"', "") for word in re.findall(r'"[^"]+"|\S+', command)]


class DashboardCommandTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        link_program(self.bin / "claude", FAKE_CLAUDE)
        self.state = self.root / "state.json"
        self.set()
        patch = mock.patch.dict(os.environ, {"PATH": str(self.bin),
                                             "FAKE_CLAUDE_STATE": str(self.state)})
        patch.start()
        self.addCleanup(patch.stop)

    def set(self, **changes):
        state = {"markets": {}, "plugins": {}, "options": {}, "ran": []}
        if self.state.exists():
            state = self.read()
        self.state.write_text(json.dumps({**state, **changes}), encoding="utf-8")

    def read(self):
        return json.loads(self.state.read_text(encoding="utf-8"))

    def ran(self):
        """Return the commands that changed something since the last call."""
        ran = self.read()["ran"]
        self.set(ran=[])
        return ran

    def dashboard(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["dashboard", *args])
        return code, out.getvalue(), err.getvalue()

    def shown(self):
        code, out, err = self.dashboard()
        self.assertEqual((code, err, self.ran()), (0, "", []))
        return out

    def facts(self):
        return json.loads(self.dashboard("--json")[1])

    def other(self, *, edit=False):
        """Return the folder of a dashboard of another workq, which is the same unless edited."""
        folder = self.root / "other"
        for part in (".claude-plugin", "hooks", "types"):
            (folder / part).mkdir(parents=True)
            for path in (claude_code.FOLDER / part).iterdir():
                if path.is_file():
                    content = path.read_bytes().replace(b"\r\n", b"\n")
                    (folder / part / path.name).write_bytes(content.replace(b"\n", b"\r\n"))
        if edit:
            (folder / "hooks" / "views.tsx").write_text("// older\n", encoding="utf-8")
        return str(folder)

    def test_without_claude_code_it_says_so(self):
        (self.bin / "claude").with_suffix(".exe" if sys.platform == "win32" else "").unlink()
        self.assertIn("Claude Code is not installed here", self.shown())
        facts = self.facts()
        self.assertEqual((facts["claude"], facts["installed"], facts["up_to_date"]),
                         (None, None, False))
        for action in ("install", "remove"):
            code, out, err = self.dashboard(action)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("Claude Code is not installed here", err)

    def test_install_says_what_it_runs_and_remove_takes_it_out(self):
        self.assertIn("not installed in Claude Code", self.shown())
        code, out, err = self.dashboard("install")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.ran(), [ADD, INSTALL, CONFIGURE])
        self.assertLess(out.index("This runs:"), out.index("is installed"))
        for part in ("claude plugin marketplace add ", f"claude {INSTALL}", f"claude {CONFIGURE}",
                     json.dumps({"workq": working.own_command()})):
            self.assertIn(part, out)
        self.assertEqual(self.read()["options"], {NEW: {"workq": working.own_command()}})
        out = self.shown()
        self.assertIn("It is the version that came with this workq", out)
        self.assertIn("type /workq", out)
        self.assertTrue(self.facts()["up_to_date"])

        code, out, _ = self.dashboard("install")
        self.assertEqual((code, self.ran()), (0, []))
        self.assertIn("up to date", out)

        code, out, _ = self.dashboard("remove")
        self.assertEqual((code, self.ran()), (0, [REMOVE]))
        self.assertIn(f"claude {REMOVE}", out)
        self.assertEqual((self.read()["markets"], self.read()["plugins"]), ({}, {}))
        code, out, _ = self.dashboard("remove")
        self.assertEqual((code, self.ran()), (0, []))
        self.assertIn("not installed", out)

    def test_the_commands_are_shown_before_the_first_one_runs(self):
        def refuse(*_):
            raise claude_code.DashboardError("stop")
        with mock.patch.object(claude_code, "run", refuse):
            code, out, _ = self.dashboard("install")
        self.assertEqual(code, 1)
        self.assertIn(f"claude {CONFIGURE}", out)

    def test_install_goes_on_after_a_failure(self):
        self.set(markets={"workq-contrib": "gone"}, plugins={OLD: {"enabled": True}})
        done = [ADD, INSTALL, CONFIGURE, REMOVE_OLD]
        for number, fails in enumerate(done):
            self.set(fails=fails)
            code, _, err = self.dashboard("install")
            self.assertEqual(code, 1)
            self.assertIn("no luck today", err)
            self.assertEqual(self.ran(), done[max(number - 1, 0):number])
        self.set(fails=None)
        self.assertEqual(self.dashboard("install")[0], 0)
        self.assertEqual(self.ran(), [REMOVE_OLD])
        self.assertEqual(list(self.read()["plugins"]), [NEW])

    def test_the_earlier_one_is_replaced_even_if_its_folder_is_gone(self):
        self.set(markets={"workq-contrib": str(self.root / "gone")},
                 plugins={OLD: {"enabled": True}})
        self.assertIn(f"The earlier {OLD} is still there", self.shown())
        self.assertEqual(self.dashboard("install")[0], 0)
        self.assertEqual(self.ran(), [ADD, INSTALL, CONFIGURE, REMOVE_OLD])
        self.assertEqual(list(self.read()["plugins"]), [NEW])
        self.assertEqual(list(self.read()["markets"]), ["workq"])
        self.assertNotIn("earlier", self.shown())

    def test_remove_takes_out_the_earlier_one_too(self):
        self.set(markets={"workq-contrib": "gone"}, plugins={OLD: {"enabled": True}})
        self.assertEqual(self.dashboard("remove")[0], 0)
        self.assertEqual(self.read()["plugins"], {})

    def test_a_plugin_whose_marketplace_is_gone_is_uninstalled(self):
        self.set(plugins={OLD: {"enabled": True, "scope": "project"}})
        self.assertEqual(self.dashboard("remove")[0], 0)
        self.assertEqual(self.ran(), [f"plugin uninstall {OLD} --scope project"])

    def test_the_dashboard_of_another_workq(self):
        self.dashboard("install")
        folder = self.other(edit=True)
        self.set(markets={"workq": folder}, options={NEW: {"workq": "python3 -m workq"}}, ran=[])
        out = self.shown()
        self.assertIn("It is not the version that came with this workq", out)
        self.assertIn(folder, out)
        self.assertIn("It does not run this workq, but: python3 -m workq", out)
        self.assertEqual(self.dashboard("install")[0], 0)
        self.assertTrue(self.facts()["up_to_date"])
        self.assertIn(ADD, self.ran())

    def test_the_same_version_in_another_folder(self):
        self.dashboard("install")
        self.set(markets={"workq": self.other()}, ran=[])
        facts = self.facts()
        self.assertTrue(facts["installed"]["current"])  # although its lines end in another way
        self.assertFalse(facts["up_to_date"])
        self.dashboard("install")
        self.assertEqual(self.ran(), [ADD])

    def test_a_folder_that_is_gone(self):
        self.dashboard("install")
        self.set(markets={"workq": str(self.root / "gone")}, ran=[])
        self.assertIn("a folder that cannot be read", self.shown())
        self.assertEqual(self.dashboard("install")[0], 0)
        self.assertTrue(self.facts()["up_to_date"])

    def test_one_that_is_turned_off_is_turned_on(self):
        self.dashboard("install")
        self.set(plugins={NEW: {"enabled": False}}, ran=[])
        out = self.shown()
        self.assertIn("but turned off", out)
        self.assertIn("To turn it on", out)
        self.dashboard("install")
        self.assertEqual(self.ran(), [INSTALL])

    def test_a_claude_code_that_keeps_a_copy_is_told_to_update_it(self):
        self.dashboard("install")
        self.set(copies=True, plugins={NEW: {"enabled": True, "installPath": self.other(edit=True)}},
                 ran=[])
        self.assertIn("It is not the version", self.shown())
        self.assertEqual(self.dashboard("install")[0], 0)
        self.assertEqual(self.ran(), [f"plugin update {NEW} --scope user"])

    def test_one_for_another_project_does_not_count(self):
        self.set(markets={"workq": str(claude_code.FOLDER)},
                 plugins={NEW: {"enabled": False, "scope": "project"}})
        self.assertIn("not installed", self.shown())

    def test_a_step_without_effect_is_not_called_a_success(self):
        self.set(ignores=INSTALL)
        code, out, err = self.dashboard("install")
        self.assertEqual(code, 1)
        self.assertNotIn("The dashboard is installed", out)
        self.assertIn(f"still to do: claude {INSTALL}", err)

    def test_an_answer_that_workq_does_not_understand(self):
        for answer, said in (("not json", "update Claude Code"), ('[{"odd": 1}]', "update both"),
                             ("[3]", "update both")):
            with self.subTest(answer), mock.patch.object(claude_code, "_run", return_value=answer):
                code, _, err = self.dashboard()
                self.assertEqual(code, 1)
                self.assertIn(said, err)


class PackageTest(unittest.TestCase):
    def test_everything_that_claude_code_runs_is_installed_with_workq(self):
        settings = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        package = ROOT / "workq"
        installed = {path for pattern in settings["tool"]["setuptools"]["package-data"]["workq"]
                     for path in package.glob(pattern)}
        needed = {claude_code.FOLDER / name for name in claude_code._files(claude_code.FOLDER)}
        self.assertEqual(needed - installed, set())
        names = {path.relative_to(claude_code.FOLDER).as_posix() for path in needed}
        self.assertLessEqual({".claude-plugin/plugin.json", ".claude-plugin/marketplace.json",
                              "hooks/hooks.json", "hooks/register.tsx", "hooks/views.tsx",
                              "hooks/looks.ts", "hooks/describe.ts",
                              "types/index.d.ts"}, names)

    def test_the_names_in_the_files_are_those_that_workq_uses(self):
        folder = claude_code.FOLDER / ".claude-plugin"
        market = json.loads((folder / "marketplace.json").read_text(encoding="utf-8"))
        plugin = json.loads((folder / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(f"{plugin['name']}@{market['name']}", claude_code.PLUGIN)
        self.assertEqual([one["name"] for one in market["plugins"]], [plugin["name"]])
        self.assertIn(claude_code.OPTION, plugin["userConfig"])
        self.assertNotIn("contrib", claude_code.PLUGIN)

    def test_the_dashboard_can_run_the_command_that_install_gives_it(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            result = subprocess.run([*split(working.own_command()), "commands", "--json"],
                                    cwd=elsewhere, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("dashboard", [one["name"] for one in json.loads(result.stdout)["commands"]])

    def test_the_command_survives_an_apostrophe_in_the_path(self):
        with mock.patch.object(working, "__file__", str(ROOT / "it's" / "workq" / "working.py")):
            words = split(working.own_command())
        self.assertEqual(len(words), 4)
        code = words[3].split("; from workq")[0] + "; print(ascii(sys.path[0]))"
        said = subprocess.run([sys.executable, "-I", "-c", code], check=True, capture_output=True,
                              encoding="utf-8").stdout
        self.assertIn("it's", said)


if __name__ == "__main__":
    unittest.main()
