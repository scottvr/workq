"""Every `glance` and `data` of `workq commands --json` can be run by a program without asking."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from workq import catalog

# A Claude Code without plugins.
FAKE_CLAUDE = f"#!{sys.executable} -IS\nprint('[]')\n"

# A logged-in gh for a repo with no pull request and no issue. It refuses to change anything.
FAKE_GH = f"#!{sys.executable} -IS\n" + '''
import json, re, sys
args = sys.argv[1:]
if args[:2] in (["pr", "list"], ["issue", "list"]):
    print("[]")
elif args[:2] == ["auth", "status"]:
    print("Logged in")
elif args[:2] == ["api", "graphql"]:
    # The logins of commits and pull requests. It knows none of them.
    asked = re.findall(r"\\b((?:commit|pr)_\\w+):", " ".join(args))
    print(json.dumps({"data": {"repository": dict.fromkeys(asked)}}))
elif args[:1] == ["api"] and "--method" in args and args[args.index("--method") + 1] != "GET":
    sys.exit(f"a look may not change anything: {args}")
elif args[:1] == ["api"]:
    print(json.dumps({"login": "alice"}))
else:
    sys.exit(f"unexpected: {args}")
'''


class GlanceTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)
        link_program(self.bin / "claude", FAKE_CLAUDE)
        self.own = self.root / "own"
        patch = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.own / "config"), "XDG_STATE_HOME": str(self.own / "state"),
            "LOCALAPPDATA": str(self.own / "state")})
        patch.start()
        self.addCleanup(patch.stop)
        self.tasks("- [ ] One.", "- [ ] Two.")
        self.hold("One.")
        (self.own / "config" / "workq").mkdir(parents=True)
        (self.own / "config" / "workq" / "settings.toml").write_text(
            '[worker]\ncommand = ["agent"]\n', encoding="utf-8")

    def everything(self):
        files = {str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None
                 for folder in (self.own, self.repo) for path in Path(folder).rglob("*")
                 if ".git" not in path.relative_to(folder).parts}
        return (files, git(self.remote, "for-each-ref"),
                git(self.repo, "for-each-ref", "refs/heads", "refs/tags"),
                git(self.repo, "status", "--porcelain"), git(self.repo, "config", "--local", "-l"))

    def test_every_glance_ends_and_changes_nothing(self):
        looks = [(command["name"], command["glance"]) for command in catalog.describe()["commands"]
                 if command["glance"] is not None]
        self.assertGreater(len(looks), 8)
        before = self.everything()
        for name, glance in looks:
            with self.subTest(name):
                code, out, err = self.workq(name, *glance)
                # check-setup exits with 1 if something is missing, which it then says.
                self.assertIn(code, (0, 1) if name == "check-setup" else (0,), err)
                self.assertTrue(out, err)
                self.assertEqual(self.everything(), before)

    def test_every_look_gives_its_facts_as_json_and_changes_nothing(self):
        looks = [command for command in catalog.describe()["commands"]
                 if command["glance"] is not None]
        before = self.everything()
        for command in looks:
            with self.subTest(command["name"]):
                self.assertEqual(command["data"][-1], "--json")
                self.assertNotIn("--table", command["data"])
                code, out, err = self.workq(command["name"], *command["data"])
                self.assertIn(code, (0, 1) if command["name"] == "check-setup" else (0,), err)
                self.assertIsInstance(json.loads(out), dict)
                self.assertEqual(self.everything(), before)

    def test_holds_prices_and_proposals_as_json(self):
        self.assertEqual(json.loads(self.workq("hold", "--json")[1]), {"holds": []})
        self.assertEqual(self.workq("hold", "Two.", "--for", "bob")[0], 0)
        [hold] = json.loads(self.workq("hold", "--json")[1])["holds"]
        self.assertEqual((hold["text"], hold["for"]), ("Two.", "bob"))
        self.assertEqual(json.loads(self.workq("propose", "--json")[1]), {"proposals": []})
        table = json.loads(self.workq("prices", "--json")[1])
        model = table["providers"][0]["models"][0]
        self.assertIn("input", model["tiers"][0]["rates"])
        self.assertIs(type(model["expired"]), bool)
        for args in (("hold", "Two.", "--end", "--json"), ("propose", "--show", "1", "--json")):
            code, out, err = self.workq(*args)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("--json only goes with the list", err)


if __name__ == "__main__":
    unittest.main()
