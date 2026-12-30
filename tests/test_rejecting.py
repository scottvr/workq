"""`workq reject`, against a local bare repo and a stand-in for `gh`."""
import json
import sys
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from tests.test_choosing import BASE
from workq.claims import LostRace, Queue
from workq.github import GitHubError, PullRequests

# Keeps pull requests in gh.json beside it, and logs its arguments. Like the real one, it can
# comment on a closed pull request and cannot close a merged one.
FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
pulls = json.loads((here / "gh.json").read_text())
assert args[0] == "pr" and args[3] == "--repo", args
found = [pull for pull in pulls if str(pull["number"]) == args[2]]
if not found:
    sys.exit("Could not resolve to a PullRequest")
[pull] = found
if args[1] == "view":
    fields = "number,state,baseRefName,headRefName,isCrossRepository,comments"
    assert args[5:] == ["--json", fields], args
    print(json.dumps(pull))
elif args[1] == "comment":
    assert args[5:] == ["--body-file", "-"], args
    pull["comments"].append({{"body": sys.stdin.read()}})
elif args[1] == "close":
    assert args[5:] == [], args
    if pull["state"] == "MERGED":
        sys.exit("can't be closed because it was already merged")
    pull["state"] = "CLOSED"
else:
    sys.exit(f"unexpected: {{args}}")
