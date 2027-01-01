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
                          NotAvailable, NotOwner, Queue, Snapshot, claim_record, parse_record,
                          rejection, renewal, stopping, submission)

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


def make_claim(**changes):
    data = {
        "task": "wq-0000000a", "state": "claimed", "heading": tuple(HEADING), "text": TEXT,
        "base": BASE, "worker": "alice", "attempt": "at-0000000a",
        "expires_at": NOW + timedelta(minutes=60), "deadline": DEADLINE,
        "pr": None, "reason": None, "target": None,
    }
    data.update(changes)
    if "branch" not in changes:
        data["branch"] = f"workq/{data['task']}/{data['attempt']}"
    return Claim(**data)


def snapshot(*records, tip="0" * 40):
    return Snapshot(tip, {claim.task: claim for claim in records})


class RecordDataTest(unittest.TestCase):
    def test_when_a_claim_has_expired(self):
        claim = make_claim(expires_at=NOW + timedelta(minutes=60))
        self.assertFalse(claim.expired(NOW))
        self.assertFalse(claim.expired(NOW + timedelta(minutes=59)))
        self.assertTrue(claim.expired(NOW + timedelta(minutes=60)))
        self.assertTrue(claim.expired(LATER))

    def test_a_new_claim_record_has_the_documented_fields_in_order(self):
        with mock.patch.object(claims.secrets, "token_hex",
                               side_effect=["0000000a", "0000000b"]):
            claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", now=NOW)
        self.assertEqual((claim.task, claim.attempt), ("wq-0000000a", "at-0000000b"))
        self.assertEqual(claim.branch, "workq/wq-0000000a/at-0000000b")
        self.assertEqual(claim.expires_at, NOW + timedelta(minutes=60))
        self.assertEqual(claim.deadline, DEADLINE)
        self.assertEqual(
            list(json.loads(claim.to_json()).items()),
            [("task", "wq-0000000a"), ("state", "claimed"), ("heading", HEADING), ("text", TEXT),
             ("base", BASE), ("worker", "alice"), ("attempt", "at-0000000b"),
             ("branch", "workq/wq-0000000a/at-0000000b"),
             ("expires_at", "2026-01-02T04:04:05Z"),
             ("deadline", "2026-01-02T07:04:05Z"), ("pr", None), ("reason", None)])
        self.assertEqual(Claim.from_json(claim.to_json()), claim)

    def test_a_new_id_that_is_taken_is_replaced(self):
        first = make_claim(task="wq-00000000", attempt="at-00000000")
        taken = first.task.removeprefix("wq-")
        with mock.patch.object(claims.secrets, "token_hex",
                               side_effect=[taken, "0000000a", "0000000b"]):
            second = claim_record(snapshot(first), HEADING, "Something else.", BASE, "bob",
                                  now=NOW)
        self.assertEqual((second.task, second.attempt), ("wq-0000000a", "at-0000000b"))

    def test_the_target_is_kept_by_changes_and_replaced_by_a_new_attempt(self):
        with mock.patch.object(claims.secrets, "token_hex",
                               side_effect=["00000001", "00000001", "00000002", "00000002"]):
            claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice",
                                 target="sprint/first", now=NOW)
            self.assertEqual(list(json.loads(claim.to_json()).items())[-1],
                             ("target", "sprint/first"))
            renewed = renewal(snapshot(claim), claim.task, claim.attempt,
                              now=NOW + timedelta(minutes=5))
            released = stopping(snapshot(renewed), claim.task, claim.attempt, "released",
                                "Not now.")
            self.assertEqual(json.loads(released.to_json())["target"], "sprint/first")
            new = claim_record(snapshot(released), HEADING, TEXT, BASE, "bob", target="main",
                               now=LATER)
        self.assertEqual(json.loads(new.to_json())["target"], "main")

    def test_an_incomplete_record_without_a_target_still_loads(self):
        record = make_claim()
        claim = Claim.from_json(record.to_json())
        self.assertIsNone(claim.target)
        renewed = renewal(snapshot(claim), claim.task, claim.attempt,
                          now=NOW + timedelta(minutes=5))
        self.assertNotIn("target", json.loads(renewed.to_json()))

    def test_an_incomplete_record_without_a_deadline_still_loads(self):
        record = json.loads(make_claim().to_json())
        del record["deadline"]
        claim = Claim.from_json(json.dumps(record))
        task, attempt = record["task"], record["attempt"]
        self.assertIsNone(claim.deadline)
        much_later = NOW + timedelta(days=2)
        renewed = renewal(snapshot(claim), task, attempt, now=much_later)
        self.assertEqual(json.loads(renewed.to_json()),
                         {**record, "expires_at": "2026-01-04T04:04:05Z"})
        taken = claim_record(snapshot(renewed), HEADING, TEXT, BASE, "bob",
                             now=much_later + timedelta(hours=1), take_expired=True)
        self.assertEqual(taken.deadline, much_later + timedelta(hours=5))

    def test_unknown_fields_survive_every_change(self):
        record = json.loads(make_claim().to_json())
        task, attempt = record["task"], record["attempt"]
        extra = {"priority": {"level": 2, "tags": ["caf\u00e9"]}, "unknown": None}
        claim = parse_record(f".workq/claims/{task}.json",
                             json.dumps({**extra, **record}).encode())
        changes = []
        current = renewal(snapshot(claim), task, attempt, now=LATER)
        changes.append(("renew", current))
        current = stopping(snapshot(current), task, attempt, "paused", "Stuck.")
        changes.append(("pause", current))
        current = stopping(snapshot(current), task, MAINTAINER, "released", "Try again.")
        changes.append(("release", current))
        current = claim_record(snapshot(current), HEADING, TEXT, BASE, "bob", now=LATER)
        changes.append(("claim", current))
        task_two = current.task
        attempt_two = current.attempt
        current = submission(snapshot(current), task_two, attempt_two, 12)
        changes.append(("submit", current))
        for name, after in changes:
            with self.subTest(name):
                data = json.loads(after.to_json())
                self.assertEqual(list(data), [*record, *extra])
                self.assertEqual({key: data[key] for key in extra}, extra)

    def test_a_bad_record_is_reported_by_name(self):
        good = json.loads(make_claim(task="wq-0000000a").to_json())
        without_text = {key: value for key, value in good.items() if key != "text"}
        cases = {"not JSON": "{", "missing field": json.dumps(without_text),
                 "unknown state": json.dumps({**good, "state": "done"}),
                 "bad time": json.dumps({**good, "expires_at": "tomorrow"}),
                 "bad deadline": json.dumps({**good, "deadline": "tomorrow"}),
                 "deadline of the wrong type": json.dumps({**good, "deadline": 4}),
                 "another task's record": json.dumps(good)}
        path = ".workq/claims/wq-00000000.json"
        for name, content in cases.items():
            with self.subTest(name):
                with self.assertRaisesRegex(ClaimsError, "wq-00000000.json"):
                    parse_record(path, content.encode())


