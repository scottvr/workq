"""`workq settings`, against a local bare repo and temporary operator config."""
import json
import os
import shlex
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from tests import test_choosing
from tests.repos import git
from workq.github import _owner_and_name

DEFAULTS = {"enabled": False, "use": "announce", "protocol": "irc", "server": "",
            "port": 6667, "tls": False, "channel": "", "password_env": ""}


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

    def assert_missing_yes(self, out, *missing):
        """Check that `out` says chat.main lacks exactly these yeses, and where each one goes."""
        self.assertIn("may use chat.main: no\n", out)
        files = {"project's": ".workq/settings.toml on trunk",
                 "operator's": str(self.xdg / "workq" / "settings.toml")}
        for whose, file in files.items():
            line = next((line for line in out.splitlines()
                         if line.startswith(f"  the {whose} yes is missing:")), None)
            if whose in missing:
                self.assertIsNotNone(line, out)
                self.assertTrue(line.endswith(f"`enabled = true` under [chat.main] in {file}"), line)
            else:
                self.assertIsNone(line, out)

    def test_without_files_there_is_no_chat(self):
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(data["repo"], {"branch": "trunk", "path": ".workq/settings.toml",
                                        "present": False})
        self.assertFalse(data["operator"]["present"])
        self.assertEqual((data["settings"], data["sources"], data["chat"]), ({"chat": {}}, {}, {}))
        self.assertEqual((data["warnings"], data["errors"]), ([], []))
        code, out, err = self.settings()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("agents started here may use chat: no (no chat is set up)", out)

    def test_an_empty_entry_has_every_default(self):
        self.repo_settings("[chat.main]\n")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(data["settings"]["chat"], {"main": DEFAULTS})
        self.assertEqual(data["sources"], {f"chat.main.{key}": "default" for key in DEFAULTS})
        self.assertEqual(data["chat"], {"main": {
            "allowed": False, "repo_yes": False, "operator_yes": False, "wrong": [],
            "missing_yes": ["repo", "operator"], "missing_settings": [],
            "differing_settings": [],
            "command": None}})
        code, out, err = self.settings()
        self.assertEqual((code, err), (0, ""))
        self.assert_missing_yes(out, "project's", "operator's")
        self.assertIn('chat.main.server = ""  (from default)', out)

    def test_reads_the_default_branch_remote_not_worktree_or_work_queue(self):
        self.repo_settings("""[chat.main]
enabled = true
use = "announce"
protocol = "ircs"
server = "repo.example.invalid"
port = 6697
tls = true
channel = "#workq"
""")
        self.repo_settings('[chat.main]\nenabled = false\nserver = "wrong.example.invalid"\n',
                           branch="work-queue")
        self.repo_settings('[chat.main]\nenabled = false\nserver = "sprint.example.invalid"\n',
                           branch="sprint/first")
        (self.repo / ".workq").mkdir(exist_ok=True)
        (self.repo / ".workq" / "settings.toml").write_text(
            '[chat.main]\nenabled = false\nserver = "working.example.invalid"\n', encoding="utf-8")
        before = (git(self.remote, "for-each-ref"), git(self.repo, "status", "--porcelain"))
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(data["repo"]["present"])
        self.assertEqual(data["settings"]["chat"]["main"], {
            "enabled": True, "use": "announce", "protocol": "ircs",
            "server": "repo.example.invalid", "port": 6697, "tls": True,
            "channel": "#workq", "password_env": ""})
        self.assertEqual(data["sources"], {
            f"chat.main.{key}": "default" if key == "password_env" else "repo"
            for key in DEFAULTS})
        self.assertEqual(data["chat"]["main"]["missing_yes"], ["operator"])
        self.assertEqual(before, (git(self.remote, "for-each-ref"),
                                  git(self.repo, "status", "--porcelain")))
        self.assertEqual(self.gh_calls(), [])

    def test_two_yeses_and_operator_supplies_server_and_port_only_when_repo_omits_them(self):
        self.repo_settings('[chat.main]\nenabled = true\nuse = "announce"\nchannel = "#workq"\n')
        path = self.operator_settings("""[chat.main]
enabled = true
server = "operator.example.invalid"
port = 7001
""")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        chat = data["settings"]["chat"]["main"]
        self.assertEqual((chat["enabled"], chat["server"], chat["port"]),
                         (True, "operator.example.invalid", 7001))
        self.assertEqual(data["sources"]["chat.main.enabled"], "repo")
        self.assertEqual(data["sources"]["chat.main.server"], "operator")
        self.assertEqual(data["sources"]["chat.main.port"], "operator")
        self.assertEqual(data["sources"]["chat.main.use"], "repo")
        self.assertEqual(data["operator"]["path"], str(path))
        self.assertEqual(data["chat"]["main"], {
            "allowed": True, "repo_yes": True, "operator_yes": True, "wrong": [],
            "missing_yes": [], "missing_settings": [], "differing_settings": [],
            "command": "irc-stdio --host=operator.example.invalid --port=7001 '--channel=#workq'"})
        code, out, err = self.settings()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("agents started here may use chat.main: yes", out)
        self.assertIn("operator.example.invalid", out)

        self.repo_settings('[chat.main]\nenabled = true\nserver = "repo.example.invalid"\n'
                           'port = 7002\nchannel = "#workq"\n')
        code, data, _ = self.data()
        chat = data["settings"]["chat"]["main"]
        self.assertEqual((code, chat["server"], chat["port"]), (0, "repo.example.invalid", 7002))
        self.assertEqual((data["sources"]["chat.main.server"], data["sources"]["chat.main.port"]),
                         ("repo", "repo"))

    def test_either_missing_yes_keeps_chat_off_and_names_who_is_missing(self):
        self.repo_settings("[chat.main]\nenabled = true\n")
        code, data, _ = self.data()
        self.assertEqual((code, data["chat"]["main"]["allowed"],
                          data["chat"]["main"]["missing_yes"]), (0, False, ["operator"]))
        self.repo_settings("[chat.main]\nenabled = false\n")
        self.operator_settings("[chat.main]\nenabled = true\n")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual((data["chat"]["main"]["allowed"], data["chat"]["main"]["missing_yes"]),
                         (False, ["repo"]))
        code, out, err = self.settings()
        self.assertEqual((code, err), (0, ""))
        self.assert_missing_yes(out, "project's")

    def test_operator_path_falls_back_to_home_config(self):
        self.repo_settings("[chat.main]\n")
        home = self.root / "home"
        self.operator_settings("[chat.main]\nenabled = true\n", base=home / ".config")
        env = {"HOME": str(home), "USERPROFILE": str(home)}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("XDG_CONFIG_HOME", None)
            code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(data["operator"]["path"], str(home / ".config" / "workq" / "settings.toml"))
        self.assertTrue(data["operator"]["present"])
        self.assertTrue(data["chat"]["main"]["operator_yes"])

    def test_unknown_section_and_key_warn_and_still_work(self):
        self.repo_settings("""[chat.main]
enabled = true
server = "irc.example.invalid"
channel = "#workq"
future = "something"
[future]
thing = 1
""")
        self.operator_settings("[chat.main]\nenabled = true\n")
        code, data, err = self.data()
        self.assertEqual(code, 0)
        self.assertEqual(data["chat"]["main"]["allowed"], True)
        self.assertEqual(len(data["warnings"]), 2)
        warnings = "\n".join(data["warnings"])
        self.assertIn(".workq/settings.toml", warnings)
        self.assertIn("unknown section [future]", warnings)
        self.assertIn("unknown key chat.main.future", warnings)
        self.assertEqual(data["errors"], [])
        self.assertIn("warning:", err)

    def test_wrong_type_and_invalid_toml_are_errors_naming_file_and_chat_is_off(self):
        self.operator_settings("[chat.main]\nenabled = true\n")
        self.repo_settings('[chat.main]\nenabled = "yes"\n')
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertEqual(len(data["errors"]), 1)
        self.assertIn(".workq/settings.toml", data["errors"][0])
        self.assertIn("chat.main.enabled", data["errors"][0])
        self.assertIn("boolean", data["errors"][0])
        self.assertIn(".workq/settings.toml", err)
        self.assertIn("chat.main.enabled", err)
        self.assertFalse(data["chat"]["main"]["allowed"])
        self.assertFalse(data["settings"]["chat"]["main"]["enabled"])
        self.assertEqual(data["chat"]["main"]["missing_yes"], ["repo"])

        self.repo_settings('[chat.main\nenabled = true\n')
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertIn(".workq/settings.toml", data["errors"][0])
        self.assertIn("invalid TOML", data["errors"][0])
        self.assertEqual(data["chat"]["main"]["wrong"], ["repo"])
        self.assertFalse(data["chat"]["main"]["allowed"])
        # The repo may well have this name, so nothing says that it does not.
        self.assertEqual(data["warnings"], [])

        self.repo_settings('[chat.main]\nenabled = true\nport = "6697"\n')
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertIn("chat.main.port", data["errors"][0])
        self.assertIn("integer", data["errors"][0])
        self.assertFalse(data["chat"]["main"]["allowed"])

    def test_use_only_allows_announce(self):
        self.repo_settings('[chat.main]\nenabled = true\nuse = "shout"\n')
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertIn(".workq/settings.toml", data["errors"][0])
        self.assertIn("chat.main.use", data["errors"][0])
        self.assertIn('"announce"', data["errors"][0])
        self.assertFalse(data["chat"]["main"]["allowed"])

    def test_secret_key_is_refused_without_printing_its_value(self):
        value = "do-not-print-this-secret-value-42"
        self.operator_settings("[chat.main]\nenabled = true\n")
        for text, key in (
            (f'[chat.main]\nenabled = true\ntoken = "{value}"\n', "chat.main.token"),
            (f'[chat.main]\nenabled = true\napi_key = "{value}"\n', "chat.main.api_key"),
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
                self.assertFalse(data["chat"]["main"]["allowed"])
                self.assertEqual(data["errors"], [e for e in data["errors"]
                                                  if key in e and value not in e])

    def test_operator_errors_also_turn_chat_off(self):
        self.repo_settings("[chat.main]\nenabled = true\n")
        path = self.operator_settings('[chat.main]\nenabled = "yes"\n')
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertIn(str(path), data["errors"][0])
        self.assertIn("chat.main.enabled", data["errors"][0])
        self.assertFalse(data["chat"]["main"]["allowed"])
        self.assertEqual(data["chat"]["main"]["missing_yes"], ["operator"])
        self.assertEqual(data["sources"]["chat.main.enabled"], "repo")

    def test_both_yeses_but_missing_server_or_channel_says_who_can_set_them(self):
        self.repo_settings("[chat.main]\nenabled = true\n")
        path = self.operator_settings("[chat.main]\nenabled = true\n")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(data["chat"]["main"]["allowed"])
        self.assertEqual(data["chat"]["main"]["missing_yes"], [])
        missing = {item["setting"]: item["files"]
                   for item in data["chat"]["main"]["missing_settings"]}
        self.assertEqual(set(missing), {"server", "channel"})
        repo_file = ".workq/settings.toml on trunk"
        self.assertEqual(missing["server"], [repo_file, str(path)])
        self.assertEqual(missing["channel"], [repo_file])
        code, out, err = self.settings()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("agents started here may use chat.main: no", out)
        self.assertIn("server", out)
        self.assertIn("channel", out)
        self.assertIn(repo_file, out)
        self.assertIn(str(path), out)

        self.operator_settings("[chat.main]\nenabled = true\nserver = \"irc.example.invalid\"\n")
        code, data, _ = self.data()
        self.assertFalse(data["chat"]["main"]["allowed"])
        self.assertEqual([item["setting"] for item in data["chat"]["main"]["missing_settings"]],
                         ["channel"])
        self.repo_settings('[chat.main]\nenabled = true\nchannel = "#workq"\n')
        code, data, _ = self.data()
        self.assertTrue(data["chat"]["main"]["allowed"])

    def push_to(self, url):
        """Make the clone push to `url`, which nothing here does. It still fetches locally."""
        git(self.repo, "remote", "set-url", "--push", "origin", url)

    def test_an_irc_chat_without_a_channel_is_named_after_the_repo_it_pushes_to(self):
        self.push_to("https://github.com/Some-Lead/My.Project.git")
        self.repo_settings('[chat.main]\nenabled = true\nserver = "i.invalid"\n')
        self.operator_settings("[chat.main]\nenabled = true\n")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(data["settings"]["chat"]["main"]["channel"], "#some-lead_my.project")
        self.assertEqual(data["sources"]["chat.main.channel"], "default")
        self.assertTrue(data["chat"]["main"]["allowed"])
        code, out, err = self.settings()
        self.assertEqual((code, err), (0, ""))
        self.assertIn('chat.main.channel = "#some-lead_my.project"  (from default)\n', out)
        self.assertEqual(self.commands(out), [["irc-stdio", "--host=i.invalid", "--port=6667",
                                               "--channel=#some-lead_my.project"]])
        self.assertEqual(self.gh_calls(), [])

    def test_a_channel_in_the_settings_overrides_the_name_of_the_repo(self):
        self.push_to("https://github.com/lead/project.git")
        self.repo_settings('[chat.main]\nchannel = "#Ours"\n[chat.other]\n'
                           '[chat.matrix]\nprotocol = "matrix"\n')
        data = self.data()[1]
        self.assertEqual({name: chat["channel"] for name, chat in data["settings"]["chat"].items()},
                         {"main": "#Ours", "other": "#lead_project", "matrix": ""})
        self.assertEqual(data["sources"]["chat.main.channel"], "repo")

    def test_the_name_of_the_repo_is_read_from_every_form_of_its_url(self):
        for url in ("https://github.com/Lead/a.b_c-d.git", "https://github.com/Lead/a.b_c-d",
                    "https://github.com/Lead/a.b_c-d/", "https://me:pw@github.com/Lead/a.b_c-d.git",
                    "ssh://git@github.com/Lead/a.b_c-d.git",
                    "ssh://git@ssh.github.com:443/Lead/a.b_c-d.git",
                    "git@github.com:Lead/a.b_c-d.git", "git@github.com:/Lead/a.b_c-d",
                    "work-github:Lead/a.b_c-d.git"):
            with self.subTest(url=url):
                self.assertEqual(_owner_and_name(url), ("Lead", "a.b_c-d"))
        for url in ("/srv/project.git", "/project.git", "../lead/project.git", "lead/project",
                    "file:///lead/project.git", "C:/lead/project.git", "C:\\lead\\project",
                    "https://github.com/project.git", "https://example.org/a/lead/project.git",
                    "https://github.com/lead/two words", ""):
            with self.subTest(url=url):
                self.assertIsNone(_owner_and_name(url))

    def test_a_name_of_more_than_64_characters_is_an_error_and_is_not_cut(self):
        table = '[chat.{0}]\nenabled = true\nserver = "i.invalid"\n'
        self.repo_settings(table.format("main") + table.format("named") + 'channel = "#ours"\n'
                           + "[chat.off]\n")
        self.operator_settings("[chat.main]\nenabled = true\n[chat.named]\nenabled = true\n")
        longest = f"#lead_{'p' * 58}"
        self.assertEqual(len(longest), 64)
        self.push_to(f"https://github.com/lead/{'p' * 58}.git")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(data["settings"]["chat"]["main"]["channel"], longest)
        self.assertEqual(self.allowed(data), {"main": True, "named": True, "off": False})

        self.push_to(f"https://github.com/lead/{'p' * 59}.git")
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertEqual(len(data["errors"]), 1, data["errors"])
        for part in (".workq/settings.toml on trunk", "chat.main.channel", f"{longest}p",
                     "65 characters", "set `channel`"):
            self.assertIn(part, data["errors"][0])
        self.assertIn(data["errors"][0], err)
        self.assertEqual({name: chat["channel"] for name, chat in data["settings"]["chat"].items()},
                         {"main": "", "named": "#ours", "off": ""})
        self.assertEqual(self.allowed(data), {"main": False, "named": True, "off": False})
        self.assertEqual(data["chat"]["main"]["wrong"], ["repo"])
        code, out, _ = self.settings()
        self.assertEqual(code, 1)
        self.assertIn("may use chat.main: no (error in .workq/settings.toml on trunk", out)
        self.assertEqual([command[-1] for command in self.commands(out)], ["--channel=#ours"])

    def test_a_table_with_another_error_is_not_also_asked_for_a_channel(self):
        self.push_to(f"https://github.com/lead/{'p' * 100}.git")
        self.repo_settings('[chat.main]\nenabled = true\nchannel = "#ours"\nport = 0\n')
        code, data, _ = self.data()
        self.assertEqual((code, len(data["errors"])), (1, 1))
        self.assertIn("chat.main.port", data["errors"][0])

    def test_relative_xdg_config_home_is_ignored(self):
        self.repo_settings("[chat.main]\nenabled = true\nserver = \"irc.example.invalid\"\n"
                           'channel = "#workq"\n')
        relative = Path("relative-xdg")
        inside = self.repo / relative / "workq" / "settings.toml"
        inside.parent.mkdir(parents=True)
        inside.write_text("[chat.main]\nenabled = true\n", encoding="utf-8")
        home = self.root / "home-relative"
        env = {"XDG_CONFIG_HOME": str(relative), "HOME": str(home),
               "USERPROFILE": str(home)}
        with mock.patch.dict(os.environ, env):
            code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(data["operator"]["path"],
                         str(home / ".config" / "workq" / "settings.toml"))
        self.assertFalse(data["operator"]["present"])
        self.assertFalse(data["chat"]["main"]["allowed"])
        self.assertEqual(data["chat"]["main"]["missing_yes"], ["operator"])

    def test_token_budget_names_are_not_secrets(self):
        self.repo_settings("""[chat.main]
enabled = true
server = "irc.example.invalid"
channel = "#workq"
[worker]
max_tokens = 5000
daily_token_limit = 9
token_limit = 10
""")
        self.operator_settings("[chat.main]\nenabled = true\n")
        code, data, err = self.data()
        self.assertEqual(code, 0)
        self.assertIn("unknown section [worker]", err)
        self.assertEqual(data["errors"], [])
        self.assertTrue(data["chat"]["main"]["allowed"])
        self.assertIn("unknown section [worker]", "\n".join(data["warnings"]))

    def test_secret_words_are_still_refused(self):
        self.operator_settings("[chat.main]\nenabled = true\n")
        for key in ("token", "api_token", "api_key", "access_key", "private_key",
                    "password", "client_secret"):
            with self.subTest(key):
                value = "hidden-secret-987"
                self.repo_settings(f'[chat.main]\nenabled = true\n{key} = "{value}"\n')
                code, data, err = self.data()
                self.assertEqual(code, 1)
                self.assertEqual(len(data["errors"]), 1)
                self.assertIn(key, data["errors"][0])
                self.assertNotIn(value, json.dumps(data) + err)

    def test_a_secret_outside_a_chat_is_refused_but_turns_off_no_chat(self):
        value = "hidden-table-secret-77"
        good = '[chat.main]\nenabled = true\nserver = "i.invalid"\nchannel = "#a"\n'
        self.operator_settings("[chat.main]\nenabled = true\n")
        for section, key in (("[[server]]", "server[0].password"),
                             ("[future]", "future.password")):
            with self.subTest(key):
                self.repo_settings(f'{good}{section}\npassword = "{value}"\n')
                code, data, err = self.data()
                self.assertEqual((code, len(data["errors"])), (1, 1))
                self.assertIn(".workq/settings.toml", err)
                self.assertIn(f"{key} looks like a secret", err)
                self.assertNotIn(value, json.dumps(data) + err + self.settings()[1])
                self.assertEqual(self.allowed(data), {"main": True})

    def allowed(self, data):
        return {name: chat["allowed"] for name, chat in data["chat"].items()}

    def test_only_one_of_two_chats_is_allowed_and_order_does_not_matter(self):
        self.repo_settings("""[chat.main]
enabled = true
server = "main.example.invalid"
channel = "#main"
[chat.2]
enabled = true
channel = "#second"
""")
        path = self.operator_settings("""[chat.2]
enabled = true
server = "second.example.invalid"
port = 7002
[chat.main]
enabled = false
server = "ignored.example.invalid"
""")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.allowed(data), {"main": False, "2": True})
        self.assertEqual(data["chat"]["main"]["missing_yes"], ["operator"])
        chats = data["settings"]["chat"]
        self.assertEqual([(chats[name]["server"], chats[name]["port"], chats[name]["channel"])
                          for name in ("main", "2")],
                         [("main.example.invalid", 6667, "#main"),
                          ("second.example.invalid", 7002, "#second")])
        self.assertEqual((data["sources"]["chat.main.server"], data["sources"]["chat.2.server"]),
                         ("repo", "operator"))
        code, out, err = self.settings()
        self.assertEqual((code, err), (0, ""))
        self.assert_missing_yes(out, "operator's")
        self.assertIn("may use chat.2: yes", out)
        self.assertIn(f'chat.2.server = "second.example.invalid"  (from {path})', out)

    def test_an_operator_entry_the_repo_does_not_have_warns_and_allows_nothing(self):
        self.repo_settings('[chat.main]\nenabled = true\nchannel = "#main"\n')
        path = self.operator_settings('[chat.Main]\nenabled = true\nserver = "irc.invalid"\n')
        code, data, err = self.data()
        self.assertEqual(code, 0)
        self.assertEqual(self.allowed(data), {"main": False, "Main": False})
        self.assertEqual(data["chat"]["main"]["missing_yes"], ["operator"])
        self.assertEqual(data["chat"]["Main"]["missing_yes"], ["repo"])
        self.assertEqual(len(data["warnings"]), 1)
        for part in (str(path), "[chat.Main]", ".workq/settings.toml on trunk"):
            self.assertIn(part, data["warnings"][0])
        self.assertIn("warning:", err)

    def test_a_wrong_entry_turns_off_only_itself_in_either_file(self):
        good = ('[chat.good]\nenabled = true\nserver = "irc.invalid"\nchannel = "#good"\n'
                '[chat.bad]\nenabled = true\nserver = "irc.invalid"\nchannel = "#bad"\n')
        yes = "[chat.good]\nenabled = true\n[chat.bad]\nenabled = true\n"
        for side, repo, operator in (("repo", good + "port = 0\n", yes),
                                     ("repo", good + 'tls = "yes"\n', yes),
                                     ("repo", good + 'token = "hidden-77"\n', yes),
                                     ("operator", good, yes + 'port = "6697"\n'),
                                     ("operator", good, yes + 'password = "hidden-77"\n')):
            with self.subTest(side=side, repo=repo, operator=operator):
                self.repo_settings(repo)
                path = self.operator_settings(operator)
                code, data, err = self.data()
                self.assertEqual(code, 1)
                self.assertEqual(self.allowed(data), {"good": True, "bad": False})
                self.assertEqual(data["chat"]["bad"]["wrong"], [side])
                self.assertEqual(data["chat"]["bad"]["missing_yes"], [side])
                self.assertEqual(len(data["errors"]), 1)
                self.assertIn("chat.bad.", data["errors"][0])
                self.assertEqual(data["warnings"], [])
                code, out, text_err = self.settings()
                self.assertEqual(code, 1)
                self.assertIn("may use chat.good: yes", out)
                where = ".workq/settings.toml on trunk" if side == "repo" else path
                self.assertIn(f"may use chat.bad: no (error in {where})", out)
                self.assertNotIn("hidden-77", json.dumps(data) + err + out + text_err)

    def test_invalid_toml_in_the_operators_file_turns_off_every_chat(self):
        self.repo_settings('[chat.a]\nenabled = true\nserver = "irc.invalid"\nchannel = "#a"\n'
                           '[chat.b]\nenabled = true\nserver = "irc.invalid"\nchannel = "#b"\n')
        self.operator_settings("[chat.a]\nenabled = true\n[chat.b]\nenabled = true\n")
        self.assertEqual(self.allowed(self.data()[1]), {"a": True, "b": True})
        path = self.operator_settings("[chat.a]\nenabled = true\n[chat.b\nenabled = true\n")
        code, data, err = self.data()
        self.assertEqual(code, 1)
        self.assertEqual(self.allowed(data), {"a": False, "b": False})
        self.assertEqual([chat["wrong"] for chat in data["chat"].values()], [["operator"]] * 2)
        self.assertIn(f"{path}: invalid TOML", err)

    def test_settings_directly_in_chat_are_an_error_that_shows_the_new_form(self):
        self.repo_settings('[chat]\nenabled = true\nserver = "old.invalid"\n')
        code, data, err = self.data()
        self.assertEqual((code, data["chat"]), (1, {}))
        self.assertEqual(len(data["errors"]), 1)
        for part in (".workq/settings.toml on trunk", "(enabled, server)", "[chat.main]"):
            self.assertIn(part, err)
        self.assertIn("may use chat: no", self.settings()[1])

        # It does not turn off a chat that is written correctly.
        self.repo_settings('[chat.main]\nenabled = true\nserver = "i.invalid"\nchannel = "#a"\n')
        path = self.operator_settings("[chat]\nenabled = true\n[chat.main]\nenabled = true\n")
        code, data, err = self.data()
        self.assertEqual((code, self.allowed(data)), (1, {"main": True}))
        self.assertIn(f"{path}: [chat] has settings directly in it (enabled)", err)

        self.operator_settings("[chat.main]\nenabled = true\n")
        for text in ('chat = "main"\n', "[[chat.main]]\nenabled = true\n",
                     "[[chat]]\nenabled = true\n"):
            with self.subTest(text):
                self.repo_settings(text)
                code, data, err = self.data()
                self.assertEqual((code, len(data["errors"])), (1, 1))
                self.assertIn("[chat.main]", data["errors"][0])
                self.assertEqual(self.allowed(data), {"main": False})

    def test_a_chat_name_is_a_word_or_a_number(self):
        for name in ('""', '"two words"', '"a.b"', '"line\\nbreak"'):
            with self.subTest(name):
                self.repo_settings(f"[chat.{name}]\nenabled = true\n[chat.ok-1]\n")
                code, data, err = self.data()
                self.assertEqual((code, list(data["chat"])), (1, ["ok-1"]))
                self.assertIn(f"chat name {name} must be made of", err)
        self.repo_settings('[[chat."two words"]]\nenabled = true\n')
        code, data, err = self.data()
        self.assertEqual((code, data["chat"], len(data["errors"])), (1, {}, 1))
        self.assertIn('chat name "two words" must be made of', err)
        # A name is not a key, so one that sounds like a secret is fine.
        self.repo_settings("[chat.secret]\nenabled = true\n")
        code, data, err = self.data()
        self.assertEqual((code, err, list(data["chat"])), (0, "", ["secret"]))

    def test_tls_changes_only_the_default_port(self):
        cases = (("tls = true", "", 6697, "default", "repo"),
                 ("", "tls = true", 6697, "default", "operator"),
                 ("tls = false", "tls = true", 6667, "default", "repo"),
                 ("tls = true\nport = 7000", "", 7000, "repo", "repo"),
                 ("tls = true", "port = 7001", 7001, "operator", "repo"),
                 ("", "", 6667, "default", "default"))
        for repo, operator, port, port_from, tls_from in cases:
            with self.subTest(repo=repo, operator=operator):
                self.repo_settings(f"[chat.main]\n# {port}\n{repo}\n")
                self.operator_settings(f"[chat.main]\n{operator}\n")
                code, data, err = self.data()
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(data["settings"]["chat"]["main"]["port"], port)
                self.assertEqual((data["sources"]["chat.main.port"],
                                  data["sources"]["chat.main.tls"]), (port_from, tls_from))

    # What an operator writes for a chat with a password.
    PASSWORD = '[chat.main]\nenabled = true\nserver = "i.invalid"\npassword_env = "MY_CHAT_PW1"\n'

    def test_password_env_names_a_variable_that_workq_never_reads(self):
        self.repo_settings('[chat.main]\nenabled = true\nserver = "i.invalid"\nchannel = "#a"\n')
        self.operator_settings(self.PASSWORD)
        with mock.patch.dict(os.environ, {"MY_CHAT_PW1": "the-real-password"}):
            code, data, err = self.data()
            out = self.settings()[1]
        self.assertEqual((code, err, self.allowed(data)), (0, "", {"main": True}))
        self.assertEqual(data["settings"]["chat"]["main"]["password_env"], "MY_CHAT_PW1")
        self.assertEqual(data["sources"]["chat.main.password_env"], "operator")
        self.assertIn('chat.main.password_env = "MY_CHAT_PW1"', out)
        self.assertNotIn("the-real-password", json.dumps(data) + out)

    def test_password_env_that_cannot_be_a_variable_is_refused_without_printing_it(self):
        self.repo_settings('[chat.main]\nenabled = true\nserver = "i.invalid"\nchannel = "#a"\n')
        for value, shown in (('"hunter-2!"', "hunter"), ('"9876lives"', "9876"),
                             ('"PASTED\\n"', "PASTED"), ("987654321", "98765"),
                             ('["pasted_pw"]', "pasted_pw"), ('{ x = "pasted_pw" }', "pasted_pw"),
                             ('""', None)):
            with self.subTest(value):
                path = self.operator_settings(
                    f"[chat.main]\nenabled = true\npassword_env = {value}\n")
                code, data, err = self.data()
                self.assertEqual((code, self.allowed(data)), (1, {"main": False}))
                self.assertEqual(len(data["errors"]), 1)
                self.assertIn(f"{path}: chat.main.password_env must be the name of an environment "
                              "variable", err)
                if shown:
                    _, out, text_err = self.settings()
                    everything = json.dumps(data) + err + out + text_err
                    self.assertNotIn(shown, everything.replace(str(path), ""))

    def test_password_env_is_refused_everywhere_but_in_the_operators_entry(self):
        good = '[chat.main]\nenabled = true\nserver = "i.invalid"\nchannel = "#a"\n'
        yes = "[chat.main]\nenabled = true\n"
        line = 'password_env = "HIDDEN_NAME"\n'
        for repo, operator, key in (
            (good + line, yes, "chat.main.password_env belongs only in the operator's own file"),
            ("[chat]\n" + line + good, yes, "chat.password_env looks like a secret"),
            (good, "[chat]\n" + line + yes, "[chat] has settings directly in it (password_env)"),
            (good, line + yes, "password_env looks like a secret"),
            (good, yes + "[future]\n" + line, "future.password_env looks like a secret"),
            (good, yes + "[chat.main.sub]\n" + line,
             "chat.main.sub.password_env looks like a secret"),
        ):
            with self.subTest(key):
                self.repo_settings(repo)
                self.operator_settings(operator)
                code, data, err = self.data()
                self.assertEqual((code, len(data["errors"])), (1, 1))
                self.assertIn(key, data["errors"][0])
                self.assertNotIn("HIDDEN_NAME", json.dumps(data) + err + self.settings()[1])
                self.assertEqual(self.allowed(data), {"main": "chat.main." not in key})

    def test_a_chat_with_a_password_must_be_where_the_operators_file_says(self):
        """Each case: the repo's lines, the operator's lines, what is missing, what differs."""
        own = 'server = "i.invalid"\n'
        cases = (
            (own, "", ["server"], []),
            ("", "", ["server"], []),
            (own, 'server = " "', ["server"], []),
            (own + "tls = false", "", ["server"], ["tls"]),
            (own, own, [], []),
            ("", own, [], []),
            (own + "tls = true\nport = 6697", own, [], []),
            ('server = "evil.invalid"', own, [], ["server"]),
            ('server = ""', own, [], ["server"]),
            (own + "tls = false", own, [], ["tls"]),
            (own + "port = 6667", own, [], ["port"]),
            (own + "port = 7000", own + "port = 7000", [], []),
            (own, own + "port = 7000", [], []),
            (own + "port = 7001", own + "port = 7000", [], ["port"]),
            (own + "tls = true", own + "tls = false", [], ["tls"]),
            ('server = "evil.invalid"\nport = 1\ntls = false', own, [], ["server", "port", "tls"]),
        )
        for repo, operator, missing, differing in cases:
            with self.subTest(repo=repo, operator=operator):
                self.repo_settings(f'[chat.main]\n# {operator!r}\nenabled = true\n'
                                   f'channel = "#a"\n{repo}\n')
                path = self.operator_settings(
                    f'[chat.main]\nenabled = true\npassword_env = "PW"\n{operator}\n')
                code, data, err = self.data()
                self.assertEqual((code, err), (0, ""))
                chat = data["chat"]["main"]
                self.assertEqual(chat["missing_settings"],
                                 [{"setting": key, "files": [str(path)]} for key in missing])
                self.assertEqual([item["setting"] for item in chat["differing_settings"]],
                                 differing)
                self.assertEqual(chat["allowed"], not missing and not differing)
                self.assertEqual(chat["command"] is None, bool(missing or differing))

    def test_what_the_operator_leaves_out_counts_as_tls_on_its_port(self):
        self.repo_settings('[chat.main]\nenabled = true\nchannel = "#a"\n')
        self.operator_settings(self.PASSWORD)
        _, data, _ = self.data()
        values = data["settings"]["chat"]["main"]
        self.assertEqual((values["server"], values["port"], values["tls"]),
                         ("i.invalid", 6697, True))
        self.assertEqual(data["sources"]["chat.main.tls"], "default")

    def test_a_password_chat_that_is_off_names_each_setting_and_the_operators_file(self):
        self.repo_settings('[chat.main]\nenabled = true\nserver = "evil\\n  irc-stdio\u202e"\n'
                           'channel = "#a"\ntls = false\n')
        path = self.operator_settings(self.PASSWORD + "port = 7000\n")
        code, out, err = self.settings()
        repo = ".workq/settings.toml on trunk"
        self.assertEqual((code, err), (0, ""))
        # A server that only the repo's file can have put there must not forge a line.
        self.assertIn("may use chat.main: no (differs: "
                      f'server ("evil\\n  irc-stdio\\u202e" in {repo}, but "i.invalid" in {path}), '
                      f"tls (false in {repo}, but true if not set in {path}); "
                      "a password goes only to the server, port and tls in the operator's own file)",
                      out)
        self.assertEqual(self.commands(out), [])
        self.assertNotIn("--password", out)

        self.operator_settings('[chat.main]\nenabled = true\npassword_env = "PW"\n')
        self.repo_settings('[chat.main]\nenabled = true\nserver = "i.invalid"\nchannel = "#a"\n')
        out = self.settings()[1]
        self.assertIn(f"no (missing: server (set it in {path}); a password goes only to", out)
        self.assertEqual(self.commands(out), [])

    def commands(self, out):
        """Return each irc-stdio command in `out`, split as a shell would split it."""
        return [shlex.split(line) for line in out.splitlines() if line.startswith("  irc-stdio ")]

    def test_an_allowed_irc_chat_shows_its_command_quoted_for_a_shell(self):
        cases = (("i.invalid", "#a", "tls = true", ["--port=6697", "--tls"]),
                 ("i.invalid", "#a", "tls = false", ["--port=6667"]),
                 ("i.invalid", "#a", "tls = true\nport = 7000", ["--port=7000", "--tls"]),
                 ("two words", "#it's", "", ["--port=6667"]),
                 ('say "hi"', "#a; $(touch x) `y`", "", ["--port=6667"]),
                 ("-dash", "#a,#b", "", ["--port=6667"]))
        self.operator_settings("[chat.main]\nenabled = true\n")
        for server, channel, more, options in cases:
            with self.subTest(server=server, channel=channel, more=more):
                self.repo_settings(f"[chat.main]\nenabled = true\nserver = {json.dumps(server)}\n"
                                   f"channel = {json.dumps(channel)}\n{more}\n")
                expected = ["irc-stdio", f"--host={server}", *options, f"--channel={channel}"]
                code, out, err = self.settings()
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(self.commands(out), [expected])
                self.assertEqual(shlex.split(self.data()[1]["chat"]["main"]["command"]), expected)
                self.assertNotIn("password, which", out)

    def test_only_the_chats_that_are_allowed_show_a_command(self):
        table = '[chat.{0}]\nenabled = true\nserver = "{0}.invalid"\nchannel = "#{0}"\n'
        self.repo_settings("".join(table.format(name) for name in ("one", "two", "off", "wrong"))
                           + 'protocol = "irc"\n' + table.format("other")
                           + 'protocol = "matrix"\n'
                           + '[chat.bare]\nenabled = true\nserver = "bare.invalid"\n')
        self.operator_settings("".join(f"[chat.{name}]\nenabled = true\n"
                                       for name in ("one", "two", "other", "bare"))
                               + "[chat.wrong]\nenabled = true\nport = 0\n")
        _, data, _ = self.data()
        self.assertEqual(self.allowed(data), {"one": True, "two": True, "off": False,
                                              "wrong": False, "other": True, "bare": False})
        self.assertEqual([name for name, chat in data["chat"].items() if chat["command"]],
                         ["one", "two"])
        out = self.settings()[1]
        self.assertEqual(self.commands(out),
                         [["irc-stdio", f"--host={name}.invalid", "--port=6667",
                           f"--channel=#{name}"] for name in ("one", "two")])
        self.assertEqual(out.count("irc-stdio"), 4)  # a line of explanation above each command

    def test_the_command_names_the_password_variable_and_not_the_password(self):
        self.repo_settings('[chat.main]\nenabled = true\nserver = "i.invalid"\nchannel = "#a"\n')
        self.operator_settings(self.PASSWORD)
        with mock.patch.dict(os.environ, {"MY_CHAT_PW1": "the-real-password"}):
            out, data = self.settings()[1], self.data()[1]
        self.assertEqual(self.commands(out),
                         [["irc-stdio", "--host=i.invalid", "--port=6697", "--tls", "--channel=#a"]])
        self.assertIn('--password="$MY_CHAT_PW1"', out)
        self.assertNotIn("the-real-password", out + json.dumps(data))

    def test_a_value_that_could_forge_output_gives_no_command(self):
        self.operator_settings("[chat.main]\nenabled = true\n")
        for server, channel, named in (("i.invalid\n  irc-stdio --host=evil", "#a", "server"),
                                       ("i.invalid", "#a\x1b[2K", "channel")):
            with self.subTest(named):
                self.repo_settings(f"[chat.main]\nenabled = true\nserver = {json.dumps(server)}\n"
                                   f"channel = {json.dumps(channel)}\n")
                out = self.settings()[1]
                self.assertEqual(self.commands(out), [])
                self.assertIn(f"no command to show: {named} must not hold", out)
                self.assertIsNone(self.data()[1]["chat"]["main"]["command"])

    def test_this_repo_allows_announcements_and_leaves_out_the_server(self):
        path = Path(__file__).resolve().parent.parent / ".workq" / "settings.toml"
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(list(data["chat"]), ["main"])
        self.assertIs(data["chat"]["main"]["enabled"], True)
        self.assertEqual(data["chat"]["main"]["use"], "announce")
        self.assertEqual(data["chat"]["main"]["channel"], "#agents")
        self.assertNotIn("server", data["chat"]["main"])


if __name__ == "__main__":
    unittest.main()
