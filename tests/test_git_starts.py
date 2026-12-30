"""The number of Git starts by `claim` and `status` must not creep back up."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.repos import clone, commit_file, copy_prepared, init_bare, link_program
from workq import cli


def prepare(root):
    init_bare(root / "remote.git", "--initial-branch=trunk")
    commit_file(root / "remote.git", "work-queue", "README", "claims\n")
    clone(root / "remote.git", root / "alice")
    boxes = "\n\n".join(f"- [ ] Task {n}." for n in range(1, 51))
    commit_file(root / "remote.git", "trunk", "TASKS.md", f"## Work\n\n{boxes}\n")


class GitStartsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        copy_prepared(prepare, self.root)
        self.repo = self.root / "alice"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "git.log"
        real = shutil.which("git")
        wrapper = f"""#!{sys.executable} -IS
import os, subprocess, sys
with open({str(self.log)!r}, "a") as file:
    file.write("x\\n")
if os.name == "nt":
    sys.exit(subprocess.call([{real!r}, *sys.argv[1:]]))
os.execv({real!r}, [{real!r}, *sys.argv[1:]])
"""
        link_program(self.bin / "git", wrapper)
        link_program(self.bin / "gh", f"""#!{sys.executable} -IS
import json, sys
args = sys.argv[1:]
if args[:2] == ["pr", "list"]:
    print("[]")
elif args[:2] == ["pr", "view"]:
    print(json.dumps({{"body": ""}}))
else:
    sys.exit(0)
""")

    def run_command(self, *args):
        if self.log.exists():
            self.log.unlink()
        out, err = io.StringIO(), io.StringIO()
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
               "WORKQ_NO_UPDATE_CHECK": "1"}
        with mock.patch.dict(os.environ, env), contextlib.chdir(self.repo), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = cli.main(list(args))
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return status, out.getvalue(), err.getvalue(), len(lines)

    def test_claim_on_50_tasks_does_not_grow_clearly_past_its_limit(self):
        status, out, err, starts = self.run_command("claim", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"].startswith("Task "), True)
        self.assertGreater(starts, 0)
        self.assertLessEqual(starts, 12, f"claim started Git {starts} times")

    def test_status_on_50_tasks_does_not_grow_clearly_past_its_limit(self):
        status, out, err, starts = self.run_command("status", "--json")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(len(json.loads(out)["tasks"]), 50)
        self.assertGreater(starts, 0)
        self.assertLessEqual(starts, 9, f"status started Git {starts} times")


if __name__ == "__main__":
    unittest.main()
