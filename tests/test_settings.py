"""`workq settings`, against a local bare repo and temporary operator config."""
import json
import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from tests import test_choosing
from tests.repos import git

DEFAULTS = {"enabled": False, "use": "announce", "protocol": "irc", "server": "",
            "port": 6667, "channel": ""}


class SettingsTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        self.xdg = self.root / "xdg"
        self.xdg.mkdir()
        patch = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.xdg)})
        patch.start()
        self.addCleanup(patch.stop)
        self.tasks("- [ ] One.")

    def repo_settings(self, text, branch="trunk"):
        self.push(branch, ".workq/settings.toml", text)

    def operator_settings(self, text, *, base=None):
        root = base or self.xdg
        path = root / "workq" / "settings.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def settings(self, *args):
        code, out, err = self.workq("settings", *args)
        return code, out, err

    def data(self, *args):
        code, out, err = self.settings("--json", *args)
        return code, json.loads(out), err

    def test_without_files_every_setting_has_its_default(self):
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(data["repo"], {"branch": "trunk", "path": ".workq/settings.toml",
                                        "present": False})
        self.assertFalse(data["operator"]["present"])
        self.assertEqual(data["settings"]["chat"], DEFAULTS)
        self.assertEqual(data["sources"], {f"chat.{key}": "default" for key in DEFAULTS})
        self.assertEqual(data["chat"], {"allowed": False, "repo_yes": False,
                                        "operator_yes": False,
                                        "missing_yes": ["repo", "operator"]})
        self.assertEqual((data["warnings"], data["errors"]), ([], []))

        code, out, err = self.settings()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("agents started here may use chat: no", out)
        self.assertIn("repo yes", out)
        self.assertIn("operator yes", out)
        self.assertIn("chat.server = \"\"", out)
        self.assertIn("from default", out)

    def test_reads_the_default_branch_remote_not_worktree_or_work_queue(self):
        self.repo_settings("""[chat]
enabled = true
use = "announce"
protocol = "ircs"
server = "repo.example.invalid"
port = 6697
channel = "#workq"
""")
        self.repo_settings('[chat]\nenabled = false\nserver = "wrong.example.invalid"\n',
                           branch="work-queue")
        self.repo_settings('[chat]\nenabled = false\nserver = "sprint.example.invalid"\n',
                           branch="sprint/first")
        (self.repo / ".workq").mkdir(exist_ok=True)
        (self.repo / ".workq" / "settings.toml").write_text(
            '[chat]\nenabled = false\nserver = "working.example.invalid"\n', encoding="utf-8")
        before = (git(self.remote, "for-each-ref"), git(self.repo, "status", "--porcelain"))
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(data["repo"]["present"])
        self.assertEqual(data["settings"]["chat"], {
            "enabled": True, "use": "announce", "protocol": "ircs",
            "server": "repo.example.invalid", "port": 6697, "channel": "#workq"})
        self.assertEqual(data["sources"], {f"chat.{key}": "repo" for key in DEFAULTS})
        self.assertEqual(data["chat"]["missing_yes"], ["operator"])
        self.assertEqual(before, (git(self.remote, "for-each-ref"),
                                  git(self.repo, "status", "--porcelain")))
        self.assertEqual(self.gh_calls(), [])

    def test_two_yeses_and_operator_supplies_server_and_port_only_when_repo_omits_them(self):
        self.repo_settings('[chat]\nenabled = true\nuse = "announce"\n')
        path = self.operator_settings("""[chat]
enabled = true
server = "operator.example.invalid"
port = 7001
""")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        chat = data["settings"]["chat"]
        self.assertEqual((chat["enabled"], chat["server"], chat["port"]),
                         (True, "operator.example.invalid", 7001))
        self.assertEqual(data["sources"]["chat.enabled"], "repo")
        self.assertEqual(data["sources"]["chat.server"], "operator")
        self.assertEqual(data["sources"]["chat.port"], "operator")
        self.assertEqual(data["sources"]["chat.use"], "repo")
        self.assertEqual(data["operator"]["path"], str(path))
        self.assertEqual(data["chat"], {"allowed": True, "repo_yes": True,
                                        "operator_yes": True, "missing_yes": []})
        code, out, err = self.settings()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("agents started here may use chat: yes", out)
        self.assertIn("operator.example.invalid", out)

        self.repo_settings('[chat]\nenabled = true\nserver = "repo.example.invalid"\nport = 7002\n')
        code, data, _ = self.data()
        self.assertEqual((code, data["settings"]["chat"]["server"],
                          data["settings"]["chat"]["port"]), (0, "repo.example.invalid", 7002))
        self.assertEqual((data["sources"]["chat.server"], data["sources"]["chat.port"]),
                         ("repo", "repo"))

    def test_either_missing_yes_keeps_chat_off_and_names_who_is_missing(self):
        self.repo_settings("[chat]\nenabled = true\n")
        code, data, _ = self.data()
        self.assertEqual((code, data["chat"]["allowed"], data["chat"]["missing_yes"]),
                         (0, False, ["operator"]))
        self.repo_settings("[chat]\nenabled = false\n")
        self.operator_settings("[chat]\nenabled = true\n")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual((data["chat"]["allowed"], data["chat"]["missing_yes"]),
                         (False, ["repo"]))
        code, out, err = self.settings()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("missing: repo yes", out)
        self.assertNotIn("operator yes", out)

    def test_operator_path_falls_back_to_home_config(self):
        home = self.root / "home"
        self.operator_settings("[chat]\nenabled = true\n", base=home / ".config")
        env = {"HOME": str(home), "USERPROFILE": str(home)}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("XDG_CONFIG_HOME", None)
            code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(data["operator"]["path"], str(home / ".config" / "workq" / "settings.toml"))
        self.assertTrue(data["operator"]["present"])
        self.assertTrue(data["chat"]["operator_yes"])

    def test_unknown_section_and_key_warn_and_still_work(self):
        self.repo_settings("""[chat]
enabled = true
future = "something"
[future]
thing = 1
""")
        self.operator_settings("[chat]\nenabled = true\n")
        code, data, err = self.data()
        self.assertEqual(code, 0)
        self.assertEqual(data["chat"]["allowed"], True)
        self.assertEqual(len(data["warnings"]), 2)
        warnings = "\n".join(data["warnings"])
        self.assertIn(".workq/settings.toml", warnings)
        self.assertIn("unknown section [future]", warnings)
        self.assertIn("unknown key chat.future", warnings)
        self.assertEqual(data["errors"], [])
        self.assertIn("warning:", err)

    def test_wrong_type_and_invalid_toml_are_errors_naming_file_and_chat_is_off(self):
        self.operator_settings("[chat]\nenabled = true\n")
        self.repo_settings('[chat]\nenabled = "yes"\n')
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertEqual(len(data["errors"]), 1)
        self.assertIn(".workq/settings.toml", data["errors"][0])
        self.assertIn("chat.enabled", data["errors"][0])
        self.assertIn("boolean", data["errors"][0])
        self.assertIn(".workq/settings.toml", err)
        self.assertIn("chat.enabled", err)
        self.assertFalse(data["chat"]["allowed"])
        self.assertFalse(data["settings"]["chat"]["enabled"])
        self.assertEqual(data["chat"]["missing_yes"], ["repo"])

        self.repo_settings('[chat\nenabled = true\n')
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertIn(".workq/settings.toml", data["errors"][0])
        self.assertIn("invalid TOML", data["errors"][0])
        self.assertFalse(data["chat"]["allowed"])

        self.repo_settings('[chat]\nenabled = true\nport = "6697"\n')
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertIn("chat.port", data["errors"][0])
        self.assertIn("integer", data["errors"][0])
        self.assertFalse(data["chat"]["allowed"])

    def test_use_only_allows_announce(self):
        self.repo_settings('[chat]\nenabled = true\nuse = "shout"\n')
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertIn(".workq/settings.toml", data["errors"][0])
        self.assertIn("chat.use", data["errors"][0])
        self.assertIn('"announce"', data["errors"][0])
        self.assertFalse(data["chat"]["allowed"])

    def test_secret_key_is_refused_without_printing_its_value(self):
        value = "do-not-print-this-secret-value-42"
        self.operator_settings("[chat]\nenabled = true\n")
        for text, key in (
            (f'[chat]\nenabled = true\ntoken = "{value}"\n', "chat.token"),
            (f'[future]\npassword = "{value}"\n', "future.password"),
            (f'[chat]\nenabled = true\napi_key = "{value}"\n', "chat.api_key"),
        ):
            with self.subTest(key):
                self.repo_settings(text)
                code, data, err = self.data()
                self.assertEqual(code, 1)
                joined = json.dumps(data) + err + self.settings()[1]
                self.assertNotIn(value, joined)
                self.assertIn(".workq/settings.toml", err)
                self.assertIn(key, err)
                self.assertIn("secret", err.lower())
                self.assertFalse(data["chat"]["allowed"])
                self.assertEqual(data["errors"], [e for e in data["errors"]
                                                  if key in e and value not in e])

    def test_operator_errors_also_turn_chat_off(self):
        self.repo_settings("[chat]\nenabled = true\n")
        self.operator_settings('[chat]\nenabled = "yes"\n')
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertIn("workq/settings.toml", data["errors"][0])
        self.assertIn("chat.enabled", data["errors"][0])
        self.assertFalse(data["chat"]["allowed"])
        self.assertEqual(data["chat"]["missing_yes"], ["operator"])
        self.assertEqual(data["sources"]["chat.enabled"], "repo")

    def test_this_repo_allows_announcements_and_leaves_out_the_server(self):
        path = Path(__file__).resolve().parent.parent / ".workq" / "settings.toml"
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        self.assertIs(data["chat"]["enabled"], True)
        self.assertEqual(data["chat"]["use"], "announce")
        self.assertNotIn("server", data["chat"])


if __name__ == "__main__":
    unittest.main()
