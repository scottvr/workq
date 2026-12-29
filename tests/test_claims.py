import json
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from workq import claims
from workq.claims import (MAINTAINER, Claim, ClaimsError, GitError, LostRace, NotAvailable,
                          NotOwner, Queue)

BASE = "0123456789abcdef0123456789abcdef01234567"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=2)
HEADING = ["Parser", "Line endings"]
TEXT = "Accept CRLF input. Caf\u00e9 fixtures should match."


def git(directory, *args):
    result = subprocess.run(["git", "-C", str(directory), *args], check=True,
                            capture_output=True, text=True)
    return result.stdout.strip()


class ClaimsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.remote = self.root / "remote.git"
        subprocess.run(["git", "init", "--quiet", "--bare", str(self.remote)], check=True)
        self.alice_repo = self.clone("alice")
        git(self.alice_repo, "commit", "--quiet", "--allow-empty", "-m", "Start work queue")
        git(self.alice_repo, "push", "--quiet", "origin", "HEAD:refs/heads/work-queue")
        self.alice = Queue(self.alice_repo)
        self.bob = Queue(self.clone("bob"))

    def clone(self, name):
        path = self.root / name
        subprocess.run(["git", "clone", "--quiet", str(self.remote), str(path)], check=True,
                       capture_output=True)
        git(path, "config", "user.name", name)
        git(path, "config", "user.email", f"{name}@example.invalid")
        return path

    def tip(self):
        return git(self.remote, "rev-parse", "refs/heads/work-queue")

    def claim(self, queue, worker, snapshot=None, text=TEXT, now=NOW, **kwargs):
        return queue.claim(snapshot or queue.load(), HEADING, text, BASE, worker, now=now, **kwargs)

    def assert_refused(self, error, change):
        """The change raises `error` and leaves the queue exactly as it was."""
        before = self.tip()
        with self.assertRaises(error):
            change()
        self.assertEqual(self.tip(), before)


class RecordTest(ClaimsTest):
    def test_a_claim_is_one_commit_adding_one_record_in_the_documented_format(self):
        before = self.tip()
        claim = self.claim(self.alice, "alice")
        self.assertRegex(claim.task, r"\Awq-[0-9a-f]{8}\Z")
        self.assertRegex(claim.attempt, r"\Aat-[0-9a-f]{8}\Z")
        self.assertEqual(git(self.remote, "rev-list", f"{before}..{self.tip()}"), self.tip())
        path = f".workq/claims/{claim.task}.json"
        self.assertEqual(git(self.remote, "diff", "--name-status", before, self.tip()),
                         f"A\t{path}")
        self.assertEqual(
            list(json.loads(git(self.remote, "show", f"work-queue:{path}")).items()),
            [("task", claim.task), ("state", "claimed"), ("heading", HEADING), ("text", TEXT),
             ("base", BASE), ("worker", "alice"), ("attempt", claim.attempt),
             ("branch", f"workq/{claim.task}/{claim.attempt}"),
             ("expires_at", "2026-01-02T04:04:05Z"), ("pr", None), ("reason", None)])
        self.assertEqual(self.bob.load().claims, {claim.task: claim})

    def test_the_clone_is_left_alone(self):
        head = git(self.alice_repo, "rev-parse", "HEAD")
        (self.alice_repo / "staged").write_text("work in progress")
        git(self.alice_repo, "add", "staged")
        branches = git(self.alice_repo, "branch", "--list")
        self.claim(self.alice, "alice")
        self.assertEqual(git(self.alice_repo, "status", "--porcelain"), "A  staged")
        self.assertEqual(git(self.alice_repo, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.alice_repo, "branch", "--list"), branches)

    def test_a_new_id_that_is_taken_is_replaced(self):
        first = self.claim(self.alice, "alice")
        taken = first.task.removeprefix("wq-")
        with mock.patch.object(claims.secrets, "token_hex",
                               side_effect=[taken, "0000000a", "0000000b"]):
            second = self.claim(self.bob, "bob", text="Something else.")
        self.assertEqual((second.task, second.attempt), ("wq-0000000a", "at-0000000b"))

    def test_a_bad_record_is_reported_by_name(self):
        good = json.loads(self.claim(self.alice, "alice").to_json())
        without_text = {key: value for key, value in good.items() if key != "text"}
        cases = {"not JSON": "{", "missing field": json.dumps(without_text),
                 "unknown state": json.dumps({**good, "state": "done"}),
                 "bad time": json.dumps({**good, "expires_at": "tomorrow"}),
                 "another task's record": json.dumps(good)}
        git(self.alice_repo, "fetch", "--quiet", "origin")
        git(self.alice_repo, "switch", "--quiet", "-c", "edit", "origin/work-queue")
        record = self.alice_repo / ".workq/claims/wq-00000000.json"
        for name, content in cases.items():
            with self.subTest(name):
                record.write_text(content)
                git(self.alice_repo, "add", ".workq")
                git(self.alice_repo, "commit", "--quiet", "-m", name)
                git(self.alice_repo, "push", "--quiet", "origin", "HEAD:refs/heads/work-queue")
                with self.assertRaisesRegex(ClaimsError, "wq-00000000.json"):
                    self.bob.load()

    def test_a_missing_queue_branch_is_a_git_error(self):
        with self.assertRaises(GitError):
            Queue(self.alice_repo, branch="no-such-branch").load()


