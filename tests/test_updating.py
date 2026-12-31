"""The outdated-copy notice, against local git remotes and an installed metadata fixture."""
import contextlib
import io
import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests import test_choosing
from tests.repos import commit_file, git, init_bare
from workq import updating
from workq.ledger import default_path as ledger_path

NOW = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
CLONE_NOTICE = "workq: this copy is behind its remote; update with `git pull`"


class UpdateCheckTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / "state"
        self.remote = self.root / "remote.git"
        env = mock.patch.dict(os.environ, {
            "XDG_STATE_HOME": str(self.state), "WORKQ_NO_UPDATE_CHECK": "0"})
        env.start()
        self.addCleanup(env.stop)
        self.remote.mkdir()

    def clone(self, *, own_commit=False):
        """Make a bare remote with main at one commit, and a clone of it."""
        init_bare(self.remote, "--initial-branch=main")
        commit = commit_file(self.remote, "main", "file", "one\n")
        local = self.root / "clone"
        subprocess.run(["git", "init", "--quiet", "--initial-branch=main", str(local)],
                       check=True)
        git(local, "remote", "add", "origin", str(self.remote))
        git(local, "fetch", "--quiet", "origin")
        git(local, "reset", "--quiet", "--hard", "origin/main")
        if own_commit:
            git(local, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                "commit", "--quiet", "--allow-empty", "-m", "Own work")
        return local, commit

    def installed(self, commit, *, direct=True, installer=None):
        """Make an installed-looking package tree, with direct_url.json unless not `direct`."""
        site = self.root / "site-packages"
        package = site / "workq"
        package.mkdir(parents=True)
        (package / "updating.py").write_text("")
        info = site / "workq-0.0.1.dist-info"
        info.mkdir()
        if installer:
            (info / "INSTALLER").write_text(installer + "\n")
        if direct:
            (info / "direct_url.json").write_text(json.dumps({
                "url": self.remote.as_uri(),
                "vcs_info": {"vcs": "git", "commit_id": commit}}))
        return package / "updating.py"

    def check(self, package, now=NOW):
        return updating.check_for_update(now=now, package=package)

    def advance_remote(self, content="two\n"):
        return commit_file(self.remote, "main", "file", content)

    def test_a_clone_behind_its_remote_is_reported(self):
        local, _ = self.clone()
        self.advance_remote()
        package = local / "workq" / "updating.py"
        self.assertEqual(self.check(package), CLONE_NOTICE)
        self.assertTrue(any((self.state / "workq").iterdir()))

    def test_a_clone_up_to_date_is_silent(self):
        local, _ = self.clone()
        package = local / "workq" / "updating.py"
        self.assertIsNone(self.check(package))

    def test_a_clone_with_commits_of_its_own_is_not_behind(self):
        local, _ = self.clone(own_commit=True)
        package = local / "workq" / "updating.py"
        self.assertIsNone(self.check(package))

    def test_an_installed_copy_behind_its_remote_is_reported_with_its_reinstall(self):
        _, commit = self.clone()
        self.advance_remote()
        package = self.installed(commit)
        message = self.check(package)
        self.assertIn("uv tool install --reinstall git+", message)
        self.assertIn(self.remote.as_uri(), message)
        self.assertIn("behind its remote", message)

    def test_a_copy_installed_with_pip_is_told_to_use_pip(self):
        _, commit = self.clone()
        self.advance_remote()
        message = self.check(self.installed(commit, installer="pip"))
        self.assertIn(f"`pip install --force-reinstall git+{self.remote.as_uri()}`", message)
        self.assertNotIn("uv", message.split("git+")[0])

    def test_a_copy_installed_with_uv_is_told_to_use_uv(self):
        _, commit = self.clone()
        self.advance_remote()
        message = self.check(self.installed(commit, installer="uv"))
        self.assertIn("uv tool install --reinstall git+", message)

    def test_an_installed_copy_up_to_date_is_silent(self):
        _, commit = self.clone()
        package = self.installed(commit)
        self.assertIsNone(self.check(package))

    def test_an_installed_copy_without_direct_url_says_nothing(self):
        _, commit = self.clone()
        self.advance_remote()
        package = self.installed(commit, direct=False)
        self.assertIsNone(self.check(package))
        self.assertFalse((self.state / "workq").exists())

    def test_no_network_is_silent(self):
        local, _ = self.clone()
        self.remote.rename(self.root / "away.git")
        package = local / "workq" / "updating.py"
        self.assertIsNone(self.check(package))

    def test_a_remote_that_never_answers_gives_up_silently(self):
        local, _ = self.clone()
        package = local / "workq" / "updating.py"
        timeout = subprocess.TimeoutExpired(["git", "ls-remote"], updating.TIMEOUT)
        with mock.patch.object(updating.subprocess, "run", side_effect=timeout):
            self.assertIsNone(self.check(package))

    def test_a_server_that_accepts_and_never_answers_is_given_up_on_in_time(self):
        # The connection is accepted by the system, and nobody reads from it.
        with socket.create_server(("127.0.0.1", 0)) as server:
            local, _ = self.clone()
            git(local, "remote", "set-url", "origin",
                f"http://127.0.0.1:{server.getsockname()[1]}/project.git")
            began = time.monotonic()
            with mock.patch.object(updating, "TIMEOUT", 1):
                self.assertIsNone(self.check(local / "workq" / "updating.py"))
            took = time.monotonic() - began
        self.assertGreaterEqual(took, 1)  # it did wait for an answer
        self.assertLess(took, 30)
        # Git's helper for the network outlives Git until the server closes the connection. Windows
        # does not remove a directory that a program is running in, so wait for the helper to end.
        # On a busy machine that took more than ten seconds.
        for _ in range(600):
            try:
                local.rename(local.with_name("unused"))
                break
            except PermissionError:
                time.sleep(0.1)

    def test_the_daily_limit_is_once_per_copy_and_uses_state_beside_the_ledger(self):
        local, _ = self.clone()
        self.advance_remote()
        package = local / "workq" / "updating.py"
        self.assertEqual(self.check(package), CLONE_NOTICE)
        state = ledger_path().with_name("update-check.json")
        self.assertTrue(state.is_file())
        self.assertEqual(state, self.state / "workq" / "update-check.json")
        self.assertFalse(str(state).startswith(str(local)))
        # Same day: not looked at again, even if the remote changed.
        self.advance_remote("three\n")
        with mock.patch.object(updating, "_remote_head", side_effect=AssertionError("looked again")):
            self.assertIsNone(self.check(package, now=NOW + timedelta(hours=5)))
        # Next day: looked at again and reported again.
        self.assertEqual(self.check(package, now=NOW + timedelta(days=1)), CLONE_NOTICE)

    def test_the_variable_turns_it_off(self):
        local, _ = self.clone()
        self.advance_remote()
        package = local / "workq" / "updating.py"
        with mock.patch.dict(os.environ, {"WORKQ_NO_UPDATE_CHECK": "1"}):
            self.assertIsNone(self.check(package))

    def test_notice_prints_one_line(self):
        out = io.StringIO()
        with mock.patch.object(updating, "check_for_update", return_value=CLONE_NOTICE):
            updating.notice(out)
        self.assertEqual(out.getvalue(), CLONE_NOTICE + "\n")


class CommandNoticeTest(test_choosing.ChoosingTest):
    def test_status_and_claim_show_the_notice_on_stderr_without_changing_results(self):
        self.tasks("- [ ] One.")
        warning = "workq: this copy is behind its remote; update with `git pull`"
        with mock.patch.object(updating, "check_for_update", return_value=warning):
            status, out, err = self.workq("status")
        self.assertEqual(status, 0)
        self.assertIn(warning, err)
        self.assertIn("available:", out)
        with mock.patch.object(updating, "check_for_update", return_value=warning):
            status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual(status, 0)
        self.assertIn(warning, err)
        self.assertEqual(json.loads(out)["text"], "One.")


if __name__ == "__main__":
    unittest.main()
