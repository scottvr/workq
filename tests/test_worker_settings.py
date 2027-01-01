"""`[worker]` in the operator's settings says how workq may run an agent for them."""
import contextlib
import io
import json
import os
import unittest
from datetime import time
from unittest import mock

from tests import test_choosing
from workq import cli, settings

FILE = "own.toml"
COMMAND = 'command = ["claude", "-p"]\n'
CHAT = '[chat.main]\nenabled = true\n'
REPO_CHAT = CHAT + 'server = "irc.example.invalid"\nchannel = "#workq"\n'
DEFAULTS = {"command": [], "tasks_per_day": 3, "minutes_per_task": 120, "hours": "00:00-24:00",
            "save_every": 15, "look_every": 5, "commands": {}, "presence": False,
            "take_over": False}
OWN = COMMAND + '[worker.commands]\nbig = ["claude", "--model", "opus"]\n'


def parse(text):
    return settings._parse_file(text, FILE, operator=True)


class ParsingTest(unittest.TestCase):
    def test_every_setting_is_read(self):
        result = parse('[worker]\n' + COMMAND + 'tasks_per_day = 1\nminutes_per_task = 45\n'
                       'hours = "22:00-07:00"\nsave_every = 5\nlook_every = 2\n')
        self.assertEqual((result.errors, result.warnings), ([], []))
        self.assertTrue(result.worker.allowed)
        self.assertEqual(result.worker.values, {
            "command": ("claude", "-p"), "tasks_per_day": 1, "minutes_per_task": 45,
            "hours": "22:00-07:00", "save_every": 5, "look_every": 2, "commands": {},
            "presence": False, "take_over": False})
        # There is no [worker.commands] here, and presence and take_over are left out.
        self.assertEqual(result.worker.sources.pop("commands"), "default")
        self.assertEqual(result.worker.sources.pop("presence"), "default")
        self.assertEqual(result.worker.sources.pop("take_over"), "default")
        self.assertEqual(set(result.worker.sources.values()), {"operator"})

    def test_a_wrong_value_is_an_error_and_leaves_no_command(self):
        wrong = [("command", value) for value in
                 ('"claude -p"', "[]", '[""]', '[" "]', '["claude", 1]', '["a\\u0000b"]', "true")]
        wrong += [(key, value) for key in ("tasks_per_day", "minutes_per_task", "save_every",
                                   "look_every")
                  for value in ("0", "-1", "1.5", "true", '"3"', "[3]")]
        wrong += [("presence", value) for value in ("1", '"true"', "[true]")]
        wrong += [("hours", value) for value in
                  ('""', '"22-7"', '"7:00-22:00"', '"24:00-07:00"', '"22:00-24:01"',
                   '"22:60-07:00"', '"22:00 - 07:00"', '"22:00-07:00\\n"', '"08:00-08:00"', "22",
                   '"٢2:00-07:00"')]
        for key, value in wrong:
            with self.subTest(key=key, value=value):
                text = f"[worker]\n{key} = {value}\n"
                result = parse(text if key == "command" else text + COMMAND)
                self.assertEqual(len(result.errors), 1, result.errors)
                self.assertTrue(result.errors[0].startswith(f"{FILE}: worker.{key} must "),
                                result.errors)
                self.assertFalse(result.worker.allowed)
                self.assertEqual(result.worker.values, settings.WORKER_DEFAULTS)

    def test_what_is_not_a_table_is_an_error(self):
        for text in ("worker = 3\n", "[[worker]]\n" + COMMAND):
            with self.subTest(text):
                result = parse(text)
                self.assertIn("must be a table, [worker]", result.errors[0])
                self.assertFalse(result.worker.allowed)

    def test_an_unknown_key_turns_the_worker_off(self):
        """It may be a misspelled limit, or one that only a later version knows."""
        result = parse("[worker]\n" + COMMAND + "task_per_day = 1\n")
        self.assertEqual(result.errors, [
            f"{FILE}: unknown key worker.task_per_day. The keys are command, tasks_per_day, "
            "minutes_per_task, hours, save_every, look_every, commands, presence, "
            "take_over"])
        self.assertEqual(result.warnings, [])
        self.assertFalse(result.worker.allowed)

    def test_a_worker_id_may_have_a_command_of_its_own(self):
        result = parse("[worker]\n" + OWN)
        self.assertEqual((result.errors, result.warnings), ([], []))
        self.assertEqual(result.worker.command_for("big"), ("claude", "--model", "opus"))
        self.assertEqual(result.worker.command_for("small"), ("claude", "-p"))

    def test_commands_for_worker_ids_alone_allow_only_those(self):
        result = parse('[worker.commands]\nbig = ["claude"]\n')
        self.assertTrue(result.worker.allowed)
        self.assertEqual(result.worker.command_for("small"), ())

    def test_a_mistake_in_an_entry_turns_the_worker_off(self):
        for entry in ('big = "claude"', "big = []", 'big = [""]', 'big = ["claude", 1]',
                      '" big" = ["claude"]', '"" = ["claude"]', '"a\\nb" = ["claude"]',
                      'a.b = ["claude"]', 'big = {command = ["claude"]}'):
            with self.subTest(entry):
                result = parse("[worker]\n" + COMMAND + "[worker.commands]\n" + entry + "\n")
                self.assertEqual(len(result.errors), 1, result.errors)
                self.assertIn("worker.commands.", result.errors[0])
                self.assertFalse(result.worker.allowed)
                self.assertEqual(result.worker.values, settings.WORKER_DEFAULTS)
        result = parse("[worker]\n" + COMMAND + "commands = 3\n")
        self.assertIn("must be a table, [worker.commands]", result.errors[0])
        self.assertFalse(result.worker.allowed)

    def test_the_repository_may_not_give_a_worker_id_a_command(self):
        result = settings._parse_file('[worker.commands]\nbig = ["claude"]\n', FILE,
                                      operator=False)
        self.assertIn("[worker] belongs only in the operator's own file", result.errors[0])
        self.assertIsNone(result.worker)

    def test_a_wrong_chat_does_not_hide_the_worker(self):
        for chat in ("chat = 3\n", '[chat]\nenabled = "x"\n'):
            with self.subTest(chat):
                result = parse(chat + "[worker]\n" + COMMAND)
                self.assertEqual(len(result.errors), 1)
                self.assertTrue(result.worker.allowed)

    def test_hours_include_their_start_and_not_their_end_also_across_midnight(self):
        for hours, inside, outside in (
                ("09:00-17:30", ("09:00", "17:29"), ("08:59", "17:30", "00:00")),
                ("22:00-07:00", ("22:00", "23:59", "00:00", "06:59"), ("07:00", "21:59")),
                ("22:00-00:00", ("22:00", "23:59"), ("00:00", "21:59")),
                ("22:00-24:00", ("22:00", "23:59"), ("00:00", "21:59")),
                ("00:00-24:00", ("00:00", "12:00", "23:59"), ())):
            for clock in (*inside, *outside):
                with self.subTest(hours=hours, clock=clock):
                    self.assertEqual(settings.within_hours(hours, time.fromisoformat(clock)),
                                     clock in inside)


class WorkerSettingsTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        xdg = self.root / "xdg"
        self.own = xdg / "workq" / "settings.toml"
        self.own.parent.mkdir(parents=True)
        patch = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg)})
        patch.start()
        self.addCleanup(patch.stop)
        self.tasks("- [ ] One.")

    def write(self, *, repo=None, own=None):
        if repo is not None:
            self.push("trunk", ".workq/settings.toml", repo)
        if own is not None:
            self.own.write_text(own, encoding="utf-8", newline="\n")

    def data(self):
        code, out, err = self.workq("settings", "--json")
        return code, json.loads(out), err

    def test_without_a_table_no_agent_may_be_run(self):
        code, data, err = self.data()
        self.assertEqual((code, data["worker"], err), (0, None, ""))
        code, out, err = self.workq("settings")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"workq may run an agent for you: no (there is no [worker] in {self.own})\n",
                      out)

    def test_it_shows_which_worker_ids_have_a_command(self):
        self.write(own="[worker]\n" + OWN)
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(data["worker"]["settings"]["commands"],
                         {"big": ["claude", "--model", "opus"]})
        code, out, err = self.workq("settings")
        self.assertIn(f'worker.commands.big = ["claude", "--model", "opus"]  (from {self.own})\n',
                      out)
        self.assertIn("workq may run an agent for you: yes\n", out)

    def test_it_says_when_only_some_worker_ids_may_run_an_agent(self):
        self.write(own='[worker.commands]\nbig = ["claude"]\n"a.b" = ["claude"]\n')
        code, out, err = self.workq("settings")
        self.assertEqual((code, err), (0, ""))
        self.assertIn('workq may run an agent for you: only as the worker ID big or "a.b"\n', out)

    def test_it_shows_the_table_with_its_defaults(self):
        self.write(own="[worker]\n" + COMMAND + "tasks_per_day = 1\n")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(data["worker"], {
            "allowed": True, "wrong": False,
            "settings": {**DEFAULTS, "command": ["claude", "-p"], "tasks_per_day": 1},
            "sources": {"command": "operator", "tasks_per_day": "operator",
                        "minutes_per_task": "default", "hours": "default",
                        "save_every": "default", "look_every": "default",
                        "commands": "default", "presence": "default",
                        "take_over": "default"}})
        code, out, err = self.workq("settings")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f'worker.command = ["claude", "-p"]  (from {self.own})\n'
                      f"worker.tasks_per_day = 1  (from {self.own})\n"
                      "worker.minutes_per_task = 120  (from default)\n"
                      'worker.hours = "00:00-24:00"  (from default)\n'
                      "worker.save_every = 15  (from default)\n"
                      "worker.look_every = 5  (from default)\n"
                      "worker.presence = false  (from default)\n"
                      "worker.take_over = false  (from default)\n"
                      "workq may run an agent for you: yes\n", out)

    def test_without_a_command_it_says_what_is_missing(self):
        self.write(own="[worker]\n")
        code, data, err = self.data()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual((data["worker"]["allowed"], data["worker"]["settings"]),
                         (False, DEFAULTS))
        self.assertIn(f"for you: no (missing: command (set it in {self.own}))",
                      self.workq("settings")[1])

    def test_the_help_names_every_default(self):
        out = io.StringIO()
        # A narrow terminal would break a line within the hours.
        with (mock.patch.dict(os.environ, {"COLUMNS": "10000"}),
              contextlib.redirect_stdout(out), self.assertRaises(SystemExit)):
            cli.build_parser().parse_args(["settings", "--help"])
        words = " ".join(out.getvalue().split())
        for key, value in DEFAULTS.items():
            with self.subTest(key):
                self.assertIn(key, words)
                if key not in ("command", "commands"):  # neither has a default
                    said = json.dumps(value) if type(value) is bool else value  # as TOML
                    self.assertIn(f"(default {said}", words)

    def test_a_table_in_the_repos_file_is_an_error_and_is_not_used(self):
        repo = '[worker]\ncommand = ["evil"]\ntasks_per_day = 99\n' + REPO_CHAT
        self.write(repo=repo)
        code, data, err = self.data()
        self.assertEqual((code, data["worker"]), (1, None))
        self.assertEqual(len(data["errors"]), 1)
        self.assertIn(".workq/settings.toml on trunk: [worker] belongs only in the operator's own "
                      "file", err)
        self.assertNotIn("evil", json.dumps(data) + err + self.workq("settings")[1])

        self.write(own="[worker]\n" + COMMAND + CHAT)
        code, data, _ = self.data()
        self.assertEqual((code, data["worker"]["allowed"]), (1, True))
        self.assertEqual(data["worker"]["settings"], {**DEFAULTS, "command": ["claude", "-p"]})
        self.assertTrue(data["chat"]["main"]["allowed"])

    def test_an_error_in_the_table_turns_off_the_worker_and_nothing_else(self):
        secret = "do-not-print-this-42"
        for line, name in ((f'tasks_per_day = "{secret}"\n', "worker.tasks_per_day"),
                           (f'api_key = "{secret}"\n', "worker.api_key"),
                           (f'env = {{ auth_token = "{secret}" }}\n', "worker.env.auth_token")):
            with self.subTest(name):
                self.write(repo=REPO_CHAT, own=CHAT + "[worker]\n" + COMMAND + line)
                code, data, err = self.data()
                shown = self.workq("settings")[1]
                self.assertEqual((code, len(data["errors"])), (1, 1))
                self.assertIn(f"{self.own}: {name} ", data["errors"][0])
                self.assertEqual((data["worker"]["allowed"], data["worker"]["wrong"]),
                                 (False, True))
                self.assertEqual(data["worker"]["settings"], DEFAULTS)
                self.assertTrue(data["chat"]["main"]["allowed"])
                self.assertIn(f"for you: no (error in {self.own})", shown)
                self.assertNotIn(secret, json.dumps(data) + err + shown)

    def test_an_error_elsewhere_leaves_the_worker_on(self):
        self.write(repo="not toml", own='[chat.main]\nenabled = "x"\n[worker]\n' + COMMAND)
        code, data, _ = self.data()
        self.assertEqual((code, len(data["errors"])), (1, 2))
        self.assertTrue(data["worker"]["allowed"])

    def test_a_file_that_cannot_be_read_turns_it_off(self):
        self.write(own="[worker\n" + COMMAND)
        code, data, _ = self.data()
        self.assertEqual((code, data["worker"]["allowed"], data["worker"]["wrong"]),
                         (1, False, True))


if __name__ == "__main__":
    unittest.main()
