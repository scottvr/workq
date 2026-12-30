"""The number of Git starts by `claim` and `status` must not creep back up."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.repos import clone, commit_file, copy_prepared, git, init_bare, link_program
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

    def run_command(self, *args, cwd=None):
        if self.log.exists():
            self.log.unlink()
        out, err = io.StringIO(), io.StringIO()
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
               "WORKQ_NO_UPDATE_CHECK": "1"}
        with mock.patch.dict(os.environ, env), contextlib.chdir(cwd or self.repo), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = cli.main(list(args))
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return status, out.getvalue(), err.getvalue(), len(lines)

    def test_claim_on_50_tasks_does_not_grow_clearly_past_its_limit(self):
        status, out, err, starts = self.run_command("claim", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"].startswith("Task "), True)
        self.assertGreater(starts, 0)
        self.assertLessEqual(starts, 14, f"claim started Git {starts} times")

    def test_status_on_50_tasks_does_not_grow_clearly_past_its_limit(self):
        status, out, err, starts = self.run_command("status", "--json")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(len(json.loads(out)["tasks"]), 50)
        self.assertGreater(starts, 0)
        self.assertLessEqual(starts, 10, f"status started Git {starts} times")

    def test_worktree_and_subfolder_leave_no_temporary_refs(self):
        worktree = self.root / "wt"
        git(self.repo, "worktree", "add", "--quiet", str(worktree), "--detach", "HEAD")
        subfolder = self.repo / "sub"
        subfolder.mkdir()
        for cwd, worker in ((worktree, "alice"), (subfolder, "bob")):
            with self.subTest(cwd=cwd.name):
                status, _, err, _ = self.run_command("status", "--json", cwd=cwd)
                self.assertEqual((status, err), (0, ""))
                status, out, err, _ = self.run_command("claim", "--worker", worker, cwd=cwd)
                self.assertEqual((status, err), (0, ""))
                claim = json.loads(out)
                status, _, err, _ = self.run_command(
                    "renew", claim["task"], "--attempt", claim["attempt"], cwd=cwd)
                self.assertEqual((status, err), (0, ""))
                self.assertEqual(git(self.repo, "for-each-ref", "refs/workq/fetch",
                                     "refs/workq/commit"), "")

    def _raw_commit(self, branch, path, data):
        remote = self.root / "remote.git"
        parent = git(remote, "rev-parse", f"refs/heads/{branch}")
        message = b"raw\n"
        stream = (f"commit refs/heads/{branch}\nmark :1\n"
                  f"committer test <test@example.invalid> {int(__import__('time').time())} +0000\n"
                  f"data {len(message)}\n").encode() + message + b"\n"
        stream += f"from {parent}\n".encode()
        stream += f"M 100644 inline {path}\ndata {len(data)}\n".encode() + data + b"\n"
        stream += b"get-mark :1\n"
        subprocess.run(["git", "-C", str(remote), "fast-import", "--quiet"], input=stream,
                       check=True, capture_output=True)

    def test_bad_utf8_on_default_branch_does_not_break_a_sprint_target(self):
        remote = self.root / "remote.git"
        trunk = git(remote, "rev-parse", "refs/heads/trunk")
        git(remote, "update-ref", "refs/heads/sprint/test", trunk)
        self._raw_commit("trunk", "COMPLETED.md", b"# Completed\n\xff\n")
        commit_file(remote, "work-queue", ".workq/config.json",
                    json.dumps({"target": "sprint/test"}) + "\n")
        status, out, err, _ = self.run_command("status", "--json")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(len(json.loads(out)["tasks"]), 50)
        status, out, err, _ = self.run_command("claim", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["target"], "sprint/test")

    def test_a_target_without_tasks_names_the_file_and_branch(self):
        remote = self.root / "remote.git"
        commit_file(remote, "empty", "README", "nothing\n")
        commit_file(remote, "work-queue", ".workq/config.json",
                    json.dumps({"target": "empty"}) + "\n")
        for args in (("status",), ("claim", "--worker", "alice")):
            with self.subTest(args):
                status, out, err, _ = self.run_command(*args)
                self.assertEqual((status, out), (1, ""))
                self.assertIn("TASKS.md", err)
                self.assertIn("empty", err)

    def test_other_json_file_in_workq_directory_is_not_a_record(self):
        remote = self.root / "remote.git"
        commit_file(remote, "work-queue", ".workq/notes.json", '{"note": 1}\n')
        status, out, err, _ = self.run_command("status", "--json")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(len(json.loads(out)["tasks"]), 50)


if __name__ == "__main__":
    unittest.main()
