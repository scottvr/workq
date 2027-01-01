"""`workq start`: claim or resume a task, and give it a checkout under `.workers/`."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests import test_choosing
from tests.repos import clone as make_clone
from tests.repos import git
from workq import cli
from workq import choosing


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

    def test_the_folder_is_printed_exactly_as_it_is(self):
        # A zero width space and a no-break space, which messages write out.
        self.repo = self.repo.rename(self.root / "a\u200bclone\u00a0here")
        code, out, err = self.start()
        self.assertEqual(code, 0, err)
        folder = out.removesuffix("\n")
        self.assertIn("a\u200bclone\u00a0here", folder)
        self.assertTrue(os.path.isdir(folder), folder)
        # An output that cannot encode the name gets the bytes that the system knows it by.
        raw = io.BytesIO()
        with (contextlib.chdir(self.repo), contextlib.redirect_stderr(io.StringIO()),
              contextlib.redirect_stdout(io.TextIOWrapper(raw, encoding="ascii")) as output):
            self.assertEqual(cli.main(["start", "--worker", "alice"]), 0)
            output.flush()
        self.assertEqual(raw.getvalue(), os.fsencode(folder) + b"\n")
        # What is written for a person still has such characters written out.
        (Path(folder) / ".git").unlink()
        code, out, err = self.start()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("a\\u200bclone", err)
        self.assertNotIn("\u200b", err)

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
        for worker in ("..", ".", "a/b", "../up", "a\\b", "c:d", "dot.", "x\ny", "x\ty", "x\x1by"):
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

    def test_a_checkout_deleted_by_hand_is_made_again(self):
        folder, claim = self.started()
        saved = self.commit(folder, "local.txt")
        other = self.root / "other"
        git(self.repo, "worktree", "add", "--quiet", "-b", "other", str(other), claim.base)
        shutil.rmtree(other)  # as on a disk that is not mounted
        for left_empty in (False, True):
            with self.subTest(left_empty=left_empty):
                shutil.rmtree(folder)
                if left_empty:
                    folder.mkdir()
                again, _ = self.started()
                self.assertEqual(git(again, "rev-parse", "HEAD"), saved)
        self.assertIn("branch refs/heads/other", git(self.repo, "worktree", "list", "--porcelain"))

    def test_a_branch_is_not_checked_out_twice(self):
        folder, claim = self.started()
        git(self.repo, "worktree", "move", str(folder), str(self.root / "elsewhere"))
        code, out, err = self.start()
        self.assertEqual((code, out), (1, ""), err)
        self.assertIn(f"the claim on {claim.task} stays", err)
        self.assertFalse(folder.exists())

    def test_ctrl_c_while_the_orders_are_printed_prints_the_record_once(self):
        with mock.patch("workq.commands.claim.show_orders", side_effect=KeyboardInterrupt):
            code, out, err = self.workq("claim", "--worker", "alice")
            self.assertEqual((code, json.loads(out)["worker"]), (130, "alice"), err)
            code, out, err = self.start()
        self.assertEqual((code, out), (130, ""))
        self.assertIn("stays; run the same command again", err)

    def test_ctrl_c_just_after_claiming_leaves_standard_output_empty(self):
        claim_task = choosing.claim_task

        def stop_after(*args, **kwargs):
            claim_task(*args, **kwargs)
            raise KeyboardInterrupt

        with mock.patch("workq.choosing.claim_task", stop_after):
            code, out, err = self.start()
        self.assertEqual((code, out), (130, ""))
        claim, = self.claims()
        self.assertIn(claim.attempt, err)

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
