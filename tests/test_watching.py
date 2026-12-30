"""`workq watch`, with a clock that moves only when it sleeps."""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import test_choosing
from tests.repos import commit_file, git, link_program
from workq import watching

START = datetime(2026, 1, 5, 12, 0, 0, tzinfo=timezone.utc)

WATCH_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
if not (here / "gh.json").exists():
    sys.exit("To get started with GitHub CLI, please run: gh auth login")
pulls = json.loads((here / "gh.json").read_text())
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
    else:
        sys.exit("unexpected view fields " + options["--json"])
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


class WatchTest(test_choosing.ChoosingTest):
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


if __name__ == "__main__":
    unittest.main()