class ClaimRulesTest(unittest.TestCase):
    def test_who_may_take_a_task_in_each_state(self):
        claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", now=NOW)

        def retake(**kwargs):
            return claim_record(snapshot(claim), HEADING, TEXT, BASE, "bob", **kwargs)

        with self.assertRaises(NotAvailable):
            retake(take_expired=True, now=NOW)
        with self.assertRaises(NotAvailable):
            retake(now=LATER)

        submitted = submission(snapshot(claim), claim.task, claim.attempt, 12)
        with self.assertRaises(NotAvailable):
            claim_record(snapshot(submitted), HEADING, TEXT, BASE, "bob",
                         now=LATER, take_expired=True)

        paused = stopping(snapshot(submitted), claim.task, MAINTAINER, "paused",
                          "Wait for the redesign.")
        self.assertEqual((paused.state, paused.reason),
                         ("paused", "Wait for the redesign."))
        with self.assertRaises(NotAvailable):
            claim_record(snapshot(paused), HEADING, TEXT, BASE, "bob",
                         now=LATER, take_expired=True)

        released = stopping(snapshot(paused), claim.task, MAINTAINER, "released",
                            "Redesign landed.")
        taken = claim_record(snapshot(released), HEADING, TEXT, BASE, "bob", now=LATER)
        self.assertEqual((taken.task, taken.worker, taken.pr, taken.reason),
                         (claim.task, "bob", None, None))

    def test_a_tagged_task_is_found_by_id_after_its_text_changes(self):
        claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice",
                             task="wq-0000000a", now=NOW)
        self.assertEqual(claim.task, "wq-0000000a")
        with self.assertRaises(NotAvailable):
            claim_record(snapshot(claim), HEADING, "Reworded.", BASE, "bob",
                         task="wq-0000000a", now=NOW)
        released = stopping(snapshot(claim), claim.task, claim.attempt, "released", "Not today.")
        taken = claim_record(snapshot(released), HEADING, "Reworded.", BASE, "bob",
                             task="wq-0000000a", now=LATER)
        self.assertEqual((taken.task, taken.text), ("wq-0000000a", "Reworded."))

    def test_the_holder_can_renew_then_submit(self):
        claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", now=NOW)
        renewed = renewal(snapshot(claim), claim.task, claim.attempt, now=LATER)
        self.assertEqual(renewed.expires_at, LATER + timedelta(minutes=60))
        submitted = submission(snapshot(renewed), claim.task, claim.attempt, 12)
        self.assertEqual((submitted.state, submitted.pr), ("submitted", 12))
        self.assertEqual(Claim.from_json(submitted.to_json()), submitted)

    def test_a_pull_request_number_must_be_positive(self):
        claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", now=NOW)
        with self.assertRaises(ValueError):
            submission(snapshot(claim), claim.task, claim.attempt, 0)

    def test_a_worker_whose_expired_claim_was_retaken_can_change_nothing(self):
        old = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", now=NOW)
        new = claim_record(snapshot(old), HEADING, TEXT, BASE, "bob", now=LATER,
                           take_expired=True)
        self.assertEqual(new.task, old.task)
        self.assertNotEqual(new.attempt, old.attempt)
        current = snapshot(new)
        for change in (
            lambda: renewal(current, old.task, old.attempt, now=LATER),
            lambda: submission(current, old.task, old.attempt, 12),
            lambda: stopping(current, old.task, old.attempt, "paused", "stuck"),
            lambda: stopping(current, old.task, old.attempt, "released", "stuck"),
        ):
            with self.assertRaises(NotOwner):
                change()
        self.assertEqual(current.claims, {new.task: new})

    def test_a_worker_cannot_change_its_task_once_it_is_not_claimed(self):
        claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", now=NOW)
        paused = stopping(snapshot(claim), claim.task, claim.attempt, "paused",
                          "Out of budget.")
        current = snapshot(paused)
        with self.assertRaises(NotOwner):
            renewal(current, claim.task, claim.attempt, now=LATER)
        with self.assertRaises(NotOwner):
            stopping(current, claim.task, claim.attempt, "released", "retry")
        with self.assertRaises(NotOwner):
            renewal(current, "wq-00000000", claim.attempt, now=LATER)


