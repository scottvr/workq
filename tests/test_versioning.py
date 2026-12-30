"""The workq version label, claim records, status/show display, and worker report command wiring."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_choosing, test_showing, test_submitting
from tests.repos import commit_file, git, init_bare
from workq import __version__ as BASE, versioning


class VersionTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def clone(self, name="clone", *, branch="main"):
        root = self.root / name
        root.mkdir()
        subprocess.run(["git", "init", "--quiet", f"--initial-branch={branch}", str(root)],
                       check=True)
        git(root, "config", "user.name", "t")
        git(root, "config", "user.email", "t@example.invalid")
        (root / "workq").mkdir()
        (root / "workq" / "versioning.py").write_text("")
        (root / "tracked.txt").write_text("one\n")
        git(root, "add", ".")
        git(root, "commit", "--quiet", "-m", "First")
        return root, root / "workq" / "versioning.py"

    def installed(self, commit):
        site = self.root / "site-packages"
        package = site / "workq"
        package.mkdir(parents=True, exist_ok=True)
        module = package / "versioning.py"
        module.write_text("")
        info = site / f"workq-{BASE}.dist-info"
        info.mkdir(exist_ok=True)
        (info / "direct_url.json").write_text(json.dumps({
            "url": "https://example.invalid/workq.git",
            "vcs_info": {"vcs": "git", "commit_id": commit}}))
        return module

    def test_a_clone_reports_its_short_commit_and_dirty_state(self):
        root, module = self.clone()
        short = git(root, "rev-parse", "--short=7", "HEAD")
        self.assertEqual(versioning.current_version(module), f"{BASE}+{short}")
        (root / "tracked.txt").write_text("two\n")
        self.assertEqual(versioning.current_version(module), f"{BASE}+{short}.dirty")
        git(root, "checkout", "--quiet", "--", "tracked.txt")
        (root / "untracked.txt").write_text("new\n")
        self.assertEqual(versioning.current_version(module), f"{BASE}+{short}")

    def test_finding_a_clone_version_uses_at_most_two_local_git_commands(self):
        root, module = self.clone()
        original = versioning._run_git
        calls = []

        def counted(args):
            calls.append(args)
            return original(args)

        with mock.patch.object(versioning, "_run_git", side_effect=counted):
            label = versioning.current_version(module)
        self.assertTrue(label.startswith(f"{BASE}+"))
        self.assertLessEqual(len(calls), 2)
        for args in calls:
            self.assertFalse(any(word in args for word in ("fetch", "ls-remote", "push")))

    def test_finding_a_version_never_waits_by_sleeping_or_uses_a_timeout(self):
        root, module = self.clone()
        calls = []

        def fake_run(args, **kwargs):
            calls.append((args, kwargs))
            self.assertNotIn("timeout", kwargs)
            out = "abcdef1\n" if "rev-parse" in args else ""
            return subprocess.CompletedProcess(args, 0, out, "")

        with (mock.patch.object(versioning.subprocess, "run", side_effect=fake_run),
              mock.patch("time.sleep", side_effect=AssertionError("time.sleep was called"))):
            label = versioning.current_version(module)
        self.assertEqual(label, f"{BASE}+abcdef1")
        self.assertEqual(len(calls), 2)

    def test_an_installed_copy_reads_direct_url_without_git(self):
        commit = "0123456789abcdef0123456789abcdef01234567"
        module = self.installed(commit)
        with mock.patch.object(versioning, "_run_git",
                               side_effect=AssertionError("git was started")):
            label = versioning.current_version(module)
        self.assertEqual(label, f"{BASE}+0123456")

    def test_an_unknown_copy_is_unknown_and_never_fails(self):
        package = self.root / "empty" / "workq" / "versioning.py"
        package.parent.mkdir(parents=True)
        package.write_text("")
        self.assertEqual(versioning.current_version(package), f"{BASE}+unknown")
        with mock.patch.object(versioning, "_run_git", side_effect=OSError("no git")):
            self.assertEqual(versioning.current_version(package), f"{BASE}+unknown")

    def test_commit_of_reads_valid_labels(self):
        self.assertEqual(versioning.commit_of(f"{BASE}+ABCDEF1"), "abcdef1")
        self.assertEqual(versioning.commit_of(f"{BASE}+abcdef1.dirty"), "abcdef1")
        self.assertIsNone(versioning.commit_of(f"{BASE}+unknown"))
        self.assertIsNone(versioning.commit_of(None))

    def test_behind_main_checks_workq_commits_the_clone_knows(self):
        remote = self.root / "remote.git"
        init_bare(remote, "--initial-branch=main")
        first = commit_file(remote, "main", "workq/x.py", "one\n")
        local = self.root / "local"
        subprocess.run(["git", "clone", "--quiet", str(remote), str(local)], check=True)
        module = local / "workq" / "versioning.py"
        label = f"{BASE}+{first[:7]}"
        versioning.clear_cache()
        self.assertFalse(versioning.behind_main(label, module))

        second = commit_file(remote, "main", "workq/x.py", "two\n")
        git(local, "fetch", "--quiet", "origin")
        versioning.clear_cache()
        self.assertTrue(versioning.behind_main(f"{BASE}+{first[:7]}", module))
        versioning.clear_cache()
        self.assertFalse(versioning.behind_main(f"{BASE}+{second[:7]}", module))

        commit_file(remote, "main", "docs/note", "not workq code\n")
        git(local, "fetch", "--quiet", "origin")
        versioning.clear_cache()
        self.assertFalse(versioning.behind_main(f"{BASE}+{second[:7]}", module))
        versioning.clear_cache()
        self.assertFalse(versioning.behind_main(f"{BASE}+deadbee", module))
        versioning.clear_cache()
        self.assertFalse(versioning.behind_main(f"{BASE}+unknown", module))


class VersionDisplayTest(test_showing.ShowingTest):
    def test_status_and_show_print_version_behind_main_and_not_reported(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        one = self.hold("One.")
        one = self.write(one, worker_version=f"{BASE}+abcdef1",
                         version_attempt=one.attempt)
        two = self.hold("Two.")

        def behind(label, *args, **kwargs):
            return label == f"{BASE}+abcdef1"

        with mock.patch.object(versioning, "behind_main", side_effect=behind):
            code, out, err = self.workq("status")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"worker: bob ({one.attempt})", out)
        self.assertIn(f"workq version: {BASE}+abcdef1 (behind main)", out)
        self.assertIn(f"worker: bob ({two.attempt})", out)
        self.assertIn("workq version: not reported", out)
        with mock.patch.object(versioning, "behind_main", side_effect=behind):
            data = json.loads(self.workq("status", "--json")[1])
        claims = {entry["task"]: entry["claim"] for entry in data["tasks"]}
        self.assertEqual((claims[one.task]["worker_version"], claims[one.task]["version"],
                          claims[one.task]["behind_main"]),
                         (f"{BASE}+abcdef1", f"{BASE}+abcdef1", True))
        self.assertEqual((claims[two.task]["worker_version"], claims[two.task]["version"],
                          claims[two.task]["behind_main"]),
                         (None, None, None))
        with mock.patch.object(versioning, "behind_main", side_effect=behind):
            code, table, err = self.workq("status", "--table")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"bob {BASE}+abcdef1 (behind main)", table)
        self.assertIn("bob not reported", table)

        with mock.patch.object(versioning, "behind_main", side_effect=behind):
            code, out, err = self.workq("show", one.task)
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"by bob {BASE}+abcdef1 (behind main)", out)
        with mock.patch.object(versioning, "behind_main", side_effect=behind):
            code, out, err = self.workq("show", two.task)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("by bob not reported", out)
        with mock.patch.object(versioning, "behind_main", side_effect=behind):
            data = json.loads(self.workq("show", one.task, "--json")[1])
        attempt = data["attempts"][-1]
        self.assertEqual((attempt["worker_version"], attempt["version"],
                          attempt["behind_main"]),
                         (f"{BASE}+abcdef1", f"{BASE}+abcdef1", True))

    def test_a_version_of_another_attempt_counts_as_unknown(self):
        self.tasks("- [ ] One.")
        claim = self.hold("One.")
        claim = self.write(claim, worker_version=f"{BASE}+abcdef1",
                           version_attempt="at-00000000")
        with mock.patch.object(versioning, "behind_main", side_effect=AssertionError):
            code, out, err = self.workq("status")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"workq version: {BASE}+unknown", out)
        self.assertNotIn(f"{BASE}+abcdef1", out)
        data = json.loads(self.workq("status", "--json")[1])
        stored = data["tasks"][0]["claim"]
        self.assertEqual((stored["worker_version"], stored["version"],
                          stored["behind_main"]),
                         (f"{BASE}+abcdef1", f"{BASE}+unknown", None))
        with mock.patch.object(versioning, "behind_main", side_effect=AssertionError):
            code, out, err = self.workq("show", claim.task)
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"by bob {BASE}+unknown", out)
        self.assertNotIn(f"{BASE}+abcdef1", out)


class ShowingVersionTest(test_showing.ShowingTest):
    def test_show_lists_leave_out_versions_but_json_and_one_task_keep_them(self):
        claim = self.submit("One.", 1)
        claim = self.write(claim, worker_version=f"{BASE}+abcdef1",
                           version_attempt=claim.attempt)
        self.pulls((1, claim.branch, "merged", 9))
        self.tasks(f"- [x] One. <!-- workq:{claim.task} -->")
        with mock.patch.object(versioning, "behind_main", return_value=True):
            code, out, err = self.workq("show")
            self.assertEqual((code, err), (0, ""))
            self.assertNotIn(f"{BASE}+abcdef1", out)
            self.assertNotIn("not reported", out)
            code, table, err = self.workq("show", "--table")
            self.assertEqual((code, err), (0, ""))
            self.assertNotIn(f"{BASE}+abcdef1", table)
            self.assertNotIn("not reported", table)
            code, out, err = self.workq("show", claim.task)
            self.assertEqual((code, err), (0, ""))
            self.assertIn(f"PR 1, 2026-01-09, bob {BASE}+abcdef1", out)
            self.assertNotIn("behind main", out)
            data = json.loads(self.workq("show", "--json")[1])
            self.assertEqual((data["tasks"][0]["version"], data["tasks"][0]["behind_main"]),
                             (f"{BASE}+abcdef1", None))
            data = json.loads(self.workq("show", claim.task, "--json")[1])
            attempt = data["attempts"][-1]
            self.assertEqual((attempt["version"], attempt["behind_main"]),
                             (f"{BASE}+abcdef1", None))


class VersionValidationTest(test_showing.ShowingTest):
    def test_only_claimed_claims_show_behind_main(self):
        self.tasks("- [ ] One.")
        claim = self.hold("One.")
        claim = self.write(claim, state="submitted", pr=1,
                           worker_version=f"{BASE}+abcdef1",
                           version_attempt=claim.attempt)
        with mock.patch.object(versioning, "behind_main", return_value=True):
            code, out, err = self.workq("status")
            self.assertEqual((code, err), (0, ""))
            self.assertNotIn("behind main", out)
            code, table, err = self.workq("status", "--table")
            self.assertEqual((code, err), (0, ""))
            self.assertIn(f"{BASE}+abcdef1", table)
            self.assertNotIn("behind main", table)
            data = json.loads(self.workq("status", "--json")[1])
            stored = data["tasks"][0]["claim"]
            self.assertEqual((stored["version"], stored["behind_main"]),
                             (f"{BASE}+abcdef1", None))
            code, out, err = self.workq("show", claim.task)
            self.assertEqual((code, err), (0, ""))
            self.assertIn(f"by bob {BASE}+abcdef1", out)
            self.assertNotIn("behind main", out)
            data = json.loads(self.workq("show", claim.task, "--json")[1])
            self.assertEqual((data["attempts"][-1]["version"],
                              data["attempts"][-1]["behind_main"]),
                             (f"{BASE}+abcdef1", None))

    def test_text_that_is_not_a_version_is_treated_as_unknown(self):
        self.tasks("- [ ] One.")
        claim = self.hold("One.")
        bad = f"{BASE}+abcdef1\nINJECTED"
        claim = self.write(claim, worker_version=bad, version_attempt=claim.attempt)
        with mock.patch.object(versioning, "behind_main", side_effect=AssertionError):
            code, out, err = self.workq("status")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"workq version: {BASE}+unknown", out)
        self.assertNotIn("INJECTED", out)
        self.assertEqual(sum("worker:" in line for line in out.splitlines()), 1)
        with mock.patch.object(versioning, "behind_main", side_effect=AssertionError):
            code, out, err = self.workq("status", "--json")
        self.assertEqual(code, 0, err)
        stored = json.loads(out)["tasks"][0]["claim"]
        self.assertEqual((stored["worker_version"], stored["version"],
                          stored["behind_main"]),
                         (bad, f"{BASE}+unknown", None))
        escape = f"{BASE}+abcdef1\x1b[31mred"
        self.write(claim, worker_version=escape, version_attempt=claim.attempt)
        with mock.patch.object(versioning, "behind_main", side_effect=AssertionError):
            code, out, err = self.workq("show", claim.task)
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"by bob {BASE}+unknown", out)
        self.assertNotIn("\x1b", out)

    def test_help_explains_version(self):
        result = subprocess.run([sys.executable, "-m", "workq", "--help"],
                                cwd=Path(__file__).resolve().parent.parent,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertIn("show workq's version and commit", " ".join(result.stdout.split()))


class CommandVersionTest(test_choosing.ChoosingTest):
    def test_claim_renew_pause_write_version_and_maintainer_does_not(self):
        self.tasks("- [ ] One.")
        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+abc1234"):
            code, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((code, err), (0, ""))
        claim = json.loads(out)
        self.assertEqual((claim["worker_version"], claim["version_attempt"]),
                         (f"{BASE}+abc1234", claim["attempt"]))

        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+def5678"):
            code, out, err = self.workq("renew", claim["task"], "--attempt", claim["attempt"])
        self.assertEqual((code, err), (0, ""))
        record = json.loads(out)
        self.assertEqual((record["worker_version"], record["version_attempt"]),
                         (f"{BASE}+def5678", claim["attempt"]))

        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+999aaaa"):
            code, out, err = self.workq("pause", claim["task"], "--attempt", claim["attempt"],
                                        "--reason", "Stuck.")
        self.assertEqual((code, err), (0, ""))
        record = json.loads(out)
        self.assertEqual((record["state"], record["worker_version"], record["version_attempt"]),
                         ("paused", f"{BASE}+999aaaa", claim["attempt"]))

        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+bbbbbbb"):
            code, out, err = self.workq("release", claim["task"], "--maintainer",
                                        "--reason", "Try again.")
        self.assertEqual((code, err), (0, ""))
        record = json.loads(out)
        self.assertEqual((record["state"], record["worker_version"], record["version_attempt"]),
                         ("released", f"{BASE}+999aaaa", claim["attempt"]))

    def test_worker_release_writes_the_version(self):
        self.tasks("- [ ] One.")
        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+1111111"):
            code, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual(code, 0, err)
        claim = json.loads(out)
        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+2222222"):
            code, out, err = self.workq("release", claim["task"], "--attempt",
                                        claim["attempt"], "--reason", "Blocked.")
        self.assertEqual(code, 0, err)
        record = json.loads(out)
        self.assertEqual((record["state"], record["reason"], record["worker_version"],
                          record["version_attempt"]),
                         ("released", "Blocked.", f"{BASE}+2222222", claim["attempt"]))

    def test_a_worker_claim_renewal_and_maintainer_pause_use_the_right_version(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+1111111"):
            code, out, err = self.workq("claim", "One.", "--worker", "alice")
        self.assertEqual(code, 0, err)
        claim = json.loads(out)
        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+2222222"):
            code, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual(code, 0, err)
        renewed = json.loads(out)
        self.assertEqual((renewed["attempt"], renewed["worker_version"]),
                         (claim["attempt"], f"{BASE}+2222222"))
        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+3333333"):
            code, out, err = self.workq("claim", "Two.", "--worker", "bob")
        self.assertEqual(code, 0, err)
        bob = json.loads(out)
        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+4444444"):
            code, out, err = self.workq("pause", bob["task"], "--maintainer", "--reason", "Wait.")
        self.assertEqual(code, 0, err)
        record = json.loads(out)
        self.assertEqual((record["state"], record["worker_version"], record["version_attempt"]),
                         ("paused", f"{BASE}+3333333", bob["attempt"]))
        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+5555555"):
            code, out, err = self.workq("release", bob["task"], "--maintainer", "--reason", "Go.")
        self.assertEqual(code, 0, err)
        record = json.loads(out)
        self.assertEqual((record["state"], record["worker_version"], record["version_attempt"]),
                         ("released", f"{BASE}+3333333", bob["attempt"]))


class SubmitVersionTest(test_submitting.SubmittingTest):
    def test_submit_writes_the_worker_version(self):
        self.claim = self.start()
        with mock.patch.object(versioning, "current_version",
                               return_value=f"{BASE}+feed123"):
            code, out, err = self.submit()
        self.assertEqual((code, err), (0, ""))
        record = json.loads(out)
        self.assertEqual((record["worker_version"], record["version_attempt"]),
                         (f"{BASE}+feed123", self.claim.attempt))


if __name__ == "__main__":
    unittest.main()
