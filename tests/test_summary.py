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
import json, pathlib, re, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps({{"args": args, "GH_REPO": __import__("os").environ.get("GH_REPO")}})
              + "\\n")
if not (here / "gh.json").exists():
    sys.exit("To get started with GitHub CLI, please run: gh auth login")
state = json.loads((here / "gh.json").read_text())
if isinstance(state, dict) and "pulls" in state:
    pulls = state["pulls"]
    permissions = state.get("permissions", {{}})
elif isinstance(state, dict):
    pulls = state
    permissions = {{}}
else:
    pulls = {{}}
    permissions = {{}}

def connection(items):
    more = len(items) > 50
    return {{"nodes": items[:50], "pageInfo": {{"hasNextPage": more}}}}

def history(number):
    raw = pulls.get(str(number), {{}})
    if isinstance(raw, str):
        raw = {{"body": raw}}
    if not isinstance(raw, dict):
        sys.exit("bad fixture")
    comments = [{{"author": {{"login": item["author"]}},
                  "createdAt": item["createdAt"], "body": item.get("body", "")}}
                for item in raw.get("comments", [])]
    reviews = []
    for item in raw.get("reviews", []):
        inline = [{{"author": {{"login": inner.get("author", item["author"])}},
                    "createdAt": inner["createdAt"], "body": inner.get("body", "")}}
                  for inner in item.get("comments", [])]
        reviews.append({{"author": {{"login": item["author"]}},
                         "state": item.get("state", "COMMENTED"),
                         "submittedAt": item.get("submittedAt"),
                         "body": item.get("body", ""), "comments": connection(inline)}})
    commits = [{{"commit": {{"committedDate": item if isinstance(item, str)
                              else item["committedDate"]}}}}
               for item in raw.get("commits", [])]
    merged_by = raw["mergedBy"] if "mergedBy" in raw else "merger"
    return {{"number": int(number), "author": {{"login": raw.get("author", "author")}},
            "body": raw.get("body", ""), "mergedAt": raw.get("mergedAt"),
            "mergedBy": {{"login": merged_by}} if merged_by else None,
            "comments": connection(comments), "reviews": connection(reviews),
            "commits": connection(commits)}}

if args[:2] == ["api", "graphql"]:
    query = next((arg[len("query="):] for arg in args if arg.startswith("query=")), None)
    if query is None:
        sys.exit("missing query")
    repository = {{}}
    for alias, number in re.findall(r"(pr_(\\d+)): pullRequest", query):
        repository[alias] = history(number)
    print(json.dumps({{"data": {{"repository": repository}}}}))
elif (args[:1] == ["api"] and "/collaborators/" in args[1]
      and args[1].endswith("/permission")):
    login = args[1].split("/collaborators/")[1].split("/")[0]
    allowed = permissions.get(login, False)
    if allowed == "not-a-user":
        sys.exit(f"gh: {{login}} is not a user (HTTP 404)")
    print(json.dumps({{"permission": "write" if allowed else "read"}}))
