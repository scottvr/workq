"""`workq revise`, and answering a change request with `workq submit`."""
import io
import json
import sys
import unittest
from unittest import mock

from tests import test_choosing, test_submitting
from tests.repos import git, link_program
from tests.test_watching import Clock
from workq import watching
from workq.claims import Claim
from workq.github import GitHubError, PullRequests

FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
state_path = here / "gh.json"
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
if not state_path.exists():
    sys.exit("To get started with GitHub CLI, please run: gh auth login")
pulls = json.loads(state_path.read_text())

def save():
    state_path.write_text(json.dumps(pulls))

def options(start):
    opts, i = {{}}, start
    while i < len(args):
        if args[i].startswith("--"):
            key = args[i]
            if i + 1 < len(args) and not args[i + 1].startswith("--"):
                opts[key] = args[i + 1]
                i += 2
            else:
                opts[key] = True
                i += 1
        else:
            i += 1
    return opts

if args[:2] == ["pr", "list"]:
    opts = options(2)
    wanted = opts.get("--state", "open")
    fields = opts["--json"].split(",")
    rows = []
    for pull in pulls:
        actual = pull.get("state", "OPEN").lower()
        if wanted != "all" and actual != wanted:
            continue
        if "--head" in opts and pull["headRefName"] != opts["--head"]:
            continue
        row = {{}}
        for field in fields:
            if field in ("number", "headRefName", "baseRefName"):
                row[field] = pull.get(field, "trunk" if field == "baseRefName" else None)
            elif field == "state":
                row[field] = pull.get("state", "OPEN").upper()
            elif field == "mergedAt":
                row[field] = pull.get("mergedAt")
            elif field == "isCrossRepository":
                row[field] = pull.get("isCrossRepository", False)
            else:
                sys.exit("unexpected list field " + field)
        rows.append(row)
    print(json.dumps(rows))
elif args[:2] == ["pr", "view"]:
    number = int(args[2])
    pull = next((p for p in pulls if p["number"] == number), None)
    if pull is None:
        sys.exit("Could not resolve to a PullRequest")
    opts = options(3)
    fields = opts["--json"]
    if "statusCheckRollup" in fields:
        print(json.dumps({{"statusCheckRollup": [],
                          "author": {{"login": pull.get("author", "bob")}},
                          "comments": [], "reviews": []}}))
    else:
        comments = [{{"body": body, "author": {{"login": pull.get("author", "bob")}},
                      "authorAssociation": "OWNER", "createdAt": "2026-01-05T12:00:00Z",
                      "url": "https://example.invalid/comment", "id": index + 1}}
                     for index, body in enumerate(pull.get("comments", []))]
        print(json.dumps({{"number": pull["number"], "state": pull.get("state", "OPEN").upper(),
                          "baseRefName": pull.get("baseRefName", "trunk"),
                          "headRefName": pull["headRefName"], "isCrossRepository": False,
                          "comments": comments}}))
elif args[:2] == ["pr", "comment"]:
    number = int(args[2])
    pull = next((p for p in pulls if p["number"] == number), None)
    if pull is None:
        sys.exit("Could not resolve to a PullRequest")
    body = sys.stdin.read()
    pull.setdefault("comments", []).append(body)
    save()
elif args[0] == "api":
    if "/collaborators/" in args[1]:
        sys.exit("HTTP 404")
    # No inline review comments or formal reviews in this fixture.
else:
    sys.exit("unexpected: " + repr(args))