class DeadlineRulesTest(unittest.TestCase):
    def test_renewing_neither_moves_the_deadline_nor_passes_it(self):
        claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", now=NOW)
        self.assertEqual(claim.deadline, DEADLINE)
        late = DEADLINE - timedelta(minutes=10)
        for now, expires_at in ((LATER, LATER + timedelta(minutes=60)), (late, DEADLINE)):
            renewed = renewal(snapshot(claim), claim.task, claim.attempt, now=now)
            self.assertEqual((renewed.expires_at, renewed.deadline), (expires_at, DEADLINE))
            claim = renewed

    def test_a_stuck_worker_that_keeps_renewing_loses_the_task(self):
        old = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", now=NOW)
        renewed = renewal(snapshot(old), old.task, old.attempt,
                          now=DEADLINE - timedelta(seconds=1))
        with self.assertRaises(DeadlinePassed):
            renewal(snapshot(renewed), old.task, old.attempt, now=DEADLINE)
        new = claim_record(snapshot(renewed), HEADING, TEXT, BASE, "bob", now=DEADLINE,
                           take_expired=True)
        self.assertEqual((new.task, new.deadline), (old.task, DEADLINE + timedelta(hours=4)))
        for change in (
            lambda: renewal(snapshot(new), old.task, old.attempt, now=DEADLINE),
            lambda: submission(snapshot(new), old.task, old.attempt, 12),
        ):
            with self.assertRaises(NotOwner):
                change()

    def test_an_attempt_that_still_holds_its_task_may_submit_after_the_deadline(self):
        claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", now=NOW)
        with self.assertRaises(DeadlinePassed):
            renewal(snapshot(claim), claim.task, claim.attempt, now=DEADLINE)
        submitted = submission(snapshot(claim), claim.task, claim.attempt, 12)
        self.assertEqual((submitted.state, submitted.deadline), ("submitted", DEADLINE))

    def test_the_lengths_are_parameters(self):
        claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", lease=timedelta(minutes=10),
                             deadline=timedelta(minutes=15), now=NOW)
        self.assertEqual((claim.expires_at, claim.deadline),
                         (NOW + timedelta(minutes=10), NOW + timedelta(minutes=15)))
        renewed = renewal(snapshot(claim), claim.task, claim.attempt, lease=timedelta(minutes=2),
                          now=NOW + timedelta(minutes=9))
        self.assertEqual(renewed.expires_at, NOW + timedelta(minutes=11))
        capped = claim_record(snapshot(), HEADING, "Something else.", BASE, "bob",
                              deadline=timedelta(minutes=15), now=NOW)
        self.assertEqual(capped.expires_at, capped.deadline)