(here / "gh.json").write_text(json.dumps(pulls))
"""

WHY = "It drops empty fields."


class RejectingTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)

    def start(self, *, text="Parse.", recorded=True, expired=False, **changes):
        """Give bob a task with a pull request, number 7."""
        self.claim = self.hold(text, expired=expired)
        if recorded:
            self.write(self.claim, state="submitted", pr=7)
        self.pulls({"number": 7, "state": "OPEN", "baseRefName": "trunk",
                    "headRefName": self.claim.branch, "isCrossRepository": False, "comments": [],
                    **changes})

    def reject(self, *options, reason=WHY):
        return self.workq("reject", "7", "--reason", reason, *options)

    def record(self):
        return self.queue.load().claims[self.claim.task]

    def pull(self):
        [pull] = json.loads((self.bin / "gh.json").read_text())
        return pull

    def retake(self):
        return self.queue.claim(self.queue.load(), ["Work"], self.claim.text, BASE, "carol",
                                target="trunk", take_expired=True)

    def assert_rejected(self, state="released"):
        """The pull request is closed and has the reason once, and so does the record."""
        record, pull = self.record(), self.pull()
        self.assertEqual((record.state, record.reason, record.pr, record.attempt),
                         (state, WHY, 7, self.claim.attempt))
        self.assertEqual(pull["state"], "CLOSED")
        [comment] = pull["comments"]
        self.assertIn(WHY, comment["body"])
        self.assertIn(self.claim.task, comment["body"])

    def assert_refused(self, *reasons, options=()):
        """Rejecting says why not, and changes nothing in the queue or on GitHub."""
        before = self.tip(), self.pull()
        code, out, err = self.reject(*options)
        self.assertEqual((code, out), (1, ""))
        for reason in reasons:
            self.assertIn(reason, err)
        self.assertEqual((self.tip(), self.pull()), before)


class RejectTest(RejectingTest):
    def test_the_task_is_released_and_can_be_claimed_again(self):
        self.start()
        code, out, err = self.reject()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), json.loads(self.record().to_json()))
        self.assert_rejected()
        self.assertIn("free for another attempt", self.pull()["comments"][0]["body"])
        self.tasks("- [ ] Parse.")
        self.assertEqual([task.text for task in self.survey().eligible], ["Parse."])

    def test_the_task_is_paused(self):
        self.start()
        self.assertEqual(self.reject("--pause")[0], 0)
        self.assert_rejected("paused")
        self.assertIn("is paused until", self.pull()["comments"][0]["body"])

    def test_a_pull_request_that_was_never_recorded(self):
        for expired in (False, True):
            with self.subTest(expired=expired):
                self.start(text=f"Expired: {expired}.", recorded=False, expired=expired)
                code, _, err = self.reject()
                self.assertEqual(code, 0, err)
                self.assertIn("had not been recorded", err)
                self.assert_rejected()

    def test_a_pull_request_already_closed_by_hand(self):
        for recorded in (True, False):
            with self.subTest(recorded=recorded):
                self.start(text=f"Recorded: {recorded}.", recorded=recorded, state="CLOSED",
                           comments=[{"body": "No thanks."}])
                code, _, err = self.reject()
                self.assertEqual(code, 0)
                self.assertIn("already closed", err)
                pull = self.pull()
                self.assertEqual(pull["comments"].pop(0), {"body": "No thanks."})
                self.pulls(pull)
                self.assert_rejected()
                self.assertNotIn("close", [call[1] for call in self.gh_calls()])

    def test_fields_this_version_does_not_know_are_kept(self):
        self.start()
        path = f".workq/claims/{self.claim.task}.json"
        record = json.loads(git(self.remote, "show", f"work-queue:{path}"))
        self.push("work-queue", path, json.dumps({**record, "cost": 1}))
        self.assertEqual(self.reject()[0], 0)
        self.assertEqual(self.record().unknown, {"cost": 1})


class RefusalTest(RejectingTest):
    def test_a_merged_pull_request(self):
        for recorded in (True, False):
            with self.subTest(recorded=recorded):
                self.start(text=f"Recorded: {recorded}.", recorded=recorded, state="MERGED")
                self.assert_refused("merged into trunk", "reverts it")

    def test_a_pull_request_that_is_not_from_an_attempt(self):
        self.start()
        for changes in ({"headRefName": "fix-typo"}, {"isCrossRepository": True},
                        {"headRefName": f"{self.claim.branch}-more"},
                        {"headRefName": "workq/wq-0000000a/at-0000000a"}):
            with self.subTest(changes):
                self.pulls({**self.pull(), "headRefName": self.claim.branch,
                            "isCrossRepository": False, **changes})
                self.assert_refused("not from a workq attempt", "`gh pr close 7`")
        self.pulls({**self.pull(), "state": "CLOSED"})
        self.assert_refused("nothing to do")

    def test_an_attempt_that_lost_the_task(self):
        self.start(recorded=False, expired=True)
        new = self.retake()
        self.assert_refused(f"now belongs to {new.attempt} (carol)", "`gh pr close 7`")

    def test_an_attempt_that_gave_the_task_up(self):
        for stop in (self.queue.release, self.queue.pause):
            with self.subTest(stop.__name__):
                self.start(text=f"{stop.__name__}.", recorded=False)
                stop(self.claim.task, self.claim.attempt, "Stuck.")
                self.assert_refused("no longer owns it", "Stuck.", "`gh pr close 7`")

    def test_a_second_pull_request_from_the_attempt(self):
        self.start(recorded=False)
        self.queue.submit(self.claim.task, self.claim.attempt, 6)
        self.assert_refused("submitted as PR 6, not PR 7")

    def test_a_pull_request_that_does_not_exist(self):
        self.start()
        code, _, err = self.workq("reject", "8", "--reason", WHY)
        self.assertEqual(code, 1)
        self.assertIn("Could not resolve", err)

    def test_arguments_that_make_no_sense(self):
        for args in (("0", "--reason", WHY), ("x", "--reason", WHY), ("7", "--reason", " "),
                     ("7",)):
            with self.subTest(args), self.assertRaises(SystemExit):
                self.workq("reject", *args)
        self.assertEqual(self.gh_calls(), [])


class RunAgainTest(RejectingTest):
    def interrupt(self, owner, name, *, after, error=GitHubError("crash")):
        """Reject, failing just before or after one step."""
        step = getattr(owner, name)

        def failing(*args, **kwargs):
            if after:
                step(*args, **kwargs)
            raise error
        with mock.patch.object(owner, name, failing):
            code, _, err = self.reject()
        self.assertEqual(code, 1)
        self.assertIn("crash", err)

    def test_a_failure_before_or_after_any_step(self):
        for owner, name in ((Queue, "submit"), (PullRequests, "comment"), (PullRequests, "close"),
                            (Queue, "reject")):
            for after in (False, True):
                with self.subTest(name, after=after):
                    self.start(text=f"{name} {after}.", recorded=False)
                    self.interrupt(owner, name, after=after)
                    if (name, after) != ("reject", True):
                        # Nobody can take the task before its pull request is closed.
                        self.assertIn(self.record().state, ("claimed", "submitted"))
                    code, _, err = self.reject()
                    self.assertEqual(code, 0, err)
                    self.assert_rejected()

    def test_again_after_it_succeeded(self):
        self.start()
        self.reject()
        before = self.tip(), self.pull()
        code, out, err = self.reject(reason="Another reason.")
        self.assertEqual((code, json.loads(out)["reason"]), (0, WHY))
        self.assertIn("nothing was changed", err)
        self.assertEqual((self.tip(), self.pull()), before)
        self.assert_refused("already released", f"`workq pause {self.claim.task} --maintainer",
                            options=["--pause"])

    def test_a_worker_that_takes_the_expired_claim_first_keeps_it(self):
        self.start(recorded=False, expired=True)
        submit = Queue.submit

        def late(queue, *args):
            self.new = self.retake()
            return submit(queue, *args)
        with mock.patch.object(Queue, "submit", late):
            code, _, err = self.reject()
        self.assertEqual(code, 1)
        self.assertIn("(carol), not", err)
        self.assertEqual(self.record(), self.new)
        self.assertEqual((self.pull()["state"], self.pull()["comments"]), ("OPEN", []))

    def test_a_task_that_moves_on_while_the_pull_request_is_closed(self):
        self.start()
        close = PullRequests.close

        def slow(pulls, number):
            close(pulls, number)
            self.queue.reject(self.claim.task, self.claim.attempt, 7, "Released elsewhere.")
            self.new = self.retake()
        with mock.patch.object(PullRequests, "close", slow):
            code, _, err = self.reject()
        self.assertEqual(code, 1)
        self.assertIn("no longer submitted as PR 7", err)
        self.assertEqual(self.record(), self.new)

    def test_a_lost_race_is_retried(self):
        self.start()
        publish, lost = Queue._publish, []

        def losing(queue, *args):
            if not lost:
                lost.append(True)
                raise LostRace("somebody else was first")
            return publish(queue, *args)
        with mock.patch.object(Queue, "_publish", losing):
            self.assertEqual(self.reject()[0], 0)
        self.assert_rejected()
