"""Every `glance` of `workq commands --json` can be run by a program without asking."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from workq import catalog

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


if __name__ == "__main__":
    unittest.main()
