"""`workq commands`: the command catalog read from the argument parsers."""
import argparse
import ast
import contextlib
import inspect
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import workq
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
            "required": True, "takes_value": True, "choices": None, "default": None,
            "lead_only": False})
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
            "choices": None, "default": None, "lead_only": False})
        self.assertEqual(command["options"][0], {
            "name": "--flag", "help": "a flag", "required": False, "takes_value": False,
            "choices": None, "default": False, "lead_only": False})

    def test_the_overview_gives_the_order_of_a_few_looks(self):
        commands = catalog.describe()["commands"]
        placed = sorted((command["overview"], command["name"]) for command in commands
                        if command["overview"] is not None)
        self.assertEqual(placed, [(1, "overview"), (2, "status"), (3, "who"), (4, "worker"), (5, "show")])
        self.assertEqual(len({number for number, _ in placed}), len(placed))
        for command in commands:
            if command["overview"] is not None:
                self.assertIsNotNone(command["glance"], command["name"])

    def test_it_says_what_is_for_leads_and_the_text_marks_it(self):
        commands = {command["name"]: command for command in catalog.describe()["commands"]}
        self.assertTrue(commands["merge"]["lead_only"])
        self.assertFalse(commands["sprint"]["lead_only"])
        self.assertTrue(all(action["lead_only"] for action in commands["sprint"]["actions"]))
        parts = {name: [one["name"] for one in command["arguments"] + command["options"]
                        if one["lead_only"]]
                 for name, command in commands.items()}
        self.assertEqual({name: part for name, part in parts.items() if part}, {
            "hold": ["task", "--for", "--end", "--minutes"], "pause": ["--maintainer"],
            "publish": ["--merge", "--wait", "--timeout"], "release": ["--maintainer"]})
        _, out, _ = self.run_command()
        lines = {line.split("  ")[0]: line for line in out.splitlines()}
        self.assertTrue(lines["merge"].endswith("  [for leads]"))
        self.assertTrue(lines["pause"].endswith("  [for leads: --maintainer]"))
        self.assertNotIn("for leads", lines["claim"])
        self.assertIn("\n  open  start a sprint and send new work to it  [for leads]\n", out)

    def test_what_is_for_leads_is_what_calls_require(self):
        """Follow each command and action to `leads.require`, and each such call back to one."""
        reached = set()

        def requires(function, seen=frozenset()):
            function = inspect.unwrap(function)
            reached.add((Path(function.__code__.co_filename).resolve(), function.__name__))
            seen = seen | {function}
            codes, names = [function.__code__], set()
            while codes:
                code = codes.pop()
                names.update(code.co_names)
                codes += [one for one in code.co_consts if inspect.iscode(one)]
            called = [function.__globals__.get(name) for name in names]
            found = [requires(one, seen) for one in called
                     if inspect.isfunction(one) and one.__module__.startswith("workq.commands")
                     and inspect.unwrap(one) not in seen]
            return {"leads", "require"} <= names or any(found)

        def check(parser, node, path):
            run = parser.get_default("run")
            with self.subTest(path):
                described = node["lead_only"] or node["lead_note"] is not None
                self.assertEqual(described, requires(run),
                                 f"workq {path}: set workq_lead_only or workq_lead_note on its "
                                 "parser if, and only if, it calls leads.require")
                self.assertFalse(node["lead_only"] and node["lead_note"])
                if any(one["lead_only"] for one in node["arguments"] + node["options"]):
                    self.assertIsNotNone(node["lead_note"])
            children = {name: sub for name, _, sub in catalog._subcommands(parser)}
            for action in node["actions"]:
                check(children[action["name"]], action, f"{path} {action['name']}")

        parser = cli.build_parser()
        parsers = {name: sub for name, _, sub in catalog._subcommands(parser)}
        for command in catalog.describe(parser)["commands"]:
            check(parsers[command["name"]], command, command["name"])

        # A call that none of them leads to would go undescribed, such as one in a library module.
        for path in Path(workq.__file__).parent.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "workq.leads":
                    self.assertNotIn("require", [name.name for name in node.names], path)
            calls = [node for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                     and node.attr == "require" and getattr(node.value, "id", None) == "leads"]
            within = [node for function in ast.walk(tree)
                      if isinstance(function, ast.FunctionDef)
                      and (path.resolve(), function.name) in reached
                      for node in ast.walk(function) if node in calls]
            self.assertEqual(set(calls), set(within), f"{path} calls leads.require where no "
                             "command or action is seen to lead")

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