class RaceTest(ClaimsTest):
    def test_two_claims_of_one_task_from_one_tip_have_one_winner(self):
        alice_saw, bob_saw = self.alice.load(), self.bob.load()
        self.assertEqual(alice_saw, bob_saw)
        won = self.claim(self.alice, "alice", alice_saw)
        self.assert_refused(LostRace, lambda: self.claim(self.bob, "bob", bob_saw))
        # The box has no ID, so only its locator connects the two workers' choices.
        after = self.bob.load()
        self.assertEqual(after.find(HEADING, TEXT), won)
        self.assertEqual(list(after.claims), [won.task])
        self.assert_refused(NotAvailable, lambda: self.claim(self.bob, "bob", after))
        other = self.claim(self.bob, "bob", after, text="Something else.")
        self.assertEqual(set(self.alice.load().claims), {won.task, other.task})

    def test_simultaneous_pushes_have_one_winner(self):
        for turn in range(2):
            text = f"Task {turn}."
            saw = {"alice": self.alice.load(), "bob": self.bob.load()}
            barrier = threading.Barrier(2)
            results = {}

            def compete(name, queue):
                original = queue._commit

                def commit_then_wait(*args):
                    commit = original(*args)
                    barrier.wait(timeout=30)
                    return commit

                with mock.patch.object(queue, "_commit", commit_then_wait):
                    try:
                        results[name] = self.claim(queue, name, saw[name], text=text)
                    except Exception as error:
                        results[name] = error

            threads = [threading.Thread(target=compete, args=pair)
                       for pair in (("alice", self.alice), ("bob", self.bob))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            won = [result for result in results.values() if isinstance(result, Claim)]
            lost = [result for result in results.values() if isinstance(result, LostRace)]
            self.assertEqual((len(won), len(lost)), (1, 1), results)
            self.assertEqual(self.alice.load().find(HEADING, text), won[0])

    def test_a_push_that_fails_without_a_race_is_a_git_error(self):
        hook = self.remote / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho no thanks >&2\nexit 1\n")
        hook.chmod(0o755)
        snapshot = self.alice.load()
        self.assert_refused(GitError, lambda: self.claim(self.alice, "alice", snapshot))

    def test_a_push_that_landed_but_reported_failure_counts(self):
        run = self.alice._run

        def drop_connection(*args, **kwargs):
            result = run(*args, **kwargs)
            if args[0] == "push":
                result.returncode = 128
            return result

        with mock.patch.object(self.alice, "_run", drop_connection):
            claim = self.claim(self.alice, "alice")
        self.assertEqual(self.bob.load().claims, {claim.task: claim})


class OwnershipTest(ClaimsTest):
    def test_the_holder_can_renew_then_submit(self):
        claim = self.claim(self.alice, "alice")
        # The lease has run out, but nobody else has taken the task.
        renewed = self.alice.renew(claim.task, claim.attempt, now=LATER)
        self.assertEqual(renewed.expires_at, LATER + timedelta(minutes=60))
        submitted = self.alice.submit(claim.task, claim.attempt, 12)
        self.assertEqual((submitted.state, submitted.pr), ("submitted", 12))
        self.assertEqual(self.bob.load().claims, {claim.task: submitted})

    def test_a_worker_whose_expired_claim_was_retaken_can_change_nothing(self):
        old = self.claim(self.alice, "alice")
        new = self.claim(self.bob, "bob", now=LATER, take_expired=True)
        self.assertEqual(new.task, old.task)
        self.assertNotEqual(new.attempt, old.attempt)
        for change in (lambda: self.alice.renew(old.task, old.attempt, now=LATER),
                       lambda: self.alice.submit(old.task, old.attempt, 12),
                       lambda: self.alice.pause(old.task, old.attempt, "stuck"),
                       lambda: self.alice.release(old.task, old.attempt, "stuck")):
            self.assert_refused(NotOwner, change)
        self.assertEqual(self.bob.load().claims, {new.task: new})

    def test_a_task_retaken_between_the_check_and_the_push_is_a_lost_race(self):
        old = self.claim(self.alice, "alice")
        commit = self.alice._commit

        def retake_first(*args):
            self.claim(self.bob, "bob", now=LATER, take_expired=True)
            return commit(*args)

        with mock.patch.object(self.alice, "_commit", retake_first):
            with self.assertRaises(LostRace):
                self.alice.submit(old.task, old.attempt, 12)
        record = self.bob.load().claims[old.task]
        self.assertEqual((record.worker, record.state), ("bob", "claimed"))

    def test_a_worker_cannot_change_its_task_once_it_is_not_claimed(self):
        claim = self.claim(self.alice, "alice")
        self.alice.pause(claim.task, claim.attempt, "Out of budget.")
        self.assert_refused(NotOwner, lambda: self.alice.renew(claim.task, claim.attempt))
        self.assert_refused(NotOwner,
                            lambda: self.alice.release(claim.task, claim.attempt, "retry"))
        self.assert_refused(NotOwner, lambda: self.alice.renew("wq-00000000", claim.attempt))


class AvailabilityTest(ClaimsTest):
    def test_who_may_take_a_task_in_each_state(self):
        claim = self.claim(self.alice, "alice")

        def retake(**kwargs):
            return self.claim(self.bob, "bob", now=LATER, **kwargs)

        self.assert_refused(NotAvailable,
                            lambda: self.claim(self.bob, "bob", take_expired=True))
        self.assert_refused(NotAvailable, retake)

        self.alice.submit(claim.task, claim.attempt, 12)
        self.assert_refused(NotAvailable, lambda: retake(take_expired=True))

        paused = self.alice.pause(claim.task, MAINTAINER, "Wait for the redesign.")
        self.assertEqual((paused.state, paused.reason), ("paused", "Wait for the redesign."))
        self.assert_refused(NotAvailable, lambda: retake(take_expired=True))

        self.alice.release(claim.task, MAINTAINER, "Redesign landed.")
        taken = retake()
        self.assertEqual((taken.task, taken.worker, taken.pr, taken.reason),
                         (claim.task, "bob", None, None))

    def test_a_tagged_task_is_found_by_id_after_its_text_changes(self):
        claim = self.claim(self.alice, "alice", task="wq-0000000a")
        self.assertEqual(claim.task, "wq-0000000a")
        self.assert_refused(NotAvailable, lambda: self.claim(
            self.bob, "bob", text="Reworded.", task="wq-0000000a"))
        self.alice.release(claim.task, claim.attempt, "Not today.")
        taken = self.claim(self.bob, "bob", text="Reworded.", task="wq-0000000a")
        self.assertEqual((taken.task, taken.text), ("wq-0000000a", "Reworded."))


if __name__ == "__main__":
    unittest.main()
