import json
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests.repos import clone, commit_file, copy_prepared, git, init_bare
from workq import claims
from workq.claims import (MAINTAINER, Claim, ClaimsError, DeadlinePassed, GitError, LostRace,
                          NotAvailable, NotOwner, Queue)

BASE = "0123456789abcdef0123456789abcdef01234567"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=2)
DEADLINE = NOW + timedelta(hours=4)
HEADING = ["Parser", "Line endings"]
TEXT = "Accept CRLF input. Caf\u00e9 fixtures should match."


def prepare(root):
    """Make a remote with an empty queue, and two clones of it."""
    init_bare(root / "remote.git")
    commit_file(root / "remote.git", "work-queue", "README", "claims")
    for name in ("alice", "bob"):
        clone(root / "remote.git", root / name)


class ClaimsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.remote = self.root / "remote.git"
        copy_prepared(prepare, self.root)
        self.alice_repo = self.root / "alice"
        self.alice = Queue(self.alice_repo)
        self.bob = Queue(self.root / "bob")

    def tip(self):
        return git(self.remote, "rev-parse", "refs/heads/work-queue")

    def claim(self, queue, worker, snapshot=None, text=TEXT, now=NOW, **kwargs):
        return queue.claim(snapshot or queue.load(), HEADING, text, BASE, worker, now=now, **kwargs)

    def write_record(self, record):
        """Push a record as something other than this version of the module would write it."""
        commit_file(self.remote, "work-queue", f".workq/claims/{record['task']}.json",
                    json.dumps(record))

    def read_record(self, task):
        return json.loads(git(self.remote, "show", f"work-queue:.workq/claims/{task}.json"))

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
             ("expires_at", "2026-01-02T04:04:05Z"),
             ("deadline", "2026-01-02T07:04:05Z"), ("pr", None), ("reason", None)])
        self.assertEqual(self.bob.load().claims, {claim.task: claim})

    def test_the_target_is_kept_by_changes_and_replaced_by_a_new_attempt(self):
        claim = self.claim(self.alice, "alice", target="sprint/first")
        self.assertEqual(list(self.read_record(claim.task).items())[-1],
                         ("target", "sprint/first"))
        self.alice.renew(claim.task, claim.attempt, now=NOW + timedelta(minutes=5))
        self.alice.release(claim.task, claim.attempt, "Not now.")
        self.assertEqual(self.read_record(claim.task)["target"], "sprint/first")
        self.claim(self.bob, "bob", target="main")
        self.assertEqual(self.read_record(claim.task)["target"], "main")

    def test_a_record_without_a_target_loads_and_gains_none(self):
        claim = self.claim(self.alice, "alice")
        self.assertIsNone(claim.target)
        self.alice.renew(claim.task, claim.attempt, now=NOW + timedelta(minutes=5))
        self.assertNotIn("target", self.read_record(claim.task))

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
                 "bad deadline": json.dumps({**good, "deadline": "tomorrow"}),
                 "deadline of the wrong type": json.dumps({**good, "deadline": 4}),
                 "another task's record": json.dumps(good)}
        for name, content in cases.items():
            with self.subTest(name):
                commit_file(self.remote, "work-queue", ".workq/claims/wq-00000000.json", content)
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
        hook.write_text("#!/bin/sh\necho no thanks >&2\nexit 1\n", newline="\n")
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

    COLLISION = ("remote: error: cannot lock ref 'refs/heads/work-queue': is at "
                 + "1" * 40 + " but expected " + "2" * 40 + "\n"
                 " ! [remote rejected] work-queue -> work-queue (incorrect old value provided)\n"
                 "error: failed to push some refs to 'origin'\n")
    DETAIL_REASONS = {
        "is at but expected": ("cannot lock ref 'refs/heads/work-queue': is at "
                               + "1" * 40 + " but expected " + "2" * 40),
        "lock file exists": ("cannot lock ref 'refs/heads/work-queue': Unable to create "
                             "'/srv/git/workq.git/refs/heads/work-queue.lock': File exists."),
    }

    def detail_collision(self, reason):
        return (f"remote: error: {reason}\n"
                f" ! [remote rejected] work-queue -> work-queue ({reason})\n"
                "error: failed to push some refs to 'origin'\n").encode()

    def refusing_push(self, stderr):
        """Make alice's next push fail with `stderr`, while everything else works."""
        run = self.alice._run

        def refuse(*args, **kwargs):
            if args[0] == "push":
                return subprocess.CompletedProcess(args, 1, b"", stderr)
            return run(*args, **kwargs)
        return refuse

    def test_a_refused_push_that_another_push_took_late_is_a_lost_race(self):
        snapshot = self.alice.load()
        clock = []

        def sleep(seconds):
            clock.append(seconds)
            if len(clock) == 2:
                self.claim(self.bob, "bob")

        with (mock.patch.object(self.alice, "_run", self.refusing_push(self.COLLISION.encode())),
              mock.patch.object(claims.time, "sleep", sleep)):
            with self.assertRaises(LostRace):
                self.claim(self.alice, "alice", snapshot)
        self.assertEqual(clock, [claims.PUSH_RETRY_SECONDS] * 2)
        self.assertEqual(len(self.bob.load().claims), 1)

    def test_a_refused_push_when_the_queue_never_moves_stays_refused(self):
        snapshot = self.alice.load()
        before = self.tip()
        clock = []
        with (mock.patch.object(self.alice, "_run", self.refusing_push(self.COLLISION.encode())),
              mock.patch.object(claims.time, "sleep", clock.append)):
            with self.assertRaises(claims.PushRefused) as caught:
                self.claim(self.alice, "alice", snapshot)
        self.assertIn("cannot lock ref", str(caught.exception))
        self.assertEqual(clock, [claims.PUSH_RETRY_SECONDS] * claims.PUSH_RETRY_LOOKS)
        self.assertEqual(self.tip(), before)

    def test_parenthesized_lock_ref_details_with_a_late_move_are_a_lost_race(self):
        for name, reason in self.DETAIL_REASONS.items():
            with self.subTest(name):
                snapshot = self.alice.load()
                clock = []

                def sleep(seconds):
                    clock.append(seconds)
                    if len(clock) == 2:
                        self.claim(self.bob, "bob", text=f"Other {name}")

                with (mock.patch.object(self.alice, "_run",
                                        self.refusing_push(self.detail_collision(reason))),
                      mock.patch.object(claims.time, "sleep", sleep)):
                    with self.assertRaises(LostRace):
                        self.claim(self.alice, "alice", snapshot, text=f"Alice {name}")
                self.assertEqual(clock, [claims.PUSH_RETRY_SECONDS] * 2)

    def test_parenthesized_lock_ref_details_when_the_queue_never_moves_stay_refused(self):
        snapshot = self.alice.load()
        before = self.tip()
        for name, reason in self.DETAIL_REASONS.items():
            with self.subTest(name):
                clock = []
                with (mock.patch.object(self.alice, "_run",
                                        self.refusing_push(self.detail_collision(reason))),
                      mock.patch.object(claims.time, "sleep", clock.append)):
                    with self.assertRaises(claims.PushRefused) as caught:
                        self.claim(self.alice, "alice", snapshot, text=f"Alice {name}")
                self.assertIn(reason, str(caught.exception))
                self.assertEqual(clock, [claims.PUSH_RETRY_SECONDS] * claims.PUSH_RETRY_LOOKS)
        self.assertEqual(self.tip(), before)

    def test_push_refusals_waiting_cannot_help_stay_immediate(self):
        snapshot = self.alice.load()
        cases = {
            "hook": b"remote: no thanks\n"
                    b" ! [remote rejected] work-queue -> work-queue "
                    b"(pre-receive hook declined)\n"
                    b"error: failed to push some refs to 'origin'\n",
            "protected": b"remote: error: GH006: Protected branch update failed.\n"
                         b" ! [remote rejected] work-queue -> work-queue "
                         b"(protected branch hook declined)\n"
                         b"error: failed to push some refs to 'origin'\n",
            "network": b"fatal: unable to access 'https://example.invalid/r.git/': "
                       b"Could not resolve host: example.invalid\n",
        }
        for name, reason in self.DETAIL_REASONS.items():
            cases[f"hook printing {name}"] = (
                f"remote: error: {reason}\n"
                " ! [remote rejected] work-queue -> work-queue "
                "(pre-receive hook declined)\n"
                "error: failed to push some refs to 'origin'\n").encode()
        for name, stderr in cases.items():
            with self.subTest(name):
                clock = []
                with (mock.patch.object(self.alice, "_run", self.refusing_push(stderr)),
                      mock.patch.object(claims.time, "sleep", clock.append)):
                    with self.assertRaises(claims.PushRefused):
                        self.claim(self.alice, "alice", snapshot)
                self.assertEqual(clock, [])

    def test_a_real_collision_from_an_update_hook_is_a_lost_race(self):
        snapshot = self.alice.load()
        side = commit_file(self.remote, "side", "side.txt", "moved by hook\n")
        hook = self.remote / "hooks" / "update"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\n"
                        f"git --git-dir='{self.remote}' update-ref refs/heads/work-queue {side}\n",
                        newline="\n")
        hook.chmod(0o755)
        with self.assertRaises(LostRace):
            self.claim(self.alice, "alice", snapshot)
        self.assertEqual(self.tip(), side)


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

    def test_a_pull_request_number_must_be_positive(self):
        claim = self.claim(self.alice, "alice")
        before = self.tip()
        with self.assertRaises(ValueError):
            self.alice.submit(claim.task, claim.attempt, 0)
        self.assertEqual(self.tip(), before)