class RejectionRulesTest(unittest.TestCase):
    def test_rejecting_a_submission_releases_or_pauses_it(self):
        claim = claim_record(snapshot(), HEADING, TEXT, BASE, "alice", now=NOW)
        submitted = submission(snapshot(claim), claim.task, claim.attempt, 12)
        current = snapshot(submitted)
        for pause, state in ((False, "released"), (True, "paused")):
            rejected = rejection(current, claim.task, claim.attempt, 12, "Not right.",
                                 pause=pause)
            self.assertEqual((rejected.state, rejected.reason), (state, "Not right."))
        for args in ((claim.task, "at-00000001", 12),
                     (claim.task, claim.attempt, 11),
                     ("wq-00000000", claim.attempt, 12)):
            with self.assertRaises(NotOwner):
                rejection(current, *args, "No.", pause=False)


class CollisionRulesTest(unittest.TestCase):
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

    def push(self, stderr, fetch_tips=None, *, tip="0" * 40):
        """Run Queue._push with no Git, returning (error, clock)."""
        queue = Queue("unused")
        snapshot = Snapshot(tip, {})
        result = subprocess.CompletedProcess(["git"], 1, b"", stderr)
        tip = "0" * 40
        tips = iter(fetch_tips if fetch_tips is not None else [tip] * 20)
        clock = []
        with (mock.patch.object(queue, "_run", side_effect=[
                  result, result, result, result, result, result]) as run,
              mock.patch.object(queue, "_fetch", side_effect=lambda *args: next(tips)),
              mock.patch.object(queue, "_contains", return_value=False),
              mock.patch.object(claims.time, "sleep", clock.append)):
            with self.assertRaises((LostRace, claims.PushRefused)) as caught:
                queue._push(snapshot, "1" * 40, "task")
        return caught.exception, clock, run

    def test_collision_refusals_are_recognized(self):
        self.assertTrue(claims._collision_refusal(self.COLLISION.encode()))
        for reason in self.DETAIL_REASONS.values():
            self.assertTrue(claims._collision_refusal(self.detail_collision(reason)))

    def test_a_refused_push_that_another_push_took_late_is_a_lost_race(self):
        tip = "0" * 40
        error, clock, _ = self.push(self.COLLISION.encode(), [tip, tip, "3" * 40])
        self.assertIsInstance(error, LostRace)
        self.assertEqual(clock, [claims.PUSH_RETRY_SECONDS] * 2)

    def test_a_refused_push_when_the_queue_never_moves_stays_refused(self):
        error, clock, _ = self.push(self.COLLISION.encode())
        self.assertIsInstance(error, claims.PushRefused)
        self.assertIn("cannot lock ref", str(error))
        self.assertEqual(clock, [claims.PUSH_RETRY_SECONDS] * claims.PUSH_RETRY_LOOKS)

    def test_parenthesized_lock_ref_details_with_a_late_move_are_a_lost_race(self):
        tip = "0" * 40
        for name, reason in self.DETAIL_REASONS.items():
            with self.subTest(name):
                error, clock, _ = self.push(self.detail_collision(reason),
                                            [tip, tip, "3" * 40])
                self.assertIsInstance(error, LostRace)
                self.assertEqual(clock, [claims.PUSH_RETRY_SECONDS] * 2)

    def test_parenthesized_lock_ref_details_when_the_queue_never_moves_stay_refused(self):
        for name, reason in self.DETAIL_REASONS.items():
            with self.subTest(name):
                error, clock, _ = self.push(self.detail_collision(reason))
                self.assertIsInstance(error, claims.PushRefused)
                self.assertIn(reason, str(error))
                self.assertEqual(clock, [claims.PUSH_RETRY_SECONDS] * claims.PUSH_RETRY_LOOKS)

    def test_push_refusals_waiting_cannot_help_stay_immediate(self):
        cases = {
            "hook": (b"remote: no thanks\n"
                     b" ! [remote rejected] work-queue -> work-queue "
                     b"(pre-receive hook declined)\n"
                     b"error: failed to push some refs to 'origin'\n"),
            "protected": (b"remote: error: GH006: Protected branch update failed.\n"
                          b" ! [remote rejected] work-queue -> work-queue "
                          b"(protected branch hook declined)\n"
                          b"error: failed to push some refs to 'origin'\n"),
            "network": (b"fatal: unable to access 'https://example.invalid/r.git/': "
                        b"Could not resolve host: example.invalid\n"),
        }
        for name, reason in self.DETAIL_REASONS.items():
            cases[f"hook printing {name}"] = (
                f"remote: error: {reason}\n"
                " ! [remote rejected] work-queue -> work-queue "
                "(pre-receive hook declined)\n"
                "error: failed to push some refs to 'origin'\n").encode()
        for name, stderr in cases.items():
            with self.subTest(name):
                error, clock, _ = self.push(stderr)
                self.assertIsInstance(error, claims.PushRefused)
                self.assertEqual(clock, [])


