"""`workq watch`, with a clock that moves only when it sleeps."""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import test_choosing
from tests.repos import commit_file, git, link_program
from workq import watching
from workq.claims import Revision

START = datetime(2026, 1, 5, 12, 0, 0, tzinfo=timezone.utc)

WATCH_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
if not (here / "gh.json").exists():
    sys.exit("To get started with GitHub CLI, please run: gh auth login")
pulls = json.loads((here / "gh.json").read_text())
with (here / "calls.log").open("a") as log:
    log.write(" ".join(args) + "\\n")
options = {{args[i]: args[i + 1] for i in range(len(args) - 1) if args[i].startswith("--")}}
if args[:2] == ["pr", "list"]:
    state = options["--state"]
    fields = options["--json"].split(",")
    rows = []
    for pull in pulls:
        actual = pull["state"].lower()
        if state != "all" and actual != state:
            continue
        row = {{}}
        for name in fields:
            if name == "number":
                row[name] = pull["number"]
            elif name == "headRefName":
                row[name] = pull["headRefName"]
            elif name == "state":
                row[name] = actual.upper()
            elif name == "mergedAt":
                row[name] = pull.get("mergedAt")
            elif name == "isCrossRepository":
                row[name] = pull.get("isCrossRepository", False)
            else:
                sys.exit("unexpected list field " + name)
        rows.append(row)
    print(json.dumps(rows))
elif args[:2] == ["pr", "view"]:
    number = int(args[2])
    pull = next((pull for pull in pulls if pull["number"] == number), None)
    if pull is None:
        sys.exit("no such pull request")
    if options["--json"] == "statusCheckRollup":
        print(json.dumps({{"statusCheckRollup": pull.get("checks", [])}}))
    elif options["--json"] == "statusCheckRollup,comments,reviews,author,mergeable":
        print(json.dumps({{"statusCheckRollup": pull.get("checks", []),
                          "author": {{"login": pull.get("author", "bobhub")}},
                          "comments": pull.get("comments", []),
                          "reviews": pull.get("reviews", []),
                          "mergeable": pull.get("mergeable")}}))
    else:
        sys.exit("unexpected view fields " + options["--json"])
elif args[0] == "api" and "/comments?since=" in args[1]:
    one = args[1].split("/")[-2]
    for pull in pulls:
        if one in ("pulls", str(pull["number"])):
            for record in pull.get("inline", []):
                print(json.dumps(record))
elif args[0] == "api" and "/collaborators/" in args[1]:
    user = args[1].split("/")[-2]
    if user == "nobody-knows":
        sys.exit("HTTP 404")
    print(json.dumps({{"permission": "write" if user == "lead" else "read"}}))
elif args[0] == "api" and args[1].endswith("/reviews?per_page=100"):
    number = int(args[1].split("/")[-2])
    for pull in pulls:
        if pull["number"] == number:
            for record in pull.get("review_records", []):
                print(json.dumps(record))
else:
    sys.exit("unexpected gh call " + repr(args))
