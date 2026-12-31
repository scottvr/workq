"""`workq start`: claim or resume a task, and give it a checkout under `.workers/`."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from tests import test_choosing
from tests.repos import clone as make_clone
from tests.repos import git


def link_folder(link, target):
    """Make `link` lead to the folder `target`. On Windows, a junction needs no privilege."""
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True,
                       stdout=subprocess.DEVNULL)
    else:
        os.symlink(target, link, target_is_directory=True)


class StartTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        self.tasks("- [ ] One.")

    def start(self, *args, worker="alice"):
        return self.workq("start", "--worker", worker, *args)

    def started(self, *args):
        """Start, check that it worked, and return the folder and the claim record."""
        code, out, err = self.start(*args)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(out.splitlines()), 1, out)
        folder = Path(out.strip())
        record = self.claims()
        self.assertEqual(len(record), 1)
        self.assertIn(record[0].attempt, err)
        return folder, record[0]

    def claims(self):
        return list(self.queue.load().claims.values())

    def assert_at(self, folder, path):
        self.assertTrue(os.path.samefile(folder, path), f"{folder} is not {path}")

    def commit(self, folder, name):
        (folder / name).write_text("work\n", newline="\n")
        git(folder, "add", name)
        git(folder, "commit", "--quiet", "-m", name)
        return git(folder, "rev-parse", "HEAD")

    def forget(self, folder, claim):
        """Lose the checkout and its branch, as on another machine."""
        git(self.repo, "worktree", "remove", "--force", str(folder))
        git(self.repo, "branch", "--quiet", "-D", claim.branch)

    def test_it_claims_and_makes_a_checkout_at_the_claimed_base(self):
        folder, claim = self.started()
        self.assert_at(folder, self.repo / ".workers" / "alice" / "attempts" / claim.attempt)
        self.assertEqual(claim.worker, "alice")
        self.assertEqual(git(folder, "symbolic-ref", "--short", "HEAD"), claim.branch)
        self.assertEqual(git(folder, "rev-parse", "HEAD"), claim.base)

    def test_from_the_workers_clone_nothing_is_nested_in_it(self):
        project = self.root / "project"
        clone = project / ".workers" / "alice" / "repo"
        clone.parent.mkdir(parents=True)
        make_clone(self.remote, clone)  # with a Git identity, which GitHub's runners lack
        self.repo = clone
        folder, claim = self.started()
        expected = project / ".workers" / "alice" / "attempts" / claim.attempt
        self.assert_at(folder, expected)
        self.repo = folder  # and from the checkout itself
        again, _ = self.started()
        self.assert_at(again, expected)

    def test_run_again_it_finds_the_checkout_and_changes_nothing(self):
        folder, claim = self.started()
        (folder / "new.txt").write_text("new\n", newline="\n")
        (folder / "TASKS.md").write_text("edited\n", newline="\n")
        git(folder, "add", "TASKS.md")
        before = git(folder, "status", "--porcelain"), git(folder, "rev-parse", "HEAD")
        again, held = self.started()
        self.assert_at(again, folder)
        self.assertEqual(held.attempt, claim.attempt)
        self.assertEqual((git(folder, "status", "--porcelain"), git(folder, "rev-parse", "HEAD")),
                         before)
        self.assertEqual((folder / "new.txt").read_text(), "new\n")

    def test_saved_work_is_checked_out_where_there_is_no_checkout(self):
        folder, claim = self.started()
        saved = self.commit(folder, "saved.txt")
        git(folder, "push", "--quiet", "origin", claim.branch)
        self.forget(folder, claim)
        again, _ = self.started()
        self.assertEqual(git(again, "rev-parse", "HEAD"), saved)
        self.assertEqual(git(again, "symbolic-ref", "--short", "HEAD"), claim.branch)

    def test_an_older_branch_here_is_moved_up_to_the_saved_work(self):
        folder, claim = self.started()
        saved = self.commit(folder, "saved.txt")
        git(folder, "push", "--quiet", "origin", claim.branch)
        git(self.repo, "worktree", "remove", str(folder))
        git(self.repo, "branch", "--quiet", "-f", claim.branch, claim.base)
        again, _ = self.started()
        self.assertEqual(git(again, "rev-parse", "HEAD"), saved)

    def test_work_that_was_not_pushed_is_kept(self):
        folder, claim = self.started()
        self.commit(folder, "saved.txt")
        git(folder, "push", "--quiet", "origin", claim.branch)
        local = self.commit(folder, "local.txt")
        git(self.repo, "worktree", "remove", str(folder))
        again, _ = self.started()
        self.assertEqual(git(again, "rev-parse", "HEAD"), local)

    def test_without_a_checkout_the_claim_stays_and_running_again_carries_on(self):
        attempts = self.repo / ".workers" / "alice" / "attempts"
        attempts.parent.mkdir(parents=True)
        attempts.write_text("in the way\n")
        code, out, err = self.start()
        self.assertEqual((code, out), (1, ""), err)
        claim, = self.claims()
        self.assertEqual(claim.state, "claimed")
        self.assertIn(f"the claim on {claim.task} stays", err)
        self.assertIn("run the same command again", err)
        attempts.unlink()
        folder, again = self.started()
        self.assertEqual(again.attempt, claim.attempt)
        self.assertTrue(folder.is_dir())

    def test_a_folder_that_belongs_to_other_work_is_refused(self):
        folder, claim = self.started()
        git(folder, "switch", "--quiet", "-c", "workq/wq-00000000/at-00000000")
        (folder / "mine.txt").write_text("mine\n")
        code, out, err = self.start()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("belongs to other work", err)
        self.assertEqual(git(folder, "symbolic-ref", "--short", "HEAD"),
                         "workq/wq-00000000/at-00000000")
        self.assertTrue((folder / "mine.txt").exists())

    def test_a_folder_that_is_not_a_checkout_is_left_alone(self):
        folder, claim = self.started()
        self.forget(folder, claim)
        folder.mkdir()
        (folder / "keep.txt").write_text("keep\n")
        code, _, err = self.start()
        self.assertEqual(code, 1)
        self.assertIn("is not a Git checkout", err)
        self.assertEqual([path.name for path in folder.iterdir()], ["keep.txt"])

    def test_a_worker_id_that_leaves_the_folder_is_refused_before_claiming(self):
        for worker in ("..", ".", "a/b", "../up", "a\\b", "c:d", "dot."):
            with self.subTest(worker=worker):
                code, out, err = self.start(worker=worker)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("cannot be the name of a folder", err)
        self.assertEqual(self.claims(), [])

    def test_a_link_that_leads_out_of_workers_is_refused_before_claiming(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.repo / ".workers").mkdir()
        link_folder(self.repo / ".workers" / "alice", outside)
        code, out, err = self.start()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("outside", err)
        self.assertEqual((self.claims(), list(outside.iterdir())), ([], []))

    def test_it_claims_by_the_same_rules_as_claim(self):
        folder, claim = self.started()
        code, out, err = self.start("Another.")
        self.assertEqual((code, out), (3, ""), err)
        code, out, err = self.start(worker="carol")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("nothing to claim", err)
        self.assertFalse((self.repo / ".workers" / "carol").exists())
        code, out, _ = self.workq("claim", "--worker", "alice")
        self.assertEqual((code, json.loads(out)["attempt"]), (0, claim.attempt))


if __name__ == "__main__":
    unittest.main()