class QueueWiringTest(unittest.TestCase):
    """The Queue methods still pass each decision's parameters and publish the result."""

    def queue(self, snapshot):
        queue = Queue("unused")
        published = {}

        def publish(current, claim, message, extra=None):
            published.update(snapshot=current, claim=claim, message=message, extra=extra)
            return claim
        queue.load = lambda: snapshot
        queue._publish = publish
        return queue, published

    def test_claim_passes_target_task_and_lengths(self):
        queue, published = self.queue(snapshot())
        claim = queue.claim(snapshot(), HEADING, TEXT, BASE, "alice",
                            task="wq-0000000a", target="sprint/first",
                            lease=timedelta(minutes=5), deadline=timedelta(minutes=9), now=NOW)
        self.assertEqual(claim.task, "wq-0000000a")
        self.assertEqual(claim.target, "sprint/first")
        self.assertEqual(claim.expires_at, NOW + timedelta(minutes=5))
        self.assertEqual(claim.deadline, NOW + timedelta(minutes=9))
        self.assertIs(published["claim"], claim)

    def test_claim_will_not_take_an_expired_claim_unless_asked(self):
        expired = make_claim(expires_at=NOW, worker="old")
        queue, published = self.queue(snapshot(expired))
        with self.assertRaises(NotAvailable):
            queue.claim(snapshot(expired), HEADING, TEXT, BASE, "new", now=NOW,
                        take_expired=False)
        self.assertEqual(published, {})
        taken = queue.claim(snapshot(expired), HEADING, TEXT, BASE, "new", now=NOW,
                            take_expired=True)
        self.assertEqual((taken.task, taken.worker), (expired.task, "new"))

    def test_renew_passes_lease(self):
        claim = make_claim()
        queue, published = self.queue(snapshot(claim))
        renewed = queue.renew(claim.task, claim.attempt, lease=timedelta(minutes=7), now=LATER)
        self.assertEqual(renewed.expires_at, LATER + timedelta(minutes=7))
        self.assertIs(published["claim"], renewed)

    def test_submit_and_stop_publish_the_changed_record(self):
        claim = make_claim()
        queue, published = self.queue(snapshot(claim))
        submitted = queue.submit(claim.task, claim.attempt, 12)
        self.assertEqual((submitted.state, submitted.pr), ("submitted", 12))
        self.assertIs(published["claim"], submitted)
        paused = queue.pause(claim.task, claim.attempt, "Out of budget.")
        self.assertEqual((paused.state, paused.reason), ("paused", "Out of budget."))
        self.assertIs(published["claim"], paused)
        released = queue.release(claim.task, claim.attempt, "Try again.")
        self.assertEqual((released.state, released.reason), ("released", "Try again."))
        self.assertIs(published["claim"], released)

    def test_reject_passes_pause(self):
        claim = make_claim()
        submitted = make_claim(state="submitted", pr=12)
        queue, published = self.queue(snapshot(submitted))
        paused = queue.reject(submitted.task, submitted.attempt, 12, "Not right.", pause=True)
        self.assertEqual((paused.state, paused.reason), ("paused", "Not right."))
        self.assertIs(published["claim"], paused)
        released = queue.reject(submitted.task, submitted.attempt, 12, "Not right.", pause=False)
        self.assertEqual((released.state, released.reason), ("released", "Not right."))
        self.assertEqual(claim.state, "claimed")

    def test_load_checks_the_record_path(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        init_bare(root / "remote.git")
        commit_file(root / "remote.git", "work-queue", "README", "claims\n")
        clone(root / "remote.git", root / "alice")
        good = make_claim(task="wq-0000000a").to_json()
        commit_file(root / "remote.git", "work-queue",
                    ".workq/claims/wq-00000000.json", good)
        with self.assertRaisesRegex(ClaimsError, "wq-00000000.json"):
            Queue(root / "alice").load()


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


class GitRecordTest(ClaimsTest):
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

    def test_the_clone_is_left_alone(self):
        head = git(self.alice_repo, "rev-parse", "HEAD")
        (self.alice_repo / "staged").write_text("work in progress")
        git(self.alice_repo, "add", "staged")
        branches = git(self.alice_repo, "branch", "--list")
        self.claim(self.alice, "alice")
        self.assertEqual(git(self.alice_repo, "status", "--porcelain"), "A  staged")
        self.assertEqual(git(self.alice_repo, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.alice_repo, "branch", "--list"), branches)

    def test_a_missing_queue_branch_is_a_git_error(self):
        with self.assertRaises(GitError):
            Queue(self.alice_repo, branch="no-such-branch").load()


class GitRaceTest(ClaimsTest):
    def test_two_claims_of_one_task_from_one_tip_have_one_winner(self):
        alice_saw, bob_saw = self.alice.load(), self.bob.load()
        self.assertEqual(alice_saw, bob_saw)
        won = self.claim(self.alice, "alice", alice_saw)
        self.assert_refused(LostRace, lambda: self.claim(self.bob, "bob", bob_saw))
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


class GitOwnershipTest(ClaimsTest):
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


class GitDeadlineTest(ClaimsTest):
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


if __name__ == "__main__":
    unittest.main()