class DeadlineTest(ClaimsTest):
    def test_renewing_neither_moves_the_deadline_nor_passes_it(self):
        claim = self.claim(self.alice, "alice")
        self.assertEqual(claim.deadline, DEADLINE)
        late = DEADLINE - timedelta(minutes=10)
        for now, expires_at in ((LATER, LATER + timedelta(minutes=60)), (late, DEADLINE)):
            renewed = self.alice.renew(claim.task, claim.attempt, now=now)
            self.assertEqual((renewed.expires_at, renewed.deadline), (expires_at, DEADLINE))
        self.assertEqual(self.bob.load().claims, {claim.task: renewed})

    def test_a_stuck_worker_that_keeps_renewing_loses_the_task(self):
        old = self.claim(self.alice, "alice")
        self.alice.renew(old.task, old.attempt, now=DEADLINE - timedelta(seconds=1))
        self.assert_refused(DeadlinePassed,
                            lambda: self.alice.renew(old.task, old.attempt, now=DEADLINE))
        new = self.claim(self.bob, "bob", now=DEADLINE, take_expired=True)
        self.assertEqual((new.task, new.deadline), (old.task, DEADLINE + timedelta(hours=4)))
        for change in (lambda: self.alice.renew(old.task, old.attempt, now=DEADLINE),
                       lambda: self.alice.submit(old.task, old.attempt, 12)):
            self.assert_refused(NotOwner, change)

    def test_an_attempt_that_still_holds_its_task_may_submit_after_the_deadline(self):
        # submit() reads no clock, so the attempt is given a deadline that is already long past.
        claim = self.claim(self.alice, "alice")
        self.assertLess(claim.deadline, datetime.now(timezone.utc))
        self.assert_refused(DeadlinePassed, lambda: self.alice.renew(claim.task, claim.attempt))
        submitted = self.alice.submit(claim.task, claim.attempt, 12)
        self.assertEqual((submitted.state, submitted.deadline), ("submitted", DEADLINE))
        self.assertEqual(self.bob.load().claims, {claim.task: submitted})

    def test_the_lengths_are_parameters(self):
        claim = self.claim(self.alice, "alice", lease=timedelta(minutes=10),
                           deadline=timedelta(minutes=15))
        self.assertEqual((claim.expires_at, claim.deadline),
                         (NOW + timedelta(minutes=10), NOW + timedelta(minutes=15)))
        renewed = self.alice.renew(claim.task, claim.attempt, lease=timedelta(minutes=2),
                                   now=NOW + timedelta(minutes=9))
        self.assertEqual(renewed.expires_at, NOW + timedelta(minutes=11))
        capped = self.claim(self.bob, "bob", text="Something else.",
                            deadline=timedelta(minutes=15))
        self.assertEqual(capped.expires_at, capped.deadline)

    def test_a_renewal_that_loses_to_an_unrelated_change_succeeds_on_retry(self):
        claim = self.claim(self.alice, "alice")
        commit = self.alice._commit
        others = []

        def lose(*args):
            others.append(self.claim(self.bob, "bob", text="Something else."))
            return commit(*args)

        with mock.patch.object(self.alice, "_commit", lose):
            with self.assertRaises(LostRace):
                self.alice.renew(claim.task, claim.attempt, now=LATER)
        self.assertEqual(self.bob.load().claims[claim.task], claim)
        renewed = self.alice.renew(claim.task, claim.attempt, now=LATER)
        self.assertEqual(renewed.expires_at, LATER + timedelta(minutes=60))
        self.assertEqual(self.bob.load().claims,
                         {claim.task: renewed, others[0].task: others[0]})


