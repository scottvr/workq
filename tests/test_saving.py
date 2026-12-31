"""`workq save`: save work in progress on an attempt's own branch."""
import json
import subprocess
from datetime import datetime, timedelta, timezone

from tests import test_choosing
from tests.repos import git

TEXT = "Save work in progress."


class SavingTest(test_choosing.ChoosingTest):
    def start(self, *, now=None, text=TEXT):
        base = self.tasks(f"- [ ] {text}")
        claim = self.hold(text, target="trunk", base=base, now=now)
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        git(self.repo, "checkout", "--quiet", "-b", claim.branch, base)
        return claim

    def save(self, message="Work in progress"):
        return self.workq("save", "-m", message)

    def record(self, claim):
        return self.queue.load().claims[claim.task]

    def remote_tip(self, branch):
        result = subprocess.run(
            ["git", "-C", str(self.remote), "rev-parse", "--quiet", "--verify",
             f"refs/heads/{branch}"], capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else None

    def head(self):
        return git(self.repo, "rev-parse", "HEAD")

    def commits(self, claim):
        return git(self.repo, "log", "--format=%s", f"{claim.base}..").splitlines()

    def install_refusing_hook(self):
        hook = self.remote / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(
            "#!/bin/sh\n"
            "[ ! -e ../refuse-push ] || { echo 'push refused for test' >&2; exit 1; }\n",
            newline="\n")
        hook.chmod(0o755)

    def test_save_commits_new_and_changed_files_and_pushes_them(self):
        claim = self.start()
        (self.repo / "notes.txt").write_text("first\n", newline="\n")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "new.py").write_text("value = 1\n", newline="\n")
        code, out, err = self.save("Write the first part")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), json.loads(self.record(claim).to_json()))
        self.assertEqual(self.remote_tip(claim.branch), self.head())
        self.assertEqual(self.commits(claim), ["Write the first part"])
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_a_secret_is_refused_and_named_without_committing(self):
        claim = self.start()
        before = self.head()
        (self.repo / ".env").write_text("API_KEY=do-not-commit\n", newline="\n")
        code, out, err = self.save()
        self.assertEqual((code, out), (1, ""))
        self.assertIn(".env", err)
        self.assertIn("secret", err)
        self.assertIn("remove", err)
        self.assertIn("gitignore", err)
        self.assertEqual(self.head(), before)
        self.assertIsNone(self.remote_tip(claim.branch))
        self.assertEqual(self.record(claim), claim)

    def test_env_example_is_allowed_and_private_key_content_is_refused(self):
        claim = self.start()
        (self.repo / ".env.example").write_text("API_KEY=replace-me\n", newline="\n")
        self.assertEqual(self.save()[0], 0)
        self.assertEqual(self.remote_tip(claim.branch), self.head())
        self.assertIn(".env.example", git(self.repo, "ls-tree", "-r", "--name-only", "HEAD"))

        (self.repo / "notes.txt").write_text(
            "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n", newline="\n")
        before = self.head()
        code, out, err = self.save()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("notes.txt", err)
        self.assertEqual(self.head(), before)

    def test_a_secret_file_by_name_is_refused(self):
        self.start()
        (self.repo / "keys").mkdir()
        (self.repo / "keys" / "server.key").write_text("not even a real key\n", newline="\n")
        code, _, err = self.save()
        self.assertEqual(code, 1)
        self.assertIn("keys/server.key", err)

    def test_an_ignored_secret_is_neither_committed_nor_refused(self):
        claim = self.start()
        (self.repo / ".gitignore").write_text(".env\n", newline="\n")
        (self.repo / ".env").write_text("API_KEY=ignored\n", newline="\n")
        (self.repo / "notes.txt").write_text("safe\n", newline="\n")
        self.assertEqual(self.save()[0], 0)
        names = git(self.repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
        self.assertIn("notes.txt", names)
        self.assertNotIn(".env", names)
        self.assertEqual(self.remote_tip(claim.branch), self.head())

    def test_a_lost_claim_pushes_nothing_and_leaves_the_record_alone(self):
        claim = self.start()
        self.write(claim, state="released", reason="Not now.")
        (self.repo / "notes.txt").write_text("work\n", newline="\n")
        before_head = self.head()
        before_queue = self.tip()
        before_record = self.record(claim)
        code, out, err = self.save()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no longer", err)
        self.assertIn("nothing was pushed", err)
        self.assertEqual(self.head(), before_head)
        self.assertEqual(self.tip(), before_queue)
        self.assertEqual(self.record(claim), before_record)
        self.assertIsNone(self.remote_tip(claim.branch))
        self.assertIn("notes.txt", git(self.repo, "status", "--porcelain"))

    def test_save_only_works_on_an_attempt_branch(self):
        self.start()
        git(self.repo, "checkout", "--quiet", "trunk")
        (self.repo / "notes.txt").write_text("work\n", newline="\n")
        before = self.head()
        code, out, err = self.save()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("attempt's branch", err)
        self.assertEqual(self.head(), before)

    def test_a_failed_push_keeps_the_commit_and_running_again_finishes(self):
        near_end = datetime.now(timezone.utc) - timedelta(minutes=40)
        claim = self.start(now=near_end)
        old_expiry = self.record(claim).expires_at
        self.install_refusing_hook()
        (self.root / "refuse-push").write_text("no\n")
        (self.repo / "notes.txt").write_text("saved\n", newline="\n")
        code, out, err = self.save("First attempt")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("push refused for test", err)
        local = self.head()
        self.assertNotEqual(local, claim.base)
        self.assertEqual(self.commits(claim), ["First attempt"])
        self.assertIsNone(self.remote_tip(claim.branch))
        self.assertEqual(self.record(claim).expires_at, old_expiry)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

        (self.root / "refuse-push").unlink()
        code, out, err = self.save("Second attempt")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.remote_tip(claim.branch), local)
        self.assertEqual(self.commits(claim), ["First attempt"])
        self.assertGreater(self.record(claim).expires_at, old_expiry)
        self.assertEqual(json.loads(out), json.loads(self.record(claim).to_json()))

    def test_nothing_new_still_pushes_earlier_commits_and_renews_if_due(self):
        claim = self.start(now=datetime.now(timezone.utc) - timedelta(minutes=40))
        old_expiry = self.record(claim).expires_at
        (self.repo / "notes.txt").write_text("earlier\n", newline="\n")
        git(self.repo, "add", "notes.txt")
        git(self.repo, "commit", "--quiet", "-m", "Earlier work")
        code, out, err = self.save("Unused message")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.remote_tip(claim.branch), self.head())
        self.assertEqual(self.commits(claim), ["Earlier work"])
        self.assertGreater(self.record(claim).expires_at, old_expiry)

    def test_a_claim_with_more_than_half_its_lease_left_is_not_renewed(self):
        claim = self.start()
        old_expiry = self.record(claim).expires_at
        (self.repo / "notes.txt").write_text("work\n", newline="\n")
        self.assertEqual(self.save()[0], 0)
        self.assertEqual(self.record(claim).expires_at, old_expiry)
