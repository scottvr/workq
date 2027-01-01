"""Tasks on offer because a request for changes was not answered, and taking them over."""
import io
import json
import os
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import test_handing_over
from tests.repos import git
from workq.claims import TIME_FORMAT, LostRace, NotAvailable, Revision

LONG_AGO = datetime(2020, 1, 1, tzinfo=timezone.utc)


class TakingOverTest(test_handing_over.HandingOver):
    def offered(self, *, hours=24, asked=LONG_AGO, pushed=LONG_AGO):
        """Give bob a submitted task with a request for changes, and set how long is too long."""
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": pushed.isoformat()}):
            self.submitted(asked=None)
        self.write(self.record(), revise=Revision("rv-00000001", "Shorten it.", asked, False))
        if hours is not None:
            self.push("trunk", ".workq/settings.toml",
                      f"[takeover]\ntakeover_after = {hours}\n")

    def claim(self, *args, worker="alice"):
        return self.workq("claim", "--worker", worker, *args)

    def allow(self):
        path = self.root / "config" / "workq" / "settings.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[worker]\ntake_over = true\n", encoding="utf-8")
        patch = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config")})
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_named_claim_takes_it_over_and_the_work_goes_on(self):
        self.offered()
        code, out, err = self.claim(self.old.task)
        self.assertEqual(code, 0, err)
        record = self.record()
        self.assertEqual((record.state, record.worker, record.revise), ("claimed", "alice", None))
        self.assertEqual(
            (record.continues.attempt, record.continues.by, record.continues.changes,
             record.continues.taken_over), (self.old.attempt, "alice", "Shorten it.", True))
        folder, err = self.started()
        self.assertEqual((folder / "parser.py").read_text(), "work by bob\n")
        self.assertIn("alice took over", err)
        code, _, err = self.submit(folder)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.on_github()[7]["state"], "CLOSED")

    def test_the_first_worker_is_told_when_they_are_too_late(self):
        self.offered()
        self.assertEqual(self.claim(self.old.task)[0], 0)
        with mock.patch("sys.stdin", io.StringIO("Done.\n")):
            code, _, err = self.workq("submit", self.old.task, "--attempt", self.old.attempt,
                                      "--answers", "rv-00000001")
        self.assertEqual(code, 1)
        self.assertIn("(alice), not", err)

    def test_the_first_worker_can_answer_until_somebody_takes_it(self):
        self.offered()
        answered = self.queue.answer_revision(self.old.task, self.old.attempt, 7)
        self.assertTrue(answered.revise.answered)
        code, _, err = self.claim(self.old.task)
        self.assertEqual(code, 3)
        self.assertIn("submitted as PR 7", err)

    def test_two_cannot_both_take_it(self):
        self.offered()
        found = self.survey()
        [offer] = found.offered.values()
        snapshot = self.queue.load()
        take = lambda worker: self.queue.claim(
            snapshot, offer.claim.heading, offer.claim.text, found.base, worker,
            task=offer.claim.task, target="trunk", takeover=offer.handover(worker))
        take("alice")
        with self.assertRaises(LostRace):
            take("dave")
        with self.assertRaises(NotAvailable):
            self.queue.claim(self.queue.load(), offer.claim.heading, offer.claim.text,
                             found.base, "dave", task=offer.claim.task, target="trunk",
                             takeover=offer.handover("dave"))

    def test_without_a_name_only_a_worker_whose_operator_allows_it_takes_it(self):
        self.offered()
        code, _, err = self.claim()
        self.assertEqual(code, 3)
        self.assertIn("on offer since 2020-01-02T00:00:00Z", err)
        self.allow()
        code, _, err = self.claim(worker="bob")  # its own
        self.assertEqual(code, 3, err)
        self.assertEqual(self.claim()[0], 0)
        self.assertEqual(self.record().worker, "alice")

    def test_nothing_is_offered_before_the_time_or_without_the_setting(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        for name, options in (("no setting", {"hours": None}),
                              ("just asked", {"asked": now}),
                              ("just pushed", {"pushed": now})):
            with self.subTest(name):
                self.tearDown_and_set_up_again()
                self.offered(**options)
                self.assertEqual(self.survey().offered, {})
                self.assertEqual(self.claim(self.old.task)[0], 3)

    def tearDown_and_set_up_again(self):
        self.doCleanups()
        self.setUp()

    def test_a_worker_waiting_for_a_review_is_not_offered(self):
        self.offered()
        self.queue.answer_revision(self.old.task, self.old.attempt, 7)
        self.assertEqual(self.survey().offered, {})

    def test_status_and_watch_say_since_when(self):
        self.offered()
        since = (LONG_AGO + timedelta(hours=24)).strftime(TIME_FORMAT)
        self.assertIn(f"on offer since {since}", self.workq("status")[1])
        [task] = json.loads(self.workq("status", "--json")[1])["tasks"]
        self.assertEqual(task["on_offer_since"], since)
        out = self.workq("watch", "--once")[1]
        self.assertIn(f"on offer: {self.old.task} (PR 7, bob) since {since}", out)
