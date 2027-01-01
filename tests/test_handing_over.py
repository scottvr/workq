"""`workq handover`, and the attempt that continues, against a local remote and a stand-in `gh`."""
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from workq import summary
from workq.claims import Claim, Queue
from workq.handing_over import describe
from workq.github import GitHubError
from workq.working import prompt

FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
if args[:2] == ["api", "user"]:
    print(json.dumps({{"login": "carol"}}) if "--jq" not in args else "carol")
    sys.exit()
if args[0] == "api":
    sys.exit()  # no comments or reviews
pulls = json.loads((here / "gh.json").read_text())
options = dict(zip(args[2::2], args[3::2]))
def save():
    (here / "gh.json").write_text(json.dumps(pulls))
def one():
    [pull] = [pull for pull in pulls if str(pull["number"]) == args[2]]
    return pull
if args[:2] == ["pr", "list"]:
    state, head = options.get("--state", "open").upper(), options.get("--head")
    every = {{"isCrossRepository": False, "mergedAt": None}}
    print(json.dumps([{{name: {{**every, **pull}}.get(name)
                       for name in options["--json"].split(",")}}
                      for pull in pulls if state in ("ALL", pull["state"])
                      and head in (None, pull["headRefName"])]))
elif args[:2] == ["pr", "view"]:
    options = dict(zip(args[3::2], args[4::2]))
    print(json.dumps({{"isCrossRepository": False, **one()}}))
elif args[:2] == ["pr", "comment"]:
    one()["comments"].append({{"body": sys.stdin.read()}})
    save()
elif args[:2] == ["pr", "close"]:
    one()["state"] = "CLOSED"
    save()
elif args[:2] == ["pr", "create"]:
    number = max(pull["number"] for pull in pulls) + 1
    pulls.append({{"number": number, "state": "OPEN", "headRefName": options["--head"],
                  "baseRefName": options["--base"], "body": sys.stdin.read(), "comments": []}})
    save()
    print(f"https://example.invalid/o/r/pull/{{number}}")
else:
    sys.exit(f"unexpected: {{args}}")
