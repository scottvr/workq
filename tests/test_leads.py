"""`[lead]` in the repo's settings keeps a lead's commands to the leads."""
import json
import sys
import unittest
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from workq import catalog

# Says who is logged in, from the file `login` beside it, and otherwise lists no pull requests.
FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
if args[:2] == ["api", "user"]:
    if not (here / "login").exists():
        sys.exit("To get started with GitHub CLI, please run: gh auth login")
    print(json.dumps({{"login": (here / "login").read_text()}}))
else:
    print("[]")
"""

LEADS = '[lead]\nlogins = ["Ada", "grace"]\n'
COMMIT = "0" * 40


class LeadTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)
        self.tasks("- [ ] One.", "- [ ] Two.")
        self.claim = self.hold("Two.")
        self.file = self.root / "new.md"
        self.file.write_text("## Work\n\n- [ ] New.\n", encoding="utf-8")

    def settings(self, text=LEADS):
        self.push("trunk", ".workq/settings.toml", text)

    def log_in(self, name):
        (self.bin / "login").write_text(name)

    def commands(self):
        stop = (self.claim.task, "--maintainer", "--reason", "x")
        return (("publish", str(self.file)), ("publish", str(self.file), "--merge"),
                ("merge", "1", "--commit", COMMIT), ("reject", "1", "--reason", "x"),
                ("handover", "1", "--reason", "x"),
                ("revise", "1", "--reason", "x"), ("tidy",), ("hold", "One.", "--for", "bob"),
                ("hold", "One.", "--end"), ("sprint", "open", "next"),
                ("sprint", "close", "--test", "true"), ("sprint", "end"),
                ("pause", *stop), ("release", *stop))

    def assert_each_refuses(self, *messages):
        for command in self.commands():
            with self.subTest(command=command[:2]):
                before = git(self.remote, "for-each-ref")
                (self.bin / "gh.log").unlink(missing_ok=True)
                code, out, err = self.workq(*command)
                self.assertEqual((code, out), (1, ""), err)
                for message in ("is for this repo's leads", "Nothing was changed", *messages):
                    self.assertIn(message, err)
                self.assertEqual(git(self.remote, "for-each-ref"), before)
                self.assertEqual([call for call in self.gh_calls() if call[:2] != ["api", "user"]],
                                 [])

    def test_somebody_else_is_refused_by_every_command_and_nothing_changes(self):
        self.settings()
        self.log_in("mallory")
        self.assert_each_refuses("Ada, grace", "logged in as mallory")
        _, _, err = self.workq("publish", str(self.file))
        self.assertIn("workq propose", err)

    def described(self, command):
        """The catalog's node for what `command` runs, and what of it is used that is for leads."""
        name, *rest = command
        node = {one["name"]: one for one in catalog.describe()["commands"]}[name]
        actions = {one["name"]: one for one in node["actions"]}
        if rest and rest[0] in actions:
            node = actions[rest.pop(0)]
        words = [one for one in node["arguments"] if rest and not rest[0].startswith("--")]
        options = [one for one in node["options"] if one["name"] in rest]
        return node, [one["name"] for one in words + options if one["lead_only"]]

    def test_the_catalog_describes_what_is_refused(self):
        for command in self.commands():
            with self.subTest(command=command):
                node, theirs = self.described(command)
                self.assertTrue(node["lead_only"] or node["lead_note"])
                if command[0] in ("hold", "pause", "release") or "--merge" in command:
                    self.assertTrue(theirs)
        for command in (("hold",), ("sprint",), ("publish", "x", "--dry-run"),
                        ("release", "x", "--attempt", "x", "--reason", "x")):
            with self.subTest(command=command):
                node, theirs = self.described(command)
                self.assertFalse(node["lead_only"])
                if command[0] != "publish":
                    self.assertEqual(theirs, [])

    def test_an_unknown_login_is_refused(self):
        self.settings()
        self.assert_each_refuses("cannot be found out", "gh auth login")

    def test_a_wrong_list_refuses_even_a_lead_and_says_how_to_repair_it(self):
        self.log_in("Ada")
        for text in ("[lead]\n", "[lead]\nlogins = []\n", '[lead]\nlogins = "Ada"\n',
                     '[lead]\nlogins = ["@Ada"]\n', "lead = 1\n", "[lead\n"):
            with self.subTest(text=text):
                self.settings(text)
                code, _, err = self.workq("hold", "One.", "--for", "bob")
                self.assertEqual(code, 1)
                self.assertIn("To repair it", err)

    def test_a_lead_is_let_through_whatever_the_case(self):
        self.settings()
        self.log_in("ADA")
        code, _, err = self.workq("hold", "One.", "--for", "bob")
        self.assertEqual(code, 0, err)
        code, _, err = self.workq("pause", self.claim.task, "--maintainer", "--reason", "x")
        self.assertEqual(code, 0, err)

    def test_without_the_table_anyone_may_and_gh_is_not_asked(self):
        self.settings('[chat.main]\nchannel = "#x"\n')
        code, _, err = self.workq("hold", "One.", "--for", "bob")
        self.assertEqual(code, 0, err)
        self.assertEqual([call for call in self.gh_calls() if call[:2] == ["api", "user"]], [])

    def test_the_operator_file_does_not_name_leads(self):
        path = self.root / "xdg" / "workq" / "settings.toml"
        path.parent.mkdir(parents=True)
        path.write_text(LEADS, encoding="utf-8")
        with mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": str(self.root / "xdg")}):
            code, _, err = self.workq("hold", "One.", "--for", "bob")
        self.assertEqual(code, 0, err)

    def test_reading_and_a_worker_own_task_stay_open(self):
        self.settings()
        self.log_in("mallory")
        for command in (("hold",), ("sprint",), ("status",),
                        ("publish", str(self.file), "--dry-run"),
                        ("release", self.claim.task, "--attempt", self.claim.attempt,
                         "--reason", "x")):
            with self.subTest(command=command[:2]):
                code, _, err = self.workq(*command)
                self.assertEqual(code, 0, err)

    def test_settings_shows_the_leads_and_whether_you_are_one(self):
        self.settings()
        for name, answer in (("grace", "the gh login grace can run lead commands here"),
                             ("mallory", "the gh login mallory is not one of the leads"),
                             (None, "can run lead commands here: unknown")):
            with self.subTest(name=name):
                (self.bin / "login").unlink(missing_ok=True)
                if name:
                    self.log_in(name)
                code, out, err = self.workq("settings")
                self.assertEqual(code, 0, err)
                self.assertIn("leads: Ada, grace", out)
                self.assertIn(answer, out)
                self.assertIn("started as a worker is still a worker", out)
        self.log_in("grace")
        _, out, _ = self.workq("settings", "--json")
        self.assertEqual(json.loads(out)["lead"], {
            "logins": ["Ada", "grace"], "login": "grace", "you": True, "problem": None})


if __name__ == "__main__":
    unittest.main()
