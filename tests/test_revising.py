"""`workq revise`, and answering a change request with `workq submit`."""
import io
import json
import sys
import unittest
from unittest import mock

from tests import test_choosing, test_submitting
from tests.repos import git, link_program
from tests.test_watching import Clock
from workq import submitting, watching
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

    def answer(self):
        """Submit, naming the change request that is open now."""
        return self.submit("", "--answers", self.record().revise.id)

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
        code, out, err = self.answer()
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
        code, out, err = self.answer()
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.record().revise.answered)

    def test_submit_shows_an_open_request_and_changes_nothing_unless_it_is_named(self):
        claim = self.start_submitted()
        reason = "Rename the field.\n\nKeep the old spelling as an alias."
        self.assertEqual(self.revise(reason)[0], 0)
        request = self.record().revise.id
        self.work("unrelated.py")
        command = f"workq submit {claim.task} --attempt {claim.attempt} --answers {request}"
        for options in ((), ("--answers", "rv-00000000"), ("--answers", "")):
            with self.subTest(options):
                err = self.assert_refused(reason, *options)
                self.assertIn(f"PR 12 has an open change request, {request}", err)
                self.assertIn(command, err)
                self.assertIn("nothing was changed", err)
                self.assertFalse(self.record().revise.answered)

        code, out, err = self.submit("", "--answers", request)
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.record().revise.answered)

        code, out, err = self.submit("", "--answers", request)
        self.assertEqual(code, 0)
        self.assertIn("already submitted", err)

    def test_an_older_id_does_not_answer_a_newer_request(self):
        self.start_submitted()
        self.assertEqual(self.revise("First change.")[0], 0)
        first = self.record().revise.id
        self.assertEqual(self.revise("Second change.")[0], 0)  # the worker has only seen the first
        second = self.record().revise.id
        self.work("first.py")
        err = self.assert_refused("Second change.", "--answers", first)
        self.assertIn(f"'{first}' is not the open change request", err)
        self.assertIn(f"--answers {second}", err)

        self.assertEqual(self.submit("", "--answers", second)[0], 0)
        self.assertEqual(self.revise("Third change.")[0], 0)
        self.assert_refused("Third change.", "--answers", second)  # answered, and now older
        self.assertFalse(self.record().revise.answered)

    def test_answering_a_request_that_was_never_made_is_refused(self):
        claim = self.start()
        self.assert_refused("has no change request 'rv-00000000'", "--answers", "rv-00000000")
        self.write(claim, state="submitted", pr=12)
        self.add_pull()
        self.assert_refused("has no change request 'rv-00000000'", "--answers", "rv-00000000")

    def test_watch_names_the_request_to_answer(self):
        self.start_submitted()
        self.assertEqual(self.revise("Fix it.")[0], 0)
        self.assertIn(f"request {self.record().revise.id}): Fix it.",
                      self.workq("watch", "--worker", "bob", "--once")[1])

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
        [stored] = json.loads((self.bin / "gh.json").read_text())
        stored["comments"] = [stored["comments"][0].replace("\n", "\r\n").rstrip("\r\n")]
        self.pulls_state([stored])

        code, out, err = self.revise("Please fix the name.")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(self.comments()), 1)
        self.assertEqual((self.record().revise.id, self.record().revise.answered),
                         (revision_id, False))

    def test_watch_prints_once_per_id_and_once_mode_keeps_showing_until_answered(self):
        self.start_submitted()
        reason = "Please change this before I merge."
        self.assertEqual(self.revise(reason)[0], 0)
        for _ in range(2):
            code, watched, err = self.workq("watch", "--worker", "bob", "--once")
            self.assertEqual((code, err), (0, ""))
            self.assertIn(reason, watched)
        clock = Clock(interrupt=2)
        with (mock.patch.object(watching, "time", clock),
              mock.patch.object(watching, "_now", lambda: clock.now)):
            code, out, err = self.workq("watch", "--worker", "bob")
        self.assertEqual((code, err), (130, ""))
        self.assertEqual(out.count(reason), 1)

        clock = Clock(actions={1: lambda: self.queue.answer_revision(
            self.claim.task, self.claim.attempt, 12)}, interrupt=2)
        with (mock.patch.object(watching, "time", clock),
              mock.patch.object(watching, "_now", lambda: clock.now)):
            code, out, err = self.workq("watch", "--worker", "bob")
        self.assertEqual((code, err), (130, ""))
        self.assertEqual(out.count(reason), 1)

    def test_watch_prints_a_new_request_id_once_when_it_arrives(self):
        self.start_submitted()
        first, second = "First change.", "Second change."
        self.assertEqual(self.revise(first)[0], 0)
        clock = Clock(actions={1: lambda: self.revise(second)}, interrupt=2)
        with (mock.patch.object(watching, "time", clock),
              mock.patch.object(watching, "_now", lambda: clock.now)):
            code, out, err = self.workq("watch", "--worker", "bob")
        self.assertEqual((code, err), (130, ""))
        lines = [line for line in out.splitlines() if second in line]
        self.assertEqual(len(lines), 1)
        self.assertIn(first, lines[0])

    def test_a_second_request_before_an_answer_keeps_both_texts_with_a_new_id(self):
        self.start_submitted()
        first, second = "First change.", "Second change."
        self.assertEqual(self.revise(first)[0], 0)
        first_id = self.record().revise.id
        self.assertEqual(self.revise(second)[0], 0)
        record = self.record()
        self.assertNotEqual(record.revise.id, first_id)
        self.assertEqual(record.revise.reason, f"{first}\n\n{second}")
        self.assertIn(first, self.workq("watch", "--worker", "bob", "--once")[1])
        self.assertIn(second, self.workq("watch", "--worker", "bob", "--once")[1])
        comments = len(self.comments())

        self.assertEqual(self.revise(second)[0], 0)
        self.assertEqual(self.record().revise.id, record.revise.id)
        self.assertEqual(self.record().revise.reason, f"{first}\n\n{second}")
        self.assertEqual(len(self.comments()), comments)

    def test_a_new_request_during_submit_is_left_pending(self):
        claim = self.start_submitted()
        self.assertEqual(self.revise("First change.")[0], 0)
        first_id = self.record().revise.id
        self.work("next.py")
        real_push = submitting._Checkout.push

        def push_and_request(checkout, branch):
            real_push(checkout, branch)
            self.queue.revise(12, "Second change during push.")

        with mock.patch.object(submitting._Checkout, "push", push_and_request):
            code, out, err = self.answer()
        self.assertEqual(code, 0)
        self.assertIn("still pending", err)
        record = self.record()
        self.assertIn("Second change during push.", err)
        self.assertIn(f"--answers {record.revise.id}", err)
        self.assertEqual(record.state, "submitted")
        self.assertFalse(record.revise.answered)
        self.assertNotEqual(record.revise.id, first_id)
        self.assertEqual(record.revise.reason, "First change.\n\nSecond change during push.")

    def test_submit_pending_does_not_read_description_stdin(self):
        self.start_submitted()
        self.assertEqual(self.revise("Fix it.")[0], 0)
        self.work("last.py")

        class NoRead(io.StringIO):
            def read(self, *args):
                raise AssertionError("stdin should not be read")

        with mock.patch("sys.stdin", NoRead()):
            code, out, err = self.workq("submit", self.claim.task, "--attempt",
                                        self.claim.attempt, "--answers",
                                        self.record().revise.id)
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.record().revise.answered)

    def test_unknown_fields_inside_revise_survive_an_answer(self):
        claim = self.start_submitted()
        self.assertEqual(self.revise("Fix it.")[0], 0)
        record = self.record()
        path = f".workq/claims/{claim.task}.json"
        data = json.loads(record.to_json())
        data["revise"]["future"] = {"kept": [1, 2]}
        self.push("work-queue", path, json.dumps(data, indent=2) + "\n")
        loaded = self.queue.load().claims[claim.task]
        self.assertEqual(loaded.revise.unknown, {"future": {"kept": [1, 2]}})
        self.work("after.py")
        self.assertEqual(self.answer()[0], 0)
        saved = json.loads(git(self.remote, "show", f"work-queue:{path}"))
        self.assertEqual(saved["revise"]["future"], {"kept": [1, 2]})
        self.assertTrue(saved["revise"]["answered"])

    def test_a_record_has_a_request_only_once_changes_are_requested(self):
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
