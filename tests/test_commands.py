"""`workq commands`: the command catalog read from the argument parsers."""
import argparse
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from workq import __version__, catalog, cli


class CommandsTest(unittest.TestCase):
    def run_command(self, *args, **env):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            status = cli.main(["commands", *args])
        return status, out.getvalue(), err.getvalue()

    def test_plain_text_lists_every_command_and_action_with_its_help(self):
        status, out, err = self.run_command()
        self.assertEqual((status, err), (0, ""))
        first = out.splitlines()[0]
        self.assertIn("workq ", first)
        self.assertIn(f"commands format {catalog.FORMAT}", first)
        data = catalog.describe()
        for command in data["commands"]:
            self.assertIn(f"{command['name']}  {command['help']}", out)
            for action in command["actions"]:
                self.assertIn(f"  {action['name']}  {action['help']}", out)

    def test_json_has_the_version_format_and_full_schema(self):
        status, out, err = self.run_command("--json")
        self.assertEqual((status, err), (0, ""))
        data = json.loads(out)
        self.assertEqual(set(data), {"version", "format", "commands"})
        self.assertEqual(data["format"], catalog.FORMAT)
        self.assertTrue(data["version"].startswith(__version__))
        commands = {command["name"]: command for command in data["commands"]}
        self.assertFalse(commands["commands"]["mutates"])
        self.assertTrue(commands["claim"]["mutates"])
        claim = commands["claim"]
        self.assertEqual((claim["mutates"], claim["actions"]), (True, []))
        options = {option["name"]: option for option in claim["options"]}
        worker = options["--worker"]
        self.assertEqual(worker, {
            "name": "--worker", "help": "your worker ID, unique among all workers",
            "required": True, "takes_value": True, "choices": None, "default": None})
        task = claim["arguments"][0]
        self.assertEqual((task["name"], task["required"], task["takes_value"]),
                         ("task", False, True))
        show_options = {option["name"]: option for option in commands["show"]["options"]}
        self.assertEqual((show_options["--json"]["required"],
                          show_options["--json"]["takes_value"],
                          show_options["--json"]["default"]), (False, False, False))
        summary_options = {option["name"]: option
                           for option in commands["summary"]["options"]}
        self.assertEqual((summary_options["--by"]["choices"], summary_options["--by"]["default"]),
                         (["worker", "model"], "worker"))
        sprint = commands["sprint"]
        self.assertFalse(sprint["mutates"])
        self.assertEqual({action["name"]: action["mutates"] for action in sprint["actions"]},
                         {"open": True, "close": True, "deliver": True, "sync": True, "end": True})
        close_options = {action["name"]: action for action in sprint["actions"]}["close"][
            "options"]
        self.assertEqual({option["name"]: option["required"] for option in close_options},
                         {"--test": True})

    def test_every_command_and_action_says_whether_it_mutates(self):
        data = catalog.describe()
        for command in data["commands"]:
            self.assertIsInstance(command["mutates"], bool, command["name"])
            for action in command["actions"]:
                self.assertIsInstance(action["mutates"], bool,
                                      f"{command['name']} {action['name']}")

    def test_a_new_command_without_a_mutates_flag_is_refused(self):
        parser = argparse.ArgumentParser(prog="workq")
        subs = parser.add_subparsers(title="commands")
        demo = subs.add_parser("demo", help="a new command")
        demo.add_argument("name", nargs="?", help="a name")
        demo.add_argument("--flag", action="store_true", help="a flag")
        with self.assertRaises(catalog.CatalogError):
            catalog.describe(parser)
        demo.workq_mutates = True
        with self.assertRaisesRegex(catalog.CatalogError, "demo does not say how to take a look"):
            catalog.describe(parser)
        demo.workq_glance = None
        data = catalog.describe(parser)
        [command] = data["commands"]
        self.assertEqual((command["name"], command["help"], command["mutates"]),
                         ("demo", "a new command", True))
        self.assertEqual(command["arguments"][0], {
            "name": "name", "help": "a name", "required": False, "takes_value": True,
            "choices": None, "default": None})
        self.assertEqual(command["options"][0], {
            "name": "--flag", "help": "a flag", "required": False, "takes_value": False,
            "choices": None, "default": False})

    def test_the_overview_gives_the_order_of_a_few_looks(self):
        commands = catalog.describe()["commands"]
        placed = sorted((command["overview"], command["name"]) for command in commands
                        if command["overview"] is not None)
        self.assertEqual(placed, [(1, "overview"), (2, "status"), (3, "who"), (4, "worker"), (5, "show")])
        self.assertEqual(len({number for number, _ in placed}), len(placed))
        for command in commands:
            if command["overview"] is not None:
                self.assertIsNotNone(command["glance"], command["name"])

    def test_it_needs_no_repo_network_or_gh(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with contextlib.chdir(directory.name), \
                mock.patch("subprocess.run", side_effect=AssertionError("ran a program")):
            status, out, err = self.run_command("--json")
        self.assertEqual((status, err), (0, ""))
        data = json.loads(out)
        self.assertEqual(data["format"], catalog.FORMAT)
        self.assertEqual(len(data["commands"]), len(catalog.describe()["commands"]))


if __name__ == "__main__":
    unittest.main()