"""


class RevisingTest(test_submitting.SubmittingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)
        (self.bin / "gh.json").write_text("[]")

    def pulls_state(self, pulls):
        (self.bin / "gh.json").write_text(json.dumps(pulls))

    def pull(self, number=12):
        return next(p for p in json.loads((self.bin / "gh.json").read_text())
                    if p["number"] == number)

    def add_pull(self, *, number=12, state="OPEN", author="bob", branch=None, comments=()):
        pulls = json.loads((self.bin / "gh.json").read_text())
        pulls = [p for p in pulls if p["number"] != number]
        pulls.append({"number": number, "state": state, "headRefName": branch or self.claim.branch,
                      "baseRefName": "trunk", "mergedAt": None, "isCrossRepository": False,
                      "author": author, "comments": list(comments)})
        self.pulls_state(pulls)

    def set_pull_state(self, state, number=12):
        pulls = json.loads((self.bin / "gh.json").read_text())
        next(p for p in pulls if p["number"] == number)["state"] = state
        self.pulls_state(pulls)

    def start_submitted(self, *, author="bob"):
        claim = self.write(self.start(), state="submitted", pr=12)
        self.claim = claim
        self.add_pull(author=author)
        return claim

    def revise(self, reason, number=12):
        return self.workq("revise", str(number), "--reason", reason)

    def record(self):
        return self.queue.load().claims[self.claim.task]

    def comments(self, number=12):
        return self.pull(number).get("comments", [])

    def test_revise_records_request_comments_and_shows_in_status_and_watch(self):
        claim = self.start_submitted()
        reason = ("Please rename the parser field and keep the old spelling as an alias. " * 6).strip()
        code, out, err = self.revise(reason)
        self.assertEqual((code, err), (0, ""))
        record = self.record()
        self.assertEqual(json.loads(out), json.loads(record.to_json()))
        self.assertEqual((record.state, record.pr), ("submitted", 12))
        self.assertEqual((record.revise.reason, record.revise.answered), (reason, False))
        self.assertIn(reason, self.comments()[0])

        code, status, err = self.workq("status")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("changes requested", status)
        self.assertIn(reason, status)
        data = json.loads(self.workq("status", "--json")[1])
        entry = next(item for item in data["tasks"] if item["task"] == claim.task)
        self.assertEqual(entry["changes_requested"], reason)
        self.assertEqual(entry["claim"]["revise"]["reason"], reason)

        code, watched, err = self.workq("watch", "--worker", "bob", "--once")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(reason, watched)
        events = [json.loads(line) for line in self.workq(
            "watch", "--worker", "bob", "--once", "--json")[1].splitlines()]
        [revise_event] = [event for event in events if event["event"] == "revise"]
        self.assertEqual((revise_event["reason"], revise_event["pr"]), (reason, 12))

    def test_worker_submit_answers_and_a_second_request_works(self):
        claim = self.start_submitted()
        first = "Please fix the first issue."
        self.assertEqual(self.revise(first)[0], 0)
        old_id = self.record().revise.id

        self.work("followup.py")
        code, out, err = self.submit("Addressed the first request.\n")
        self.assertEqual((code, err), (0, ""))
        record = self.record()
        self.assertEqual(json.loads(out), json.loads(record.to_json()))
        self.assertEqual((record.state, record.revise.id, record.revise.answered),
                         ("submitted", old_id, True))
        self.assertEqual(git(self.remote, "rev-parse", claim.branch),
                         git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(len(self.comments()), 1)
        self.assertNotIn("changes requested", self.workq("status")[1])
        self.assertNotIn(first, self.workq("watch", "--worker", "bob", "--once")[1])

        second = "Now rename the followup file."
        code, out, err = self.revise(second)
        self.assertEqual((code, err), (0, ""))
        record = self.record()
        self.assertEqual((record.state, record.revise.reason, record.revise.answered),
                         ("submitted", second, False))
        self.assertNotEqual(record.revise.id, old_id)
        self.assertEqual(len(self.comments()), 2)
        self.assertIn(second, self.comments()[1])
        self.assertIn(second, self.workq("watch", "--worker", "bob", "--once")[1])

        self.work("last.py")
        code, out, err = self.submit("")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.record().revise.answered)

    def test_revise_refuses_when_no_claim_record_names_the_pull_request(self):
        self.add_pull(number=99, branch="workq/wq-0000000a/at-0000000a")
        before = self.tip()
        code, out, err = self.revise("Please fix.", 99)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no claim record names PR 99", err)
        self.assertEqual(self.tip(), before)
        self.assertEqual(self.comments(99), [])

    def test_revise_refuses_merged_or_closed_pull_requests(self):
        self.start_submitted()
        for state, word in (("MERGED", "merged"), ("CLOSED", "closed")):
            with self.subTest(state):
                self.set_pull_state(state)
                before = self.tip()
                code, out, err = self.revise("Please fix.")
                self.assertEqual((code, out), (1, ""))
                self.assertIn(word, err)
                self.assertEqual(self.tip(), before)
                self.assertEqual(self.comments(), [])

    def test_revise_refuses_a_record_that_is_not_submitted(self):
        claim = self.start()
        self.add_pull(number=12)
        self.write(claim, state="paused", pr=12, reason="Stopped.")
        code, out, err = self.revise("Please fix.")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("not submitted", err)
        self.assertEqual(self.comments(), [])

    def test_a_failure_after_commenting_does_not_comment_twice(self):
        self.start_submitted()
        real = PullRequests.comment

        def comment_then_fail(pulls, number, body):
            real(pulls, number, body)
            raise GitHubError("comment response lost")

        with mock.patch.object(PullRequests, "comment", comment_then_fail):
            code, out, err = self.revise("Please fix the name.")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("comment response lost", err)
        self.assertEqual(len(self.comments()), 1)
        revision_id = self.record().revise.id

        code, out, err = self.revise("Please fix the name.")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(self.comments()), 1)
        self.assertEqual((self.record().revise.id, self.record().revise.answered),
                         (revision_id, False))

    def test_watch_repeats_until_answered_and_stops_after(self):
        self.start_submitted()
        reason = "Please change this before I merge."
        self.assertEqual(self.revise(reason)[0], 0)
        clock = Clock(interrupt=2)
        with (mock.patch.object(watching, "time", clock),
              mock.patch.object(watching, "_now", lambda: clock.now)):
            code, out, err = self.workq("watch", "--worker", "bob")
        self.assertEqual((code, err), (130, ""))
        self.assertGreaterEqual(out.count(reason), 2)

        clock = Clock(actions={1: lambda: self.queue.answer_revision(
            self.claim.task, self.claim.attempt, 12)}, interrupt=2)
        with (mock.patch.object(watching, "time", clock),
              mock.patch.object(watching, "_now", lambda: clock.now)):
            code, out, err = self.workq("watch", "--worker", "bob")
        self.assertEqual((code, err), (130, ""))
        self.assertEqual(out.count(reason), 1)

    def test_old_records_load_and_new_field_round_trips(self):
        claim = self.start_submitted()
        old = json.loads(claim.to_json())
        old.pop("revise", None)
        loaded = Claim.from_json(json.dumps(old))
        self.assertIsNone(loaded.revise)
        self.assertEqual(json.loads(loaded.to_json()), old)

        self.assertEqual(self.revise("Update the docs.")[0], 0)
        record = self.record()
        again = Claim.from_json(record.to_json())
        self.assertEqual(again.revise, record.revise)
        self.assertEqual(again.revise.id, record.revise.id)
        self.assertFalse(again.revise.answered)


if __name__ == "__main__":
    unittest.main()