else:
    sys.exit("unexpected gh call: " + repr(args))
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

    def set_pulls(self, pulls, permissions=None):
        (self.bin / "gh.json").write_text(json.dumps(
            {"pulls": pulls, "permissions": permissions or {}}))

    def gh_calls(self):
        log = self.bin / "gh.log"
        return ([json.loads(line) for line in log.read_text().splitlines()]
                if log.exists() else [])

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

    def test_without_github_the_counts_remain_and_review_rounds_are_unknown(self):
        self.tasks("- [ ] One.")
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."))
        (self.bin / "gh.json").unlink()
        code, out, err = self.summary("--json")
        self.assertEqual(code, 1)
        self.assertIn("pull requests were not all checked", err)
        self.assertIn("gh auth login", err)
        row = json.loads(out)["groups"][0]
        self.assertEqual(row["finished"], 1)
        self.assertEqual(row["accepted_without_changes"], 0)
        self.assertIsNone(row["median_review_rounds"])
        self.assertEqual(row["review_rounds_unknown"], 1)
        self.assertIn("gh auth login", json.loads(out)["github_error"])

        code, out, err = self.summary("--by", "model", "--json")
        self.assertEqual(code, 1)
        self.assertIn("pull requests were not all checked", err)
        self.assertIn("gh auth login", err)
        data = json.loads(out)
        self.assertIn("gh auth login", data["github_error"])
        self.assertEqual([row["model"] for row in data["groups"]], ["unknown"])
        self.assertEqual(data["groups"][0]["finished"], 1)
        self.assertEqual(data["groups"][0]["review_rounds_unknown"], 1)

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
        for name in ("FINISHED", "ATTEMPTS", "RELEASED", "REJECTED", "EXPIRED", "MEDIAN",
                     "NO CHANGES", "MEDIAN ROUNDS", "UNKNOWN ROUNDS"):
            self.assertIn(name, lines[0])
        self.assertTrue(lines[1].startswith("alice"))

    def test_review_rounds_and_accepted_without_changes(self):
        self.tasks("- [ ] One.", "- [ ] Two.", "- [ ] Three.")
        self.completed(
            ("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."),
            ("trunk", "wq-0000000b", 2, "2026-01-10", "alice", "Two."),
            ("trunk", "wq-0000000c", 3, "2026-01-10", "alice", "Three."))
        report = "Task: wq-0000000a\nAttempt: at-0000000a\nPR: https://example.test/pull/1"
        self.set_pulls({
            "1": {  # Approval without a later commit is not a round.
                "author": "alice", "mergedBy": "maintainer",
                "mergedAt": "2026-01-10T12:00:00Z",
                "commits": ["2026-01-10T09:00:00Z"],
                "reviews": [{"author": "bob", "state": "APPROVED",
                             "submittedAt": "2026-01-10T11:00:00Z"}],
                "comments": [{"author": "alice", "createdAt": "2026-01-10T11:30:00Z",
                              "body": report}],
            },
            "2": {  # One round; a non-writer's feedback is ignored.
                "author": "alice", "mergedBy": "maintainer",
                "mergedAt": "2026-01-10T12:00:00Z",
                "commits": ["2026-01-10T09:00:00Z", "2026-01-10T10:30:00Z"],
                "reviews": [{"author": "bob", "state": "CHANGES_REQUESTED",
                             "submittedAt": "2026-01-10T10:00:00Z"}],
                "comments": [{"author": "carol", "createdAt": "2026-01-10T10:15:00Z",
                              "body": "Just passing by."}],
            },
            "3": {  # Two rounds; inline comments belong to their review.
                "author": "alice", "mergedBy": "maintainer",
                "mergedAt": "2026-01-10T12:00:00Z",
                "commits": ["2026-01-10T09:00:00Z", "2026-01-10T10:00:00Z",
                            "2026-01-10T11:00:00Z"],
                "comments": [{"author": "bob", "createdAt": "2026-01-10T09:30:00Z",
                              "body": "Rename this."}],
                "reviews": [{"author": "bob", "state": "CHANGES_REQUESTED",
                             "submittedAt": "2026-01-10T10:30:00Z",
                             "comments": [{"author": "bob",
                                           "createdAt": "2026-01-10T10:30:00Z",
                                           "body": "Inline note."}]}],
            },
        }, permissions={"bob": True})
        code, out, err = self.summary("--json")
        self.assertEqual((code, err), (0, ""))
        row = json.loads(out)["groups"][0]
        self.assertEqual(row["finished"], 3)
        self.assertEqual(row["accepted_without_changes"], 1)
        self.assertEqual(row["median_review_rounds"], 1)
        self.assertEqual(row["review_rounds_unknown"], 0)

        code, out, err = self.summary("--table")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(any(line.startswith("alice") and " 1 " in line
                            for line in out.splitlines()))

    def test_shared_login_marks_review_rounds_unknown_and_leaves_them_out(self):
        self.tasks("- [ ] One.", "- [ ] Two.", "- [ ] Three.")
        self.completed(
            ("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."),
            ("trunk", "wq-0000000b", 2, "2026-01-10", "alice", "Two."),
            ("trunk", "wq-0000000c", 3, "2026-01-10", "bob", "Three."))
        self.set_pulls({
            "1": {  # The author's login merged it, so the rounds are unknown.
                "author": "alice", "mergedBy": "alice",
                "mergedAt": "2026-01-10T12:00:00Z",
            },
            "2": {  # Known one-round task; author's own comments are ignored.
                "author": "alice", "mergedBy": "maintainer",
                "mergedAt": "2026-01-10T12:00:00Z",
                "commits": ["2026-01-10T10:30:00Z"],
                "reviews": [{"author": "bob", "state": "CHANGES_REQUESTED",
                             "submittedAt": "2026-01-10T10:00:00Z"}],
                "comments": [{"author": "alice", "createdAt": "2026-01-10T10:05:00Z",
                              "body": "Fixed shortly."}],
            },
            "3": {  # Missing mergedBy is unknown, never counted as zero.
                "author": "bob", "mergedBy": None,
                "mergedAt": "2026-01-10T12:00:00Z",
            },
        }, permissions={"bob": True})
        code, out, err = self.summary("--json")
        self.assertEqual((code, err), (0, ""))
        rows = {row["worker"]: row for row in json.loads(out)["groups"]}
        self.assertEqual(rows["alice"]["accepted_without_changes"], 0)
        self.assertEqual(rows["alice"]["median_review_rounds"], 1)
        self.assertEqual(rows["alice"]["review_rounds_unknown"], 1)
        self.assertEqual(rows["bob"]["accepted_without_changes"], 0)
        self.assertIsNone(rows["bob"]["median_review_rounds"])
        self.assertEqual(rows["bob"]["review_rounds_unknown"], 1)

        code, out, err = self.summary("--table")
        self.assertEqual((code, err), (0, ""))
        bob = next(line for line in out.splitlines() if line.startswith("bob"))
        self.assertIn("unknown", bob)

    def test_several_comments_before_one_commit_are_one_round(self):
        self.tasks("- [ ] One.")
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."))
        self.set_pulls({
            "1": {
                "author": "alice", "mergedBy": "maintainer",
                "mergedAt": "2026-01-10T12:00:00Z",
                "comments": [
                    {"author": "bob", "createdAt": "2026-01-10T10:00:00Z", "body": "One."},
                    {"author": "bob", "createdAt": "2026-01-10T10:01:00Z", "body": "Two."},
                ],
                "commits": ["2026-01-10T10:05:00Z"],
            },
        }, permissions={"bob": True})
        code, out, err = self.summary("--json")
        self.assertEqual((code, err), (0, ""))
        row = json.loads(out)["groups"][0]
        self.assertEqual(row["median_review_rounds"], 1)
        self.assertEqual(row["accepted_without_changes"], 0)

    def test_non_user_comment_is_ignored_not_an_error(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."),
                       ("trunk", "wq-0000000b", 2, "2026-01-10", "carol", "Two."))
        self.set_pulls({
            "1": {
                "author": "alice", "mergedBy": "maintainer",
                "mergedAt": "2026-01-10T12:00:00Z",
                "comments": [{"author": "github-actions",
                              "createdAt": "2026-01-10T10:00:00Z", "body": "Bot note."}],
                "commits": ["2026-01-10T10:05:00Z"],
            },
            "2": {
                "author": "carol", "mergedBy": "maintainer",
                "mergedAt": "2026-01-10T12:00:00Z",
                "reviews": [{"author": "dave", "state": "CHANGES_REQUESTED",
                             "submittedAt": "2026-01-10T10:00:00Z"}],
                "commits": ["2026-01-10T10:05:00Z"],
            },
        }, permissions={"github-actions": "not-a-user", "dave": True})
        code, out, err = self.summary("--json")
        self.assertEqual((code, err), (0, ""))
        rows = {row["worker"]: row for row in json.loads(out)["groups"]}
        self.assertEqual((rows["alice"]["accepted_without_changes"],
                          rows["alice"]["median_review_rounds"],
                          rows["alice"]["review_rounds_unknown"]), (1, 0, 0))
        self.assertEqual((rows["carol"]["accepted_without_changes"],
                          rows["carol"]["median_review_rounds"],
                          rows["carol"]["review_rounds_unknown"]), (0, 1, 0))

    def test_a_long_history_marks_only_that_pull_request_unknown(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."),
                       ("trunk", "wq-0000000b", 2, "2026-01-10", "bob", "Two."))
        comments = [{"author": "bob", "createdAt": f"2026-01-10T10:{index:02d}:00Z",
                     "body": f"Comment {index}."} for index in range(51)]
        self.set_pulls({
            "1": {
                "author": "alice", "mergedBy": "maintainer",
                "body": "Model: model-a\n",
                "mergedAt": "2026-01-10T12:00:00Z",
                "comments": comments,
                "commits": ["2026-01-10T11:00:00Z"],
            },
            "2": {
                "author": "bob", "mergedBy": "maintainer",
                "body": "Model: model-b\n",
                "mergedAt": "2026-01-10T12:00:00Z",
                "reviews": [{"author": "dave", "state": "CHANGES_REQUESTED",
                             "submittedAt": "2026-01-10T10:00:00Z"}],
                "commits": ["2026-01-10T10:05:00Z"],
            },
        }, permissions={"dave": True})
        code, out, err = self.summary("--by", "model", "--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertIsNone(data["github_error"])
        rows = {row["model"]: row for row in data["groups"]}
        self.assertEqual((rows["model-a"]["accepted_without_changes"],
                          rows["model-a"]["median_review_rounds"],
                          rows["model-a"]["review_rounds_unknown"]), (0, None, 1))
        self.assertEqual((rows["model-b"]["accepted_without_changes"],
                          rows["model-b"]["median_review_rounds"],
                          rows["model-b"]["review_rounds_unknown"]), (0, 1, 0))

    def test_by_model_has_the_new_numbers(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."),
                       ("trunk", "wq-0000000b", 2, "2026-01-10", "bob", "Two."))
        self.set_pulls({
            "1": {"author": "alice", "mergedBy": "maintainer",
                  "body": "Model: model-a\n",
                  "mergedAt": "2026-01-10T12:00:00Z",
                  "commits": ["2026-01-10T10:30:00Z"],
                  "reviews": [{"author": "bob", "state": "CHANGES_REQUESTED",
                               "submittedAt": "2026-01-10T10:00:00Z"}]},
            "2": {"author": "bob", "mergedBy": None, "body": "Model: model-b\n",
                  "mergedAt": "2026-01-10T12:00:00Z"},
        }, permissions={"bob": True})
        code, out, err = self.summary("--by", "model", "--json")
        self.assertEqual((code, err), (0, ""))
        rows = {row["model"]: row for row in json.loads(out)["groups"]}
        self.assertEqual((rows["model-a"]["accepted_without_changes"],
                          rows["model-a"]["median_review_rounds"],
                          rows["model-a"]["review_rounds_unknown"]), (0, 1, 0))
        self.assertEqual((rows["model-b"]["accepted_without_changes"],
                          rows["model-b"]["median_review_rounds"],
                          rows["model-b"]["review_rounds_unknown"]), (0, None, 1))

    def test_graphql_history_names_the_clones_remote(self):
        self.tasks("- [ ] One.")
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."))
        self.set_pulls({})
        git(self.repo, "remote", "add", "upstream", "https://example.invalid/other/repo.git")
        code, _, err = self.summary("--json")
        self.assertEqual((code, err), (0, ""))
        history = [call for call in self.gh_calls()
                   if call["args"][:2] == ["api", "graphql"]]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["GH_REPO"], self.remote.as_posix())

    def test_uses_few_github_requests_for_many_finished_tasks(self):
        self.tasks("- [ ] One.")
        entries = [("trunk", f"wq-{index:08x}", index, "2026-01-10", "alice", "One.")
                   for index in range(1, 202)]
        self.completed(*entries)
        self.set_pulls({})
        code, out, err = self.summary("--json")
        self.assertEqual((code, err), (0, ""))
        row = json.loads(out)["groups"][0]
        self.assertEqual(row["finished"], 201)
        self.assertEqual(row["accepted_without_changes"], 201)
        self.assertEqual(row["review_rounds_unknown"], 0)
        calls = self.gh_calls()
        self.assertEqual(len(calls), 3)  # 201 pull requests in batches of 100
        self.assertTrue(all(call["args"][:2] == ["api", "graphql"] for call in calls))
        self.assertIn("owner={owner}", calls[0]["args"])
        self.assertIn("name={repo}", calls[0]["args"])
        self.assertEqual(calls[0]["GH_REPO"], self.remote.as_posix())

    def test_github_is_not_asked_more_for_each_finished_task(self):
        self.tasks("- [ ] One.")
        self.set_pulls({})
        counts = []
        for finished in (1, 100):
            self.completed(*(("trunk", f"wq-{index:08x}", index, "2026-01-10", "alice", "One.")
                             for index in range(1, finished + 1)))
            (self.bin / "gh.log").unlink(missing_ok=True)
            code, _, err = self.summary()
            self.assertEqual((code, err), (0, ""))
            counts.append(len(self.gh_calls()))
        self.assertEqual(counts, [1, 1])

    def test_descriptions_are_asked_for_only_to_group_by_model(self):
        self.tasks("- [ ] One.")
        self.completed(("trunk", "wq-0000000a", 1, "2026-01-10", "alice", "One."))
        self.set_pulls({})
        for args, asked in (((), False), (("--by", "model"), True)):
            with self.subTest(args=args):
                (self.bin / "gh.log").unlink(missing_ok=True)
                code, _, err = self.summary(*args)
                self.assertEqual((code, err), (0, ""))
                query = next(arg for arg in self.gh_calls()[0]["args"]
                             if arg.startswith("query="))
                self.assertEqual("body" in query, asked)

    def test_help_says_costs_are_left_out(self):
        out = io.StringIO()
        with self.assertRaises(SystemExit) as caught, contextlib.redirect_stdout(out):
            cli.build_parser().parse_args(["summary", "--help"])
        self.assertEqual(caught.exception.code, 0)
        help_text = " ".join(out.getvalue().split())
        self.assertIn("leaves out costs", help_text)
        self.assertIn("tasks differ in difficulty", help_text)
        self.assertIn("times also measure the machine", help_text)
        self.assertIn("review rounds", help_text)


if __name__ == "__main__":
    unittest.main()