"""

WHY = "Its worker is away."
ASKED = "Shorten the title.\n\nAnd test it."


class HandingOver(test_choosing.ChoosingTest):
    """A submitted task, and what to do with it. The tests are in the classes below."""

    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)

    def submitted(self, *, asked=ASKED, work="parser.py"):
        """Give bob a task with work on its branch, submitted as PR 7."""
        base = self.tasks("- [ ] Parse.")
        self.old = self.hold("Parse.", base=base)
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        git(self.repo, "checkout", "--quiet", "-b", self.old.branch, base)
        (self.repo / work).write_text("work by bob\n", newline="\n")
        git(self.repo, "add", work)
        git(self.repo, "commit", "--quiet", "-m", "Work by bob")
        git(self.repo, "push", "--quiet", "origin", self.old.branch)
        git(self.repo, "checkout", "--quiet", "--detach")
        self.write(self.old, state="submitted", pr=7)
        (self.bin / "gh.json").write_text(json.dumps([{
            "number": 7, "state": "OPEN", "baseRefName": "trunk",
            "headRefName": self.old.branch, "comments": []}]))
        if asked:
            self.queue.revise(7, asked)

    def handover(self, *options):
        return self.workq("handover", "7", "--reason", WHY, *options)

    def record(self):
        return self.queue.load().claims[self.old.task]

    def on_github(self):
        return {pull["number"]: pull for pull in json.loads((self.bin / "gh.json").read_text())}

    def started(self, worker="alice"):
        code, out, err = self.workq("start", "--worker", worker, self.old.task)
        self.assertEqual(code, 0, err)
        return Path(out.strip()), err

    def submit(self, folder):
        claim = self.record()
        repo, self.repo = self.repo, folder  # `workq` runs in it
        try:
            with mock.patch("sys.stdin", io.StringIO("Done.\n")):
                return self.workq("submit", claim.task, "--attempt", claim.attempt)
        finally:
            self.repo = repo


class HandingOverTest(HandingOver):
    def test_the_task_is_freed_and_held_and_the_pull_request_stays_open(self):
        self.submitted()
        code, out, err = self.handover("--for", "alice")
        self.assertEqual((code, err), (0, ""))
        record = self.record()
        self.assertEqual(json.loads(out), json.loads(record.to_json()))
        self.assertEqual((record.state, record.revise), ("released", None))
        self.assertTrue(record.handed_over)
        self.assertEqual(record.continues.to_data(), {
            "attempt": self.old.attempt, "worker": "bob", "pr": 7, "reason": WHY, "by": "carol",
            "changes": ASKED})
        pull = self.on_github()[7]
        self.assertEqual(pull["state"], "OPEN")
        self.assertIn(WHY, pull["comments"][-1]["body"])
        code, out, _ = self.workq("status")
        self.assertIn("handed over by carol", out)
        self.assertIn("held for alice", out)
        self.assertNotIn("is open, but it is not from", out)
        self.assertEqual(Claim.from_json(record.to_json()), record)
        self.assertIn("handed over by carol", self.workq("watch", "--once")[1])
        self.assertIn("handed over PR 7", self.workq("who")[1])

    def test_it_can_be_run_again(self):
        self.submitted()
        with mock.patch.object(Queue, "hand_over", side_effect=GitHubError("crash")):
            self.assertEqual(self.handover()[0], 1)
        self.assertEqual(self.record().state, "submitted")
        self.assertEqual(self.handover()[0], 0)
        comments = len(self.on_github()[7]["comments"])
        tip = self.tip()
        code, _, err = self.handover()
        self.assertEqual(code, 0)
        self.assertIn("already handed over", err)
        self.assertEqual((len(self.on_github()[7]["comments"]), self.tip()), (comments, tip))

    def test_a_closed_pull_request_is_refused(self):
        self.submitted(asked=None)
        pull = self.on_github()[7]
        (self.bin / "gh.json").write_text(json.dumps([{**pull, "state": "CLOSED"}]))
        before = self.tip()
        code, _, err = self.handover()
        self.assertEqual(code, 1)
        self.assertIn("is closed", err)
        self.assertEqual(self.tip(), before)

    def test_the_next_worker_continues_and_the_old_pull_request_is_closed_last(self):
        self.submitted()
        self.assertEqual(self.handover("--for", "alice")[0], 0)
        folder, err = self.started()
        self.assertEqual((folder / "parser.py").read_text(), "work by bob\n")
        for part in ("continues PR #7", "checked by somebody else", "And test it."):
            self.assertIn(part, err)
        claim = self.record()
        self.assertEqual(claim.continues.attempt, self.old.attempt)
        self.assertIn("Work by bob", git(folder, "log", "--format=%s"))
        continued = describe(self.queue, claim)
        self.assertIn("> This task continues PR #7",
                      prompt(claim, folder, command="workq", continued=continued))
        self.assertIn("And test it.", self.workq("show", self.old.task)[1])
        self.assertEqual(self.on_github()[7]["state"], "OPEN")
        code, _, err = self.submit(folder)
        self.assertEqual(code, 0, err)
        pulls = self.on_github()
        self.assertIn("Continues #7.", pulls[8]["body"])
        self.assertEqual(pulls[7]["state"], "CLOSED")
        self.assertEqual(pulls[7]["comments"][-1]["body"], "Continued in #8.")

    def test_a_handover_can_be_taken_back_until_somebody_claims_the_task(self):
        self.submitted()
        self.assertEqual(self.handover()[0], 0)
        with mock.patch.object(Queue, "withdraw_handover", side_effect=GitHubError("crash")):
            self.assertEqual(self.workq("reject", "7", "--reason", "No good.")[0], 1)
        code, _, err = self.workq("reject", "7", "--reason", "No good.")
        self.assertEqual(code, 0, err)
        record = self.record()
        self.assertEqual((record.state, record.reason, record.continues),
                         ("released", "No good.", None))
        self.assertEqual(self.on_github()[7]["state"], "CLOSED")
        rejections = [comment for comment in self.on_github()[7]["comments"]
                      if comment["body"].startswith("Rejected: No good.")]
        self.assertEqual(len(rejections), 1)
        folder, _ = self.started()
        self.assertFalse((folder / "parser.py").exists())

    def test_a_claimed_handover_cannot_be_taken_back(self):
        self.submitted()
        self.assertEqual(self.handover()[0], 0)
        self.started()
        before = self.tip(), self.on_github()
        code, _, err = self.workq("reject", "7", "--reason", "No good.")
        self.assertEqual(code, 1)
        self.assertIn("now belongs to", err)
        self.assertEqual((self.tip(), self.on_github()), before)

    def test_a_deleted_branch_is_fetched_from_the_pull_request(self):
        self.submitted()
        self.assertEqual(self.handover()[0], 0)
        git(self.remote, "update-ref", "refs/pull/7/head", self.old.branch)
        git(self.remote, "update-ref", "-d", f"refs/heads/{self.old.branch}")
        folder, err = self.started()
        self.assertEqual((folder / "parser.py").read_text(), "work by bob\n")
        self.assertIn("merges its work", err)

    def test_work_that_cannot_be_fetched_does_not_block_the_task(self):
        self.submitted()
        self.assertEqual(self.handover()[0], 0)
        git(self.remote, "update-ref", "-d", f"refs/heads/{self.old.branch}")
        folder, err = self.started()
        self.assertIn("cannot be fetched", err)
        self.assertFalse((folder / "parser.py").exists())
        continued = describe(self.queue, self.record())
        for text in (err, prompt(self.record(), folder, command="workq", continued=continued),
                     self.workq("show", self.old.task)[1]):
            self.assertIn("does not have it", text)
            self.assertNotIn("merges its work", text)

    def test_a_conflict_is_left_for_the_worker(self):
        self.submitted(work="a file \u00fc.py")
        self.assertEqual(self.handover()[0], 0)
        self.push("trunk", "a file \u00fc.py", "work on trunk\n")
        folder, err = self.started()
        self.assertIn("conflicts in a file \u00fc.py: ", err)
        self.assertIn("<<<<<<<", (folder / "a file \u00fc.py").read_text(encoding="utf-8"))
        # Starting again changes nothing in the checkout.
        before = git(folder, "status", "--porcelain")
        self.started()
        self.assertEqual(git(folder, "status", "--porcelain"), before)

    def test_the_old_pull_request_does_not_keep_an_expired_claim_from_being_taken(self):
        self.submitted()
        self.assertEqual(self.handover()[0], 0)
        self.queue.claim(self.queue.load(), ["Work"], "Parse.", self.record().base, "dave",
                         target="trunk")
        self.write(self.record(), expires_at=test_choosing.LONG_AGO)
        self.assertEqual([task.text for task in self.survey().eligible], ["Parse."])

    def test_it_is_not_a_rejection_of_the_first_worker(self):
        self.submitted()
        self.assertEqual(self.handover()[0], 0)
        code, out, err = self.workq("claim", "--worker", "bob")
        self.assertEqual(code, 0, err)
        history = self.queue.history(self.queue.load(), self.old.task)
        [first, _] = summary._attempts(history, datetime.now(timezone.utc))
        self.assertEqual((first.worker, first.released, first.rejected), ("bob", True, False))
