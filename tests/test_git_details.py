"""Git plumbing details for claim records and missing objects."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.repos import clone, commit_file, copy_prepared, git, init_bare, link_program
from workq.claims import GitError, Queue


def prepare(root):
    init_bare(root / "remote.git", "--initial-branch=trunk")
    commit_file(root / "remote.git", "work-queue", "README", "claims\n")
    commit_file(root / "remote.git", "trunk", "TASKS.md", "## Work\n\n- [ ] One.\n")
    clone(root / "remote.git", root / "alice")


class GitDetailTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        copy_prepared(prepare, self.root)
        self.repo = self.root / "alice"
        self.remote = self.root / "remote.git"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        real = shutil.which("git")
        source = f"""#!{sys.executable} -IS
import os, subprocess, sys
args = sys.argv[1:]
if "cat-file" in args and "blob" in args:
    sys.stderr.write("fatal: Pfad existiert nicht in 'ref' (deutsch)\\n")
    sys.exit(128)
if os.name == "nt":
    sys.exit(subprocess.call([{real!r}, *args]))
os.execv({real!r}, [{real!r}, *args])
"""
        link_program(self.bin / "git", source)

    def test_a_missing_file_is_none_even_when_git_speaks_german(self):
        queue = Queue(self.repo)
        queue.load()
        commit = queue.fetch_branch("trunk")
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}
        with mock.patch.dict(os.environ, env):
            self.assertIsNone(queue.read_file(commit, "NOPE.md"))

    def test_a_missing_commit_is_a_git_error_not_a_missing_file(self):
        queue = Queue(self.repo)
        queue.load()
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}
        with mock.patch.dict(os.environ, env):
            with self.assertRaises(GitError):
                queue.read_file("1" * 40, "TASKS.md")

    def test_a_claim_without_a_configured_identity_is_refused(self):
        queue = Queue(self.repo)
        snapshot = queue.load()
        base = queue.fetch_branch("trunk")
        for key in ("user.name", "user.email"):
            subprocess.run(["git", "-C", str(self.repo), "config", "--unset-all", key],
                           capture_output=True)
        git(self.repo, "config", "user.useConfigOnly", "true")
        empty = self.root / "empty.gitconfig"
        empty.write_text("")
        before = git(self.remote, "rev-parse", "work-queue")
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
               "GIT_CONFIG_GLOBAL": str(empty), "GIT_CONFIG_NOSYSTEM": "1"}
        with mock.patch.dict(os.environ, env):
            for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL",
                        "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
                os.environ.pop(key, None)
            with self.assertRaises(GitError):
                queue.claim(snapshot, ["Work"], "One.", base, "alice", target="trunk")
        self.assertEqual(git(self.remote, "rev-parse", "work-queue"), before)

    def test_a_non_utf8_config_setting_does_not_break_a_claim(self):
        config = Path(self.repo) / ".git" / "config"
        with open(config, "ab") as file:
            file.write(b"[weird]\n\tvalue = \xff\n")
        queue = Queue(self.repo)
        snapshot = queue.load()
        base = queue.fetch_branch("trunk")
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}
        with mock.patch.dict(os.environ, env):
            claim = queue.claim(snapshot, ["Work"], "One.", base, "alice", target="trunk")
        self.assertEqual(claim.text, "One.")

    def test_a_claim_commit_keeps_its_author_and_committer(self):
        queue = Queue(self.repo)
        snapshot = queue.load()
        base = queue.fetch_branch("trunk")
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
               "GIT_AUTHOR_NAME": "Alice Author", "GIT_AUTHOR_EMAIL": "alice@example.invalid",
               "GIT_COMMITTER_NAME": "Carol Committer",
               "GIT_COMMITTER_EMAIL": "carol@example.invalid"}
        with mock.patch.dict(os.environ, env):
            queue.claim(snapshot, ["Work"], "One.", base, "alice", target="trunk")
        who = git(self.remote, "log", "-1", "--format=%an <%ae>|%cn <%ce>", "work-queue")
        self.assertEqual(who, "Alice Author <alice@example.invalid>|"
                              "Carol Committer <carol@example.invalid>")
        self.assertEqual(git(self.repo, "for-each-ref", "refs/workq/fetch",
                             "refs/workq/commit"), "")


if __name__ == "__main__":
    unittest.main()