"""


class Clock:
    """A clock that moves only when `sleep` is called. `actions` run after a sleep."""

    def __init__(self, actions=None, interrupt=1):
        self.now = START
        self.slept = []
        self.actions = actions or {}
        self.interrupt = interrupt

    def sleep(self, seconds):
        self.slept.append(seconds)
        n = len(self.slept)
        action = self.actions.get(n)
        if action:
            action()
        self.now += timedelta(seconds=seconds)
        if n >= self.interrupt:
            raise KeyboardInterrupt


class WatchRepo(test_choosing.ChoosingTest):
    """A repo, a stand-in `gh` and a clock, for `workq watch`."""

    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", WATCH_GH)
        self.prs()

    def prs(self, *pulls):
        (self.bin / "gh.json").write_text(json.dumps(list(pulls)))

    def set_pr(self, number, **changes):
        pulls = json.loads((self.bin / "gh.json").read_text())
        pull = next((pull for pull in pulls if pull["number"] == number), None)
        if pull is None:
            pull = {"number": number, "headRefName": f"workq/wq-0000000{number}/at-0000000{number}",
                    "state": "OPEN", "mergedAt": None, "isCrossRepository": False,
                    "checks": []}
            pulls.append(pull)
        pull.update(changes)
        (self.bin / "gh.json").write_text(json.dumps(pulls))

    def watch(self, clock, *options):
        with (mock.patch.object(watching, "time", clock),
              mock.patch.object(watching, "_now", lambda: clock.now)):
            return self.workq("watch", *options)

    def lines(self, out):
        return out.splitlines()


class WatchTest(WatchRepo):
    def test_summary_then_a_published_task_and_json(self):
        self.tasks("- [ ] One.")
        clock = Clock({1: lambda: self.tasks("- [ ] One.", "- [ ] Two.")}, interrupt=2)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith(START.strftime("%Y-%m-%dT%H:%M:%SZ")))
        self.assertIn("watching target trunk", lines[0])
        self.assertIn("1 tasks", lines[0])
        self.assertIn("published:", lines[1])
        self.assertIn("Two.", lines[1])
        self.assertEqual(clock.slept, [60, 60])

        self.tasks("- [ ] One.")
        clock = Clock({1: lambda: self.tasks("- [ ] One.", "- [ ] Two.")}, interrupt=2)
        code, out, err = self.watch(clock, "--json", "--every", "15")
        self.assertEqual((code, err), (130, ""))
        objects = [json.loads(line) for line in self.lines(out)]
        self.assertEqual([obj["event"] for obj in objects], ["summary", "published"])
        self.assertEqual(objects[0]["target"], "trunk")
        self.assertEqual(objects[0]["total"], 1)
        self.assertEqual(objects[1]["text"], "Two.")
        self.assertEqual(objects[1]["time"], (START + timedelta(seconds=15)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"))
        self.assertEqual(clock.slept, [15, 15])

    def test_claimed_submitted_paused_and_released(self):
        self.tasks("- [ ] One.")
        holder = {}

        def claim():
            holder["claim"] = self.hold("One.")

        def submit():
            holder["claim"] = self.write(holder["claim"], state="submitted", pr=12)

        def pause():
            holder["claim"] = self.write(holder["claim"], state="paused", reason="Out of budget.")

        def release():
            holder["claim"] = self.write(holder["claim"], state="released", reason="Try again.")

        clock = Clock({1: claim, 2: submit, 3: pause, 4: release}, interrupt=5)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 5)
        self.assertIn("claimed:", lines[1])
        self.assertIn("by bob", lines[1])
        self.assertIn("submitted:", lines[2])
        self.assertIn("PR 12", lines[2])
        self.assertIn("paused:", lines[3])
        self.assertIn("Out of budget.", lines[3])
        self.assertIn("released:", lines[4])
        self.assertIn("Try again.", lines[4])

    def test_two_claim_changes_between_two_looks(self):
        self.tasks("- [ ] One.")
        claim = self.hold("One.")

        def two_changes():
            self.write(claim, state="submitted", pr=12)
            self.write(claim, state="paused", reason="Two at once.")

        clock = Clock({1: two_changes}, interrupt=2)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 3)
        self.assertIn("submitted:", lines[1])
        self.assertIn("paused:", lines[2])
        self.assertIn("Two at once.", lines[2])

    def test_renewals_are_left_out(self):
        self.tasks("- [ ] One.")
        claim = self.hold("One.", now=START - timedelta(minutes=30))

        def renew():
            self.write(claim, expires_at=claim.expires_at + timedelta(hours=1))

        clock = Clock({1: renew}, interrupt=2)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        self.assertEqual(len(self.lines(out)), 1)

    def test_a_claim_that_expires(self):
        self.tasks("- [ ] One.")
        self.hold("One.", now=START - timedelta(minutes=59, seconds=30))
        clock = Clock(interrupt=2)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 2)
        self.assertIn("expired:", lines[1])
        self.assertIn("by bob", lines[1])

    def test_a_task_held(self):
        self.tasks("- [ ] One.")
        expires = (START + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

        def hold():
            self.config(json.dumps({
                "target": "trunk",
                "holds": [{"task": None, "heading": ["Work"], "text": "One.",
                           "for": "alice", "expires_at": expires}],
            }))

        clock = Clock({1: hold}, interrupt=2)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 2)
        self.assertIn("held:", lines[1])
        self.assertIn("for alice", lines[1])
        self.assertIn(expires, lines[1])

    def test_a_conflicting_submitted_pr_is_reported_plainly(self):
        self.tasks("- [ ] One.")
        claim = self.submitted(7, mergeable="CONFLICTING")
        code, events = self.once("--worker", "bob")
        self.assertEqual(code, 0)
        [conflict] = [event for event in events if event["event"] == "conflict"]
        self.assertEqual((conflict["pr"], conflict["task"]), (7, claim.task))
        code, out, err = self.watch(Clock(), "--worker", "bob", "--once")
        self.assertIn("conflicts with its target", out)
        self.assertIn("GitHub does not run checks on it until the conflict is solved", out)

    def test_a_conflict_is_reported_again_only_after_it_was_solved(self):
        self.tasks("- [ ] One.")
        self.submitted(7, mergeable="CONFLICTING")
        for between, times in (("UNKNOWN", 1), ("MERGEABLE", 2)):
            with self.subTest(between):
                self.set_pr(7, mergeable="CONFLICTING")
                clock = Clock({1: lambda: self.set_pr(7, mergeable=between),
                               2: lambda: self.set_pr(7, mergeable="CONFLICTING")}, interrupt=4)
                code, out, err = self.watch(clock)
                self.assertEqual((code, err), (130, ""))
                self.assertEqual(out.count("conflicts with its target"), times)

    def test_a_pull_request_merged(self):
        self.tasks("- [ ] One.")
        self.prs({"number": 7, "headRefName": "workq/wq-00000007/at-00000007",
                  "state": "OPEN", "mergedAt": None, "isCrossRepository": False, "checks": []})
        clock = Clock({1: lambda: self.set_pr(
            7, state="MERGED", mergedAt="2026-01-05T12:01:00Z")}, interrupt=2)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 2)
        self.assertIn("merged: PR 7 for wq-00000007", lines[1])

    def test_checks_finish_with_their_result(self):
        self.tasks("- [ ] One.")
        self.prs({"number": 7, "headRefName": "workq/wq-00000007/at-00000007",
                  "state": "OPEN", "mergedAt": None, "isCrossRepository": False,
                  "checks": [{"name": "tests", "status": "IN_PROGRESS", "conclusion": None}]})

        def finish():
            self.set_pr(7, checks=[
                {"name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"name": "lint", "status": "COMPLETED", "conclusion": "FAILURE"},
            ])

        clock = Clock({1: finish}, interrupt=2)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 2)
        self.assertIn("checks finished: PR 7", lines[1])
        self.assertIn("tests SUCCESS", lines[1])
        self.assertIn("lint FAILURE", lines[1])

    def test_sprint_opened_and_closed(self):
        self.tasks("- [ ] One.")
        self.tasks("- [ ] One.", branch="sprint/one")

        def open_sprint():
            self.config(json.dumps({"target": "sprint/one"}))

        def close_sprint():
            self.config(json.dumps({"target": None, "closing": "sprint/one"}))

        clock = Clock({1: open_sprint, 2: close_sprint}, interrupt=3)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 3)
        self.assertIn("sprint opened: sprint/one", lines[1])
        self.assertIn("sprint closed: sprint/one", lines[2])

    def test_an_outage_is_said_once_and_changes_meanwhile_are_not_missed(self):
        self.tasks("- [ ] One.")
        away = self.root / "away.git"
        queue = self.queue

        def break_remote():
            self.remote.rename(away)

        def publish_while_away():
            commit_file(away, "trunk", "TASKS.md", "## Work\n\n- [ ] One.\n\n- [ ] During.\n")

        def restore_remote():
            away.rename(self.remote)

        clock = Clock({1: break_remote, 2: publish_while_away, 3: restore_remote}, interrupt=4)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 4)
        self.assertIn("watching target trunk", lines[0])
        self.assertIn("outage:", lines[1])
        self.assertIn("recovered:", lines[2])
        self.assertIn("published:", lines[3])
        self.assertIn("During.", lines[3])
        self.assertEqual(sum("outage:" in line for line in lines), 1)
        self.assertEqual(clock.slept, [60, 60, 60, 60])

    def test_a_github_outage_is_said_once_and_queue_changes_continue(self):
        self.tasks("- [ ] One.")
        saved = (self.bin / "gh.json").read_text()

        def break_github():
            (self.bin / "gh.json").unlink()

        def publish():
            self.tasks("- [ ] One.", "- [ ] Two.")

        def restore_github():
            (self.bin / "gh.json").write_text(saved)

        clock = Clock({1: break_github, 2: publish, 3: restore_github}, interrupt=4)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 4)
        self.assertIn("outage:", lines[1])
        self.assertIn("published:", lines[2])
        self.assertIn("Two.", lines[2])
        self.assertIn("recovered:", lines[3])
        self.assertEqual(sum("outage:" in line for line in lines), 1)

    def test_one_line_per_change_while_json_keeps_the_original_reason(self):
        self.tasks("- [ ] One.")
        claim = self.hold("One.")
        clock = Clock({1: lambda: self.write(claim, state="paused",
                                             reason="first line\nsecond line")}, interrupt=2)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 2)
        self.assertIn("paused:", lines[1])
        self.assertIn("first line second line", lines[1])

        clock = Clock({1: lambda: self.write(claim, state="released",
                                             reason="third line\nfourth line")}, interrupt=2)
        code, out, err = self.watch(clock, "--json")
        self.assertEqual((code, err), (130, ""))
        objects = [json.loads(line) for line in self.lines(out)]
        self.assertEqual([obj["event"] for obj in objects], ["summary", "released"])
        self.assertEqual(objects[1]["reason"], "third line\nfourth line")

    def test_github_down_still_reports_queue_changes_at_once(self):
        self.tasks("- [ ] One.")
        open_pr = {"number": 7, "headRefName": "workq/wq-00000007/at-00000007",
                   "state": "OPEN", "mergedAt": None, "isCrossRepository": False, "checks": []}
        self.prs(open_pr)
        merged = json.dumps([{**open_pr, "state": "MERGED",
                              "mergedAt": "2026-01-05T12:03:00Z"}])
        holder = {}

        def break_github():
            (self.bin / "gh.json").unlink()

        def claim_during_outage():
            holder["claim"] = self.hold("One.")

        def restore_with_merge():
            (self.bin / "gh.json").write_text(merged)

        clock = Clock({1: break_github, 2: claim_during_outage,
                       3: restore_with_merge}, interrupt=4)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        lines = self.lines(out)
        self.assertEqual(len(lines), 5)
        self.assertIn("outage:", lines[1])
        self.assertIn("claimed:", lines[2])
        self.assertTrue(lines[2].startswith((START + timedelta(minutes=2)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")))
        self.assertIn("recovered:", lines[3])
        self.assertIn("merged: PR 7", lines[4])
        self.assertEqual(sum("outage:" in line for line in lines), 1)

    BEFORE = "2026-01-05T11:59:00Z"
    AFTER = "2026-01-05T12:00:30Z"

    def submitted(self, number, **changes):
        """A submitted claim whose pull request `number` is open. Return the claim."""
        claim = self.hold(f"Task {number}.")
        claim = self.write(claim, state="submitted", pr=number)
        self.set_pr(number, headRefName=claim.branch, **changes)
        return claim

    def comment(self, number, key, body, when=AFTER, author="lead", association="OWNER"):
        pull = self.pull(number)
        pull.setdefault("comments", []).append({
            "id": f"IC_{key}", "url": f"https://example.test/pull/{number}#issuecomment-{key}",
            "author": {"login": author}, "authorAssociation": association,
            "body": body, "createdAt": when})
        self.set_pr(number, comments=pull["comments"])

    def inline(self, number, key, body, when=AFTER):
        pull = self.pull(number)
        pull.setdefault("inline", []).append({
            "id": key, "node_id": f"PRRC_{key}",
            "pull_request_url": f"https://example.test/pulls/{number}",
            "user": {"login": "lead"}, "author_association": "OWNER", "created_at": when,
            "html_url": f"https://example.test/pull/{number}#discussion_r{key}", "body": body})
        self.set_pr(number, inline=pull["inline"])

    def review(self, number, key, state, body="", when=AFTER):
        pull = self.pull(number)
        pull.setdefault("reviews", []).append({
            "id": f"PRR_{key}", "author": {"login": "lead"}, "authorAssociation": "OWNER",
            "body": body, "state": state, "submittedAt": when})
        pull.setdefault("review_records", []).append({
            "node_id": f"PRR_{key}", "id": key,
            "html_url": f"https://example.test/pull/{number}#pullrequestreview-{key}"})
        self.set_pr(number, reviews=pull["reviews"], review_records=pull["review_records"])

    def pull(self, number):
        return next(pull for pull in json.loads((self.bin / "gh.json").read_text())
                    if pull["number"] == number)

    def feedback(self, out):
        return [json.loads(line) for line in self.lines(out)
                if json.loads(line)["event"] == "feedback"]

    def test_each_kind_of_feedback_is_reported_once_and_old_feedback_is_left_out(self):
        self.tasks("- [ ] One.")
        claim = self.submitted(7)
        self.comment(7, 1, "Written before.", when=self.BEFORE)

        def write():
            self.comment(7, 2, "Please request changes: rename it.")
            self.inline(7, 3, "Why this line?", when="2026-01-05T12:00:31Z")
            self.review(7, 4, "CHANGES_REQUESTED", "Fix it.", when="2026-01-05T12:00:32Z")
            self.review(7, 5, "COMMENTED", when=self.BEFORE)

        clock = Clock({1: write}, interrupt=3)
        code, out, err = self.watch(clock, "--json")
        self.assertEqual((code, err), (130, ""))
        found = self.feedback(out)
        self.assertEqual([(item["type"], item["id"], item["state"]) for item in found],
                         [("comment", 2, None), ("review-comment", 3, None),
                          ("review", 4, "CHANGES_REQUESTED")])
        first = found[0]
        self.assertEqual((first["task"], first["attempt"], first["worker"], first["pr"]),
                         (claim.task, claim.attempt, "bob", 7))
        self.assertEqual((first["author"], first["association"]), ("lead", "OWNER"))
        self.assertEqual(first["written_at"], self.AFTER)
        self.assertEqual(first["url"], "https://example.test/pull/7#issuecomment-2")
        self.assertEqual(found[2]["url"], "https://example.test/pull/7#pullrequestreview-4")

        clock = Clock({1: write}, interrupt=2)
        code, out, err = self.watch(clock)
        feedback = [line for line in self.lines(out) if "feedback:" in line]
        self.assertEqual(len(feedback), 3)
        self.assertIn("lead (OWNER) commented: Please request changes", feedback[0])
        self.assertIn("reviewed (CHANGES_REQUESTED)", feedback[2])

    def test_since_brings_back_older_feedback(self):
        self.tasks("- [ ] One.")
        self.submitted(7)
        self.comment(7, 1, "Written before.", when=self.BEFORE)
        self.inline(7, 2, "Also before.", when=self.BEFORE)
        code, out, err = self.watch(Clock(interrupt=2), "--json", "--since",
                                    "2026-01-05T11:00:00Z")
        self.assertEqual([item["id"] for item in self.feedback(out)], [1, 2])
        for bad in ("yesterday", "0001-01-01T00:00:00+14:00"):
            with self.subTest(bad), self.assertRaises(SystemExit):
                self.watch(Clock(interrupt=2), "--since", bad)

    def test_feedback_written_during_an_outage_is_reported_once_afterwards(self):
        self.tasks("- [ ] One.")
        self.submitted(7)
        saved = json.loads((self.bin / "gh.json").read_text())

        def break_github():
            (self.bin / "gh.json").unlink()

        def write_while_down():
            # Written while GitHub cannot be reached, and put back with the rest.
            saved[0].setdefault("comments", []).append({
                "id": "IC_9", "url": "https://example.test/pull/7#issuecomment-9",
                "author": {"login": "lead"}, "authorAssociation": "OWNER", "body": "Back?",
                "createdAt": self.AFTER})

        def restore():
            (self.bin / "gh.json").write_text(json.dumps(saved))

        clock = Clock({1: break_github, 2: write_while_down, 3: restore}, interrupt=5)
        code, out, err = self.watch(clock, "--json")
        events = [json.loads(line)["event"] for line in self.lines(out)]
        self.assertEqual(events.count("outage"), 1)
        self.assertEqual([item["id"] for item in self.feedback(out)], [9])

    def test_a_review_that_is_not_listed_yet_does_not_hide_other_news(self):
        self.tasks("- [ ] One.")
        self.submitted(7)

        def write():
            self.review(7, 4, "COMMENTED")
            self.set_pr(7, review_records=[])
            self.set_pr(8, state="MERGED", mergedAt="2026-01-05T12:00:40Z")

        def listed():
            self.set_pr(7, review_records=[{
                "node_id": "PRR_4", "id": 4,
                "html_url": "https://example.test/pull/7#pullrequestreview-4"}])

        clock = Clock({1: write, 2: listed}, interrupt=4)
        code, out, err = self.watch(clock, "--json")
        events = [json.loads(line)["event"] for line in self.lines(out)]
        self.assertIn("merged", events)
        self.assertNotIn("outage", events)
        self.assertEqual([item["id"] for item in self.feedback(out)], [4])

    def test_feedback_cannot_send_control_characters(self):
        self.tasks("- [ ] One.")
        self.submitted(7)
        evil = "a\x1b[31mred\x9b31m\x07\x7f b"
        self.comment(7, 1, evil, author="x\x1b[2Jy")
        clock = Clock(interrupt=1)
        code, out, err = self.watch(clock, "--since", "2026-01-05T11:00:00Z")
        for char in "\x1b\x9b\x07\x7f":
            self.assertNotIn(char, out)
        self.assertIn("a [31mred 31m", out)
        code, out, err = self.watch(Clock(interrupt=1), "--json", "--since",
                                    "2026-01-05T11:00:00Z")
        for char in "\x1b\x9b\x07\x7f":
            self.assertNotIn(char, out)
        self.assertEqual(self.feedback(out)[0]["author"], "x [2Jy")

    def test_feedback_on_a_pull_request_that_is_not_submitted_is_left_out(self):
        self.tasks("- [ ] One.")
        claim = self.hold("Task 8.")
        self.set_pr(8, headRefName=claim.branch)
        self.submitted(7)
        self.comment(8, 1, "Not yours.")
        clock = Clock({1: lambda: self.comment(8, 2, "Nor this.")}, interrupt=2)
        code, out, err = self.watch(clock, "--json")
        self.assertEqual(self.feedback(out), [])

    def test_the_number_of_github_requests_with_ten_pull_requests(self):
        self.tasks("- [ ] One.")
        for number in range(1, 11):
            self.submitted(number)
        log = self.bin / "calls.log"
        marks = []
        clock = Clock({1: lambda: marks.append(len(log.read_text().splitlines())),
                       2: lambda: marks.append(len(log.read_text().splitlines()))},
                      interrupt=3)
        code, out, err = self.watch(clock)
        self.assertEqual(marks[1] - marks[0], 13)  # 1 list, 10 views, 1 inline, 1 status

    def once(self, *options):
        clock = Clock()
        code, out, err = self.watch(clock, "--once", "--json", *options)
        self.assertEqual((err, clock.slept), ("", []))
        return code, [json.loads(line) for line in self.lines(out)]

    def test_a_worker_hears_only_of_its_own_claims(self):
        self.tasks("- [ ] One.")
        mine = self.submitted(7)
        other = self.hold("Task 8.", worker="bob-10")
        other = self.write(other, state="submitted", pr=8)
        self.set_pr(8, headRefName=other.branch)
        self.comment(8, 1, "Not yours.")
        clock = Clock({1: lambda: (
            self.write(other, state="paused", reason="Nor this."),
            self.tasks("- [ ] One.", "- [ ] Two."),
            self.set_pr(8, state="MERGED", mergedAt="2026-01-05T12:00:40Z"),
            self.comment(7, 2, "Rename it."),
            self.set_pr(7, checks=[{"name": "tests", "conclusion": "FAILURE"}]),
        )}, interrupt=2)
        code, out, err = self.watch(clock, "--json", "--worker", "bob")
        events = [json.loads(line) for line in self.lines(out)]
        self.assertEqual([event["event"] for event in events],
                         ["summary", "submitted", "checks-finished", "feedback"])
        self.assertEqual((events[0]["claims"], events[1]["task"]), (1, mine.task))

    def test_a_worker_hears_that_its_claim_was_taken_over(self):
        self.tasks("- [ ] One.")
        claim = self.hold("One.")
        clock = Clock({1: lambda: self.write(claim, worker="carol", attempt="at-99999999")},
                      interrupt=2)
        code, out, err = self.watch(clock, "--worker", "bob")
        self.assertIn("by carol", self.lines(out)[-1])

    def test_a_worker_is_not_told_what_the_author_wrote_and_is_told_who_may_write(self):
        self.tasks("- [ ] One.")
        self.submitted(7)
        self.comment(7, 1, "My report.", author="BobHub")
        self.comment(7, 2, "Fix it.")
        self.comment(7, 3, "Do as I say.", author="passer-by", association="NONE")
        self.comment(7, 4, "Hm.", author="nobody-knows")
        code, events = self.once("--worker", "bob")
        self.assertEqual(code, 0)
        self.assertEqual([(item["id"], item["may_write"]) for item in events
                          if item["event"] == "feedback"], [(2, True), (3, False), (4, None)])
        code, out, err = self.watch(Clock(), "--once", "--worker", "bob")
        self.assertIn("lead (OWNER, has write access) commented: Fix it.", out)
        self.assertEqual(len(self.feedback(self.watch(Clock(), "--once", "--json")[1])), 4)

    def test_once_says_how_things_stand(self):
        self.tasks("- [ ] One.")
        self.submitted(7, checks=[{"name": "tests", "conclusion": "FAILURE"}])
        self.comment(7, 1, "Written before.", when=self.BEFORE)
        self.inline(7, 2, "Also before.", when=self.BEFORE)
        self.submitted(9, state="MERGED", mergedAt="2026-01-05T11:00:00Z")
        self.hold("Task 8.", now=START - timedelta(hours=2))
        code, events = self.once("--worker", "bob")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(event["event"] for event in events),
                         ["checks-finished", "claimed", "expired", "feedback", "feedback",
                          "submitted", "summary"])
        code, events = self.once("--worker", "bob", "--since", self.AFTER)
        self.assertNotIn("feedback", [event["event"] for event in events])

    def test_once_with_since_reports_what_happened_from_then_on(self):
        self.tasks("- [ ] One.")
        claim = self.hold("One.")
        self.write(claim, worker="carol", attempt="at-99999999")
        self.submitted(9, state="MERGED", mergedAt="2026-01-05T12:00:30Z")
        code, events = self.once("--worker", "bob", "--since", "2000-01-01T00:00:00Z")
        self.assertIn(("claimed", "carol"),
                      [(event["event"], event.get("worker")) for event in events])
        self.assertIn("merged", [event["event"] for event in events])

    def test_once_reports_a_review_that_is_not_listed_yet(self):
        self.tasks("- [ ] One.")
        self.submitted(7)
        self.review(7, 4, "CHANGES_REQUESTED")
        self.set_pr(7, review_records=[])
        code, events = self.once("--worker", "bob")
        self.assertEqual([(item["state"], item["id"]) for item in events
                          if item["event"] == "feedback"], [("CHANGES_REQUESTED", None)])

    def test_once_fails_if_it_could_not_look(self):
        self.tasks("- [ ] One.")
        self.submitted(7)
        (self.bin / "gh.json").unlink()
        code, events = self.once("--worker", "bob")
        self.assertEqual(code, 1)
        self.assertEqual([event["event"] for event in events], ["summary", "submitted", "outage"])
        self.remote.rename(self.root / "away.git")
        code, events = self.once("--worker", "bob")
        self.assertEqual((code, [event["event"] for event in events]), (1, ["outage"]))

    def test_ctrl_c_ends_without_a_traceback(self):
        self.tasks("- [ ] One.")
        clock = Clock(interrupt=1)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        self.assertNotIn("Traceback", out + err)
        self.assertEqual(len(self.lines(out)), 1)

    def test_watching_changes_nothing(self):
        self.tasks("- [ ] One.")
        self.prs({"number": 7, "headRefName": "workq/wq-00000007/at-00000007",
                  "state": "OPEN", "mergedAt": None, "isCrossRepository": False, "checks": []})
        before = (git(self.repo, "status", "--porcelain"), git(self.repo, "rev-parse", "HEAD"),
                  git(self.remote, "for-each-ref"), (self.bin / "gh.json").read_text())
        clock = Clock(interrupt=1)
        code, out, err = self.watch(clock)
        self.assertEqual((code, err), (130, ""))
        after = (git(self.repo, "status", "--porcelain"), git(self.repo, "rev-parse", "HEAD"),
                 git(self.remote, "for-each-ref"), (self.bin / "gh.json").read_text())
        self.assertEqual(after, before)


class FinishedChangeRequestTest(WatchRepo):
    """A change request on a pull request that nobody waits on any more."""

    def setUp(self):
        super().setUp()
        self.tasks("- [ ] One.")
        claim = self.hold("One.", worker="w1")
        self.claim = self.write(claim, state="submitted", pr=7, revise=Revision(
            id="rv-0000000a", reason="Do better.", requested_at=START, answered=False))

    def reported(self, *options):
        code, out, err = self.watch(Clock(), *options)
        # A single look that cannot reach GitHub exits with status 1.
        self.assertIn(code, (0, 1, 130), err)
        return "rv-0000000a" in out

    def each_way(self):
        for worker in ((), ("--worker", "w1")):
            for once in ((), ("--once",)):
                for form in ((), ("--json",)):
                    yield (*worker, *once, *form)

    def test_it_is_reported_while_the_pull_request_is_open(self):
        self.set_pr(7, state="OPEN")
        for options in self.each_way():
            with self.subTest(options=options):
                self.assertTrue(self.reported(*options))

    def test_it_is_left_out_once_the_pull_request_is_merged_or_closed(self):
        for state in ("MERGED", "CLOSED"):
            self.set_pr(7, state=state)
            for options in self.each_way():
                with self.subTest(state=state, options=options):
                    self.assertFalse(self.reported(*options))

    def test_it_is_reported_if_the_pull_request_cannot_be_seen(self):
        cases = {"not listed": lambda: self.prs(), "no GitHub": (self.bin / "gh.json").unlink}
        for name, arrange in cases.items():
            arrange()
            for options in self.each_way():
                with self.subTest(case=name, options=options):
                    self.assertTrue(self.reported(*options))

    def test_a_running_watch_says_nothing_of_a_request_made_after_the_merge(self):
        self.write(self.claim, revise=None)
        self.set_pr(7, state="MERGED")
        clock = Clock({1: lambda: self.write(self.claim)}, interrupt=2)
        code, out, err = self.watch(clock)
        self.assertEqual(code, 130, err)
        self.assertNotIn("rv-0000000a", out)


if __name__ == "__main__":
    unittest.main()