class CompatibilityTest(ClaimsTest):
    def test_a_record_without_a_deadline_loads_and_has_no_limit(self):
        record = json.loads(self.claim(self.alice, "alice").to_json())
        del record["deadline"]
        self.write_record(record)
        task, attempt = record["task"], record["attempt"]
        self.assertIsNone(self.bob.load().claims[task].deadline)
        much_later = NOW + timedelta(days=2)
        self.alice.renew(task, attempt, now=much_later)
        self.assertEqual(self.read_record(task), {**record, "expires_at": "2026-01-04T04:04:05Z"})
        # The next attempt gets a deadline like any other.
        taken = self.claim(self.bob, "bob", now=much_later + timedelta(hours=1), take_expired=True)
        self.assertEqual(taken.deadline, much_later + timedelta(hours=5))

    def test_unknown_fields_survive_every_change(self):
        record = json.loads(self.claim(self.alice, "alice").to_json())
        task, attempt = record["task"], record["attempt"]
        # "unknown" is also the name of the attribute that holds them.
        extra = {"priority": {"level": 2, "tags": ["caf\u00e9"]}, "unknown": None}
        self.write_record({**extra, **record})
        changes = {
            "renew": lambda: self.alice.renew(task, attempt, now=LATER),
            "pause": lambda: self.alice.pause(task, attempt, "Stuck."),
            "release": lambda: self.alice.release(task, MAINTAINER, "Try again."),
            "claim": lambda: self.claim(self.bob, "bob", now=LATER),
            "submit": lambda: self.bob.submit(task, self.bob.load().claims[task].attempt, 12),
        }
        for name, change in changes.items():
            with self.subTest(name):
                before = self.tip()
                change()
                self.assertNotEqual(self.tip(), before)
                after = self.read_record(task)
                self.assertEqual(list(after), [*record, *extra])
                self.assertEqual({key: after[key] for key in extra}, extra)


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

    def test_an_unexpired_claim_cannot_be_replaced_even_when_take_expired(self):
        claim = self.claim(self.alice, "alice")
        self.assert_refused(
            NotAvailable,
            lambda: self.claim(self.bob, "bob", now=NOW + timedelta(minutes=30),
                               take_expired=True))

    def test_an_expired_claim_needs_take_expired(self):
        self.claim(self.alice, "alice")
        self.assert_refused(NotAvailable, lambda: self.claim(self.bob, "bob", now=LATER))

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
