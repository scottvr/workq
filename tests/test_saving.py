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

        marker = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        (self.repo / "notes.txt").write_text(marker + "\nabc\n", newline="\n")
        before = self.head()
        code, out, err = self.save()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("notes.txt", err)
        self.assertEqual(self.head(), before)

    def test_a_secret_file_by_name_is_refused(self):
        self.start()
        (self.repo / "keys").mkdir()
        (self.repo / "keys" / "id_rsa").write_text("private key file\n", newline="\n")
        code, _, err = self.save()
        self.assertEqual(code, 1)
        self.assertIn("keys/id_rsa", err)

    def test_harmless_pem_key_npmrc_and_css_are_allowed(self):
        claim = self.start()
        (self.repo / "cert.pem").write_text(
            "-----BEGIN CERTIFICATE-----\nnot private\n-----END CERTIFICATE-----\n",
            newline="\n")
        (self.repo / "talk.key").write_bytes(b"\x00\x01Keynote binary\n")
        (self.repo / ".npmrc").write_text("engine-strict=true\n", newline="\n")
        (self.repo / "style.css").write_text(
            ".sk-folding-cube-animation-delay { animation-delay: 0s; }\n", newline="\n")
        code, _, err = self.save()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.remote_tip(claim.branch), self.head())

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


    def test_unresolved_merge_conflicts_are_refused(self):
        claim = self.start()
        (self.repo / "a.txt").write_text("ours\n", newline="\n")
        git(self.repo, "add", "a.txt")
        git(self.repo, "commit", "--quiet", "-m", "Ours")
        git(self.repo, "branch", "other", claim.base)
        git(self.repo, "checkout", "--quiet", "other")
        (self.repo / "a.txt").write_text("theirs\n", newline="\n")
        git(self.repo, "add", "a.txt")
        git(self.repo, "commit", "--quiet", "-m", "Theirs")
        git(self.repo, "checkout", "--quiet", claim.branch)
        merge = subprocess.run(
            ["git", "-C", str(self.repo), "merge", "--no-ff", "other"],
            capture_output=True, text=True)
        self.assertNotEqual(merge.returncode, 0)
        before = self.head()
        code, out, err = self.save()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("a.txt", err)
        self.assertIn("resolve", err)
        self.assertEqual(self.head(), before)
        self.assertIsNone(self.remote_tip(claim.branch))
        self.assertRegex(git(self.repo, "status", "--porcelain"), r"(?m)^(UU|AA) a\.txt$")

    def test_a_tracked_file_with_existing_private_key_text_can_be_edited(self):
        claim = self.start()
        marker = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        path = self.repo / "notes.txt"
        path.write_text(marker + "\n", newline="\n")
        git(self.repo, "add", "notes.txt")
        git(self.repo, "commit", "--quiet", "-m", "Existing key text")
        git(self.repo, "push", "--quiet", "origin", f"HEAD:refs/heads/{claim.branch}")
        path.write_text(marker + "\nsecond line\n", newline="\n")
        code, _, err = self.save("Edit notes")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.remote_tip(claim.branch), self.head())
        self.assertEqual(self.commits(claim), ["Edit notes", "Existing key text"])

    def test_a_hand_committed_secret_is_not_pushed_even_if_deleted_later(self):
        claim = self.start()
        (self.repo / ".env").write_text("API_KEY=secret\n", newline="\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "--quiet", "-m", "Add secret")
        (self.repo / ".env").unlink()
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "--quiet", "-m", "Remove secret")
        before = self.head()
        code, out, err = self.save()
        self.assertEqual((code, out), (1, ""))
        self.assertIn(".env", err)
        self.assertIn("taken out", err)
        self.assertEqual(self.head(), before)
        self.assertIsNone(self.remote_tip(claim.branch))
        self.assertEqual(self.record(claim), claim)

    def test_a_submitted_task_says_review_changes_use_git(self):
        claim = self.start()
        self.write(claim, state="submitted", pr=12)
        (self.repo / "notes.txt").write_text("review change\n", newline="\n")
        before = self.head()
        before_record = self.record(claim)
        code, out, err = self.save()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("submitted", err)
        self.assertIn("Git", err)
        self.assertIn("BOOTSTRAP.md", err)
        self.assertNotIn("no longer", err)
        self.assertEqual(self.head(), before)
        self.assertIsNone(self.remote_tip(claim.branch))
        self.assertEqual(self.record(claim), before_record)


    def test_a_committed_merge_from_target_with_key_text_is_allowed(self):
        claim = self.start()
        marker = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        self.push("trunk", "docs.txt", marker + "\n")
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        merge = subprocess.run(
            ["git", "-C", str(self.repo), "merge", "--no-ff", "--no-edit", "origin/trunk"],
            capture_output=True, text=True)
        self.assertEqual(merge.returncode, 0, merge.stderr)
        code, _, err = self.save("Merge target")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.remote_tip(claim.branch), self.head())
        self.assertEqual(len(git(self.repo, "rev-list", "--parents", "-n", "1", "HEAD").split()), 3)

    def test_a_resolved_conflict_with_targets_key_text_is_allowed(self):
        claim = self.start()
        (self.repo / "docs.txt").write_text("ours\n", newline="\n")
        git(self.repo, "add", "docs.txt")
        git(self.repo, "commit", "--quiet", "-m", "Ours docs")
        marker = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        self.push("trunk", "docs.txt", marker + "\n")
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        merge = subprocess.run(
            ["git", "-C", str(self.repo), "merge", "--no-ff", "--no-edit", "origin/trunk"],
            capture_output=True, text=True)
        self.assertNotEqual(merge.returncode, 0)
        (self.repo / "docs.txt").write_text(marker + "\n", newline="\n")
        git(self.repo, "add", "docs.txt")
        code, _, err = self.save("Finish merge")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.remote_tip(claim.branch), self.head())
        self.assertEqual(len(git(self.repo, "rev-list", "--parents", "-n", "1", "HEAD").split()), 3)

    def test_an_uncommitted_merge_from_target_with_key_text_is_allowed(self):
        claim = self.start()
        marker = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        self.push("trunk", "docs.txt", marker + "\n")
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        merge = subprocess.run(
            ["git", "-C", str(self.repo), "merge", "--no-ff", "--no-commit", "origin/trunk"],
            capture_output=True, text=True)
        self.assertEqual(merge.returncode, 0, merge.stderr)
        code, _, err = self.save("Finish merge")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.remote_tip(claim.branch), self.head())

    def test_a_secret_added_while_resolving_a_conflict_is_refused(self):
        claim = self.start()
        (self.repo / "docs.txt").write_text("ours\n", newline="\n")
        git(self.repo, "add", "docs.txt")
        git(self.repo, "commit", "--quiet", "-m", "Ours docs")
        marker = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        self.push("trunk", "docs.txt", marker + "\n")
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        merge = subprocess.run(
            ["git", "-C", str(self.repo), "merge", "--no-ff", "--no-edit", "origin/trunk"],
            capture_output=True, text=True)
        self.assertNotEqual(merge.returncode, 0)
        (self.repo / "docs.txt").write_text(
            marker + "\n" + "AKIA" + "A" * 16 + "\n", newline="\n")
        git(self.repo, "add", "docs.txt")
        before = self.head()
        code, out, err = self.save()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("docs.txt", err)
        self.assertIn("secret", err)
        self.assertEqual(self.head(), before)
        self.assertIsNone(self.remote_tip(claim.branch))

    def test_a_secret_added_in_a_committed_merge_is_refused(self):
        claim = self.start()
        (self.repo / "docs.txt").write_text("ours\n", newline="\n")
        git(self.repo, "add", "docs.txt")
        git(self.repo, "commit", "--quiet", "-m", "Ours docs")
        marker = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        self.push("trunk", "docs.txt", marker + "\n")
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        merge = subprocess.run(
            ["git", "-C", str(self.repo), "merge", "--no-ff", "--no-edit", "origin/trunk"],
            capture_output=True, text=True)
        self.assertNotEqual(merge.returncode, 0)
        (self.repo / "docs.txt").write_text(
            marker + "\n" + "AKIA" + "A" * 16 + "\n", newline="\n")
        git(self.repo, "add", "docs.txt")
        git(self.repo, "commit", "--quiet", "--no-edit")
        before = self.head()
        code, out, err = self.save()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("docs.txt", err)
        self.assertIn("taken out", err)
        self.assertEqual(self.head(), before)
        self.assertIsNone(self.remote_tip(claim.branch))

    def test_a_claim_with_more_than_half_its_lease_left_is_not_renewed(self):
        claim = self.start()
        old_expiry = self.record(claim).expires_at
        (self.repo / "notes.txt").write_text("work\n", newline="\n")
        self.assertEqual(self.save()[0], 0)
        self.assertEqual(self.record(claim).expires_at, old_expiry)
