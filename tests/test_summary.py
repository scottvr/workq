"""`workq summary`, against local queue history, COMPLETED.md and a stand-in for `gh`."""
import contextlib
import io
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from tests.test_choosing import BASE
from workq import cli

# Answers `gh pr view` with the body in gh.json, or fails as logged out without it.
FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
if not (here / "gh.json").exists():
    sys.exit("To get started with GitHub CLI, please run: gh auth login")
assert args[:2] == ["pr", "view"], args
number = args[2]
bodies = json.loads((here / "gh.json").read_text())
if number not in bodies:
    sys.exit("Could not resolve to a PullRequest")
print(json.dumps({{"body": bodies[number]}}))
"""

DAY = datetime(2026, 1, 10, 10, 0, tzinfo=timezone.utc)


class SummaryTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)
        self.bodies = {}

    def at(self, when):
        return mock.patch.dict(os.environ, {
            "GIT_COMMITTER_DATE": when.isoformat(), "GIT_AUTHOR_DATE": when.isoformat()})

    def claim_at(self, when, worker, text, **options):
        with self.at(when):
            return self.queue.claim(self.queue.load(), ["Work"], text, BASE, worker,
                                    now=when, **options)

    def op_at(self, when, operation):
        with self.at(when):
            return operation()

    def completed(self, *entries):
        lines = ["# Completed tasks"]
        for target, task, pr, date, worker, text in entries:
            lines += ["", f"## {target}", "", f"### {task}: PR {pr}, {date}, {worker}",
                      "", "Section: Work", "", f"- [x] {text} <!-- workq:{task} -->"]
        self.push("trunk", "COMPLETED.md", "\n".join(lines) + "\n")

    def summary(self, *args):
        code, out, err = self.workq("summary", *args)
        return code, out, err

    def test_several_attempts_at_one_task_count_each_outcome_and_median(self):
        self.tasks("- [ ] One.")
        one = self.claim_at(DAY, "alice", "One.")
        self.op_at(DAY + timedelta(minutes=5), lambda: self.queue.release(
            one.task, one.attempt, "Not this one."))
        # This attempt expires after five minutes and is replaced later.
        self.claim_at(DAY + timedelta(minutes=10), "alice", "One.",
                      lease=timedelta(minutes=5))
        third = self.claim_at(DAY + timedelta(minutes=20), "alice", "One.", take_expired=True)
        self.op_at(DAY + timedelta(minutes=30), lambda: self.queue.submit(
            third.task, third.attempt, 11))
        self.op_at(DAY + timedelta(minutes=35), lambda: self.queue.reject(
            third.task, third.attempt, 11, "Not right."))
        fourth = self.claim_at(DAY + timedelta(minutes=40), "alice", "One.")
        self.op_at(DAY + timedelta(minutes=70), lambda: self.queue.submit(
            fourth.task, fourth.attempt, 12))
        self.completed(("trunk", fourth.task, 12, "2026-01-10", "alice", "One."))
        before = (git(self.remote, "for-each-ref"), git(self.repo, "status", "--porcelain"))
        code, out, err = self.summary("--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual(len(data["groups"]), 1)
        row = data["groups"][0]
        self.assertEqual((row["worker"], row["finished"], row["attempts"], row["released"],
                          row["rejected"], row["expired"]), ("alice", 1, 4, 1, 1, 1))
        # The submitted attempts took 10 and 30 minutes; their median is 20 minutes.
        self.assertEqual(row["median_claim_to_submission_seconds"], 1200)
        self.assertEqual(before, (git(self.remote, "for-each-ref"),
                                  git(self.repo, "status", "--porcelain")))

        code, text_out, err = self.summary()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("alice", text_out)
        self.assertIn("20m", text_out)

    def test_a_worker_with_attempts_but_no_finished_task_is_shown(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        bob = self.claim_at(DAY, "bob", "Two.")
        self.op_at(DAY + timedelta(minutes=5), lambda: self.queue.release(
            bob.task, bob.attempt, "Giving up."))
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."))
        code, out, err = self.summary("--json")
        self.assertEqual((code, err), (0, ""))
        groups = {row["worker"]: row for row in json.loads(out)["groups"]}
        self.assertEqual((groups["alice"]["finished"], groups["alice"]["attempts"]), (1, 0))
        self.assertEqual((groups["bob"]["finished"], groups["bob"]["attempts"],
                          groups["bob"]["released"]), (0, 1, 1))
        self.assertIsNone(groups["bob"]["median_claim_to_submission_seconds"])

    def test_by_model_groups_by_the_pull_request_model_line_and_notes_unknown(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."),
                       ("trunk", "wq-0000000b", 2, "2026-01-10", "bob", "Two."))
        self.bodies = {"1": "Agent: pi\nModel: deepseek-v4.1-flash (opencode-go)\n",
                       "2": "Agent: pi\nNo model line here.\n"}
        (self.bin / "gh.json").write_text(json.dumps(self.bodies))
        code, out, err = self.summary("--by", "model", "--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        rows = {row["model"]: row for row in data["groups"]}
        self.assertEqual(rows["deepseek-v4.1-flash (opencode-go)"]["finished"], 1)
        self.assertEqual(rows["unknown"]["finished"], 1)
        self.assertIn("name their model themselves", data["model_note"])
        self.assertIn("nobody checks", data["model_note"])

        code, text_out, _ = self.summary("--by", "model")
        self.assertEqual(code, 0)
        self.assertIn("workers name their model themselves", text_out)
        self.assertIn("nobody checks them", text_out)
        self.assertIn("unknown", text_out)

    def test_by_model_uses_each_attempts_own_pull_request_model(self):
        self.tasks("- [ ] One.")
        bob = self.claim_at(DAY, "bob", "One.")
        self.op_at(DAY + timedelta(minutes=10), lambda: self.queue.submit(
            bob.task, bob.attempt, 11))
        self.op_at(DAY + timedelta(minutes=15), lambda: self.queue.reject(
            bob.task, bob.attempt, 11, "Not right."))
        alice = self.claim_at(DAY + timedelta(minutes=20), "alice", "One.")
        self.op_at(DAY + timedelta(minutes=30), lambda: self.queue.submit(
            alice.task, alice.attempt, 12))
        self.completed(("trunk", alice.task, 12, "2026-01-10", "alice", "One."))
        (self.bin / "gh.json").write_text(json.dumps({
            "11": "Model: model-bob\n", "12": "Model: model-alice\n"}))
        code, out, err = self.summary("--by", "model", "--json")
        self.assertEqual((code, err), (0, ""))
        rows = {row["model"]: row for row in json.loads(out)["groups"]}
        self.assertEqual((rows["model-alice"]["finished"], rows["model-alice"]["attempts"]),
                         (1, 1))
        self.assertEqual((rows["model-bob"]["finished"], rows["model-bob"]["attempts"],
                          rows["model-bob"]["rejected"]), (0, 1, 1))
        self.assertNotIn("unknown", rows)

    def test_without_github_the_counts_remain_and_worker_summary_still_succeeds(self):
        self.tasks("- [ ] One.")
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."))
        (self.bin / "gh.json").unlink()
        code, out, err = self.summary("--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["groups"][0]["finished"], 1)

        code, out, err = self.summary("--by", "model", "--json")
        self.assertEqual(code, 1)
        self.assertIn("pull requests were not all checked", err)
        self.assertIn("gh auth login", err)
        data = json.loads(out)
        self.assertIn("gh auth login", data["github_error"])
        self.assertEqual([row["model"] for row in data["groups"]], ["unknown"])
        self.assertEqual(data["groups"][0]["finished"], 1)

    def test_sprint_and_since_limits(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        self.completed(("sprint/first", "wq-0000000a", 1, "2026-01-10", "alice", "One."),
                       ("trunk", "wq-0000000b", 2, "2026-01-05", "bob", "Two."))
        for args, names in ((("--sprint", "first"), ["alice"]),
                            (("--sprint", "sprint/first"), ["alice"]),
                            (("--since", "2026-01-08"), ["alice"]),
                            (("--since", "2026-01-01"), ["alice", "bob"])):
            with self.subTest(args):
                code, out, err = self.summary("--json", *args)
                self.assertEqual((code, err), (0, ""))
                self.assertEqual([row["worker"] for row in json.loads(out)["groups"]], names)

    def test_table_and_columns(self):
        self.tasks("- [ ] One.")
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."))
        code, out, err = self.summary("--table")
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("WORKER"))
        for name in ("FINISHED", "ATTEMPTS", "RELEASED", "REJECTED", "EXPIRED", "MEDIAN"):
            self.assertIn(name, lines[0])
        self.assertTrue(lines[1].startswith("alice"))

    def test_help_says_costs_are_left_out(self):
        out = io.StringIO()
        with self.assertRaises(SystemExit) as caught, contextlib.redirect_stdout(out):
            cli.build_parser().parse_args(["summary", "--help"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("leaves out costs", out.getvalue())


if __name__ == "__main__":
    unittest.main()
