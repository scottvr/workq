"""`workq publish`, against a local remote and a stand-in for `gh`."""
import contextlib
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests import test_check_wait, test_choosing
from tests.repos import git, link_program
from workq.github import PullRequests
from workq.claims import Queue
from workq.tasks import ensure_end_marker, parse_tasks

FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, subprocess, sys
here = pathlib.Path(__file__).parent
state_path = here / "gh.json"
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
if not state_path.exists():
    sys.exit("To get started with GitHub CLI, please run: gh auth login")
state = json.loads(state_path.read_text())

def save():
    state_path.write_text(json.dumps(state))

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
    wanted = opts["--state"].upper()
    fields = opts["--json"].split(",")
    pulls = [pull for pull in state["pulls"]
             if opts.get("--head") in (None, pull["headRefName"])
             and wanted in ("ALL", pull["state"])]
    print(json.dumps([{{name: pull[name] for name in fields}} for pull in pulls]))
elif args[:2] == ["pr", "create"]:
    opts = options(2)
    assert opts["--body-file"] == "-", args
    body = sys.stdin.read()
    head = opts["--head"]
    if any(p["headRefName"] == head and p["state"] == "OPEN" for p in state["pulls"]):
        sys.exit("a pull request for this branch already exists")
    number = max((p["number"] for p in state["pulls"]), default=99) + 1
    state["pulls"].append({{"number": number, "state": "OPEN", "headRefName": head,
                           "baseRefName": opts["--base"], "title": opts["--title"],
                           "body": body, "isCrossRepository": False, "mergedAt": None}})
    save()
    print(f"https://example.invalid/o/r/pull/{{number}}")
elif args[:2] == ["pr", "view"]:
    pull = next(p for p in state["pulls"] if p["number"] == int(args[2]))
    repo = args[args.index("--repo") + 1]
    head = subprocess.run(["git", "-C", repo, "rev-parse", "refs/heads/" + pull["headRefName"]],
                          check=True, capture_output=True, text=True).stdout.strip()
    print(json.dumps({{"state": pull["state"], "baseRefName": pull["baseRefName"],
                      "headRefOid": head, "mergeable": "MERGEABLE",
                      "statusCheckRollup": state.get("checks", [])}}))
elif args[:2] == ["pr", "merge"]:
    number = int(args[2])
    if state.get("merge_error"):
        sys.exit(state["merge_error"])
    pull = next((p for p in state["pulls"] if p["number"] == number), None)
    if pull is None:
        sys.exit("Could not resolve to a PullRequest")
    if pull["state"] != "OPEN":
        sys.exit("Pull request is not open")
    pull["state"] = "MERGED"
    save()
else:
    sys.exit(f"unexpected: {{args}}")
"""


class Crash(Exception):
    pass


@contextlib.contextmanager
def crash(owner, name, after):
    real = getattr(owner, name)

    def run(*args, **kwargs):
        if after:
            real(*args, **kwargs)
        raise Crash()
    with mock.patch.object(owner, name, run):
        yield


class PublishTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)
        self.save_pulls([])

    def save_pulls(self, pulls, **more):
        (self.bin / "gh.json").write_text(json.dumps({"pulls": pulls, **more}))

    def github(self):
        return json.loads((self.bin / "gh.json").read_text())

    def input(self, text, name="tasks.md"):
        path = self.root / name
        path.write_bytes(text.encode("utf-8"))
        return str(path)

    def publish(self, *args, stdin=None):
        if stdin is None:
            return self.workq("publish", *args)
        with mock.patch("sys.stdin", io.StringIO(stdin)):
            return self.workq("publish", *args)

    def branch_tasks(self, branch):
        result = subprocess.run(["git", "-C", str(self.remote), "show", f"{branch}:TASKS.md"],
                                check=True, capture_output=True)
        return result.stdout

    def pr_branches(self):
        return [branch for branch in git(self.remote, "for-each-ref",
                                         "--format=%(refname:short)",
                                         "refs/heads/workq-publish").splitlines() if branch]

    def test_boxes_go_under_their_file_heading_or_a_new_heading_at_the_end(self):
        self.tasks("- [ ] Existing.")
        path = self.input("""## Work

- [ ] New task.
  - [ ] Step one.
  - [ ] Step two.

- [ ] Second task.

## Later

- [ ] Future task.
""")
        code, out, err = self.publish(path)
        self.assertEqual((code, err), (0, ""))
        [pull] = self.github()["pulls"]
        self.assertEqual((pull["number"], pull["baseRefName"]), (100, "trunk"))
        branch = pull["headRefName"]
        self.assertTrue(branch.startswith("workq-publish/"))
        self.assertIn("100", out)
        text = self.branch_tasks(branch).decode()
        self.assertEqual(text, (
            "## Work\n\n- [ ] Existing.\n\n- [ ] New task.\n  - [ ] Step one.\n"
            "  - [ ] Step two.\n\n- [ ] Second task.\n\n## Later\n\n- [ ] Future task.\n"
            "\n<!-- end of tasks -->\n"))

    def test_the_section_option_overrides_the_file_heading(self):
        self.tasks("- [ ] Existing.")
        path = self.input("## Ignored\n\n- [ ] First.\n\n- [ ] Second.\n")
        code, _, err = self.publish(path, "--section", "Work")
        self.assertEqual((code, err), (0, ""))
        branch = self.github()["pulls"][0]["headRefName"]
        text = self.branch_tasks(branch).decode()
        self.assertEqual(text, "## Work\n\n- [ ] Existing.\n\n- [ ] First.\n\n- [ ] Second.\n"
                               "\n<!-- end of tasks -->\n")

    def test_mistyped_boxes_are_reported_and_nothing_is_published(self):
        self.tasks("- [ ] Existing.")
        path = self.input("- [ ] Good.\n- [ ]No space.\n- [] No blank.\n-[ ] Tight.\n")
        before = git(self.remote, "for-each-ref")
        code, out, err = self.publish(path, "--section", "Work")
        self.assertEqual((code, out), (1, ""))
        for line in (2, 3, 4):
            self.assertIn(f"line {line}: malformed box", err)
        self.assertNotIn("line 1:", err)
        self.assertEqual(git(self.remote, "for-each-ref"), before)
        self.assertEqual(self.github()["pulls"], [])

    def test_a_needs_on_the_box_line_is_refused_and_nothing_is_published(self):
        self.tasks("- [ ] (reader) Read.")
        path = self.input("## Work\n\n- [ ] Add import. Needs: reader\n- [ ] Ask. `Needs: reader`\n")
        before = git(self.remote, "for-each-ref")
        code, out, err = self.publish(path)
        self.assertEqual((code, out), (1, ""))
        self.assertIn('line 3: its box line has "Needs: reader", which is ignored there', err)
        self.assertNotIn("line 4:", err)
        self.assertEqual(git(self.remote, "for-each-ref"), before)
        self.assertEqual(self.github()["pulls"], [])

    def test_a_box_without_a_heading_names_the_section_option(self):
        self.tasks("- [ ] Existing.")
        before = git(self.remote, "for-each-ref")
        code, out, err = self.publish(self.input("- [ ] No heading.\n"))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("line 1: the box is not under a heading", err)
        self.assertIn("--section", err)
        self.assertEqual(git(self.remote, "for-each-ref"), before)
        self.assertEqual(self.github()["pulls"], [])

    def test_a_retry_does_not_open_a_duplicate_after_the_target_moved(self):
        self.tasks("- [ ] Existing.")
        path = self.input("## Work\n\n- [ ] New.\n")
        with crash(Queue, "push_branch", True), self.assertRaises(Crash):
            self.publish(path)
        self.assertEqual(self.github()["pulls"], [])
        self.tasks("- [ ] Existing.", "- [ ] New.")
        code, out, err = self.publish(path)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("line 3: duplicates existing task", err)
        self.assertEqual(self.github()["pulls"], [])

    def test_duplicates_within_one_file_are_refused(self):
        self.tasks("- [ ] Existing.")
        path = self.input("## Work\n\n- [ ] Same.\n- [ ] Same.\n")
        before = git(self.remote, "for-each-ref")
        code, out, err = self.publish(path)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("line 4: duplicates the task on line 3", err)
        self.assertEqual(git(self.remote, "for-each-ref"), before)
        self.assertEqual(self.github()["pulls"], [])

    def test_a_closed_pull_request_is_refused_instead_of_publishing_again(self):
        self.tasks("- [ ] Existing.")
        path = self.input("## Work\n\n- [ ] New.\n")
        code, _, err = self.publish(path)
        self.assertEqual((code, err), (0, ""))
        pulls = self.github()["pulls"]
        pulls[0]["state"] = "CLOSED"
        self.save_pulls(pulls)
        code, out, err = self.publish(path)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("was closed without merging", err)
        self.assertEqual(len(self.github()["pulls"]), 1)

    def test_an_open_pull_request_to_another_base_is_refused(self):
        self.tasks("- [ ] Existing.")
        path = self.input("## Work\n\n- [ ] New.\n")
        code, _, err = self.publish(path)
        self.assertEqual((code, err), (0, ""))
        pulls = self.github()["pulls"]
        pulls[0]["baseRefName"] = "elsewhere"
        self.save_pulls(pulls)
        code, out, err = self.publish(path)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("goes to elsewhere, not trunk", err)
        self.assertEqual(len(self.github()["pulls"]), 1)

    def test_dry_run_prints_a_diff_and_changes_nothing(self):
        self.tasks("- [ ] Existing.")
        path = self.input("## Work\n\n- [ ] New task.\n")
        before_refs = git(self.remote, "for-each-ref")
        code, out, err = self.publish(path, "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("+- [ ] New task.", out)
        self.assertEqual(git(self.remote, "for-each-ref"), before_refs)
        self.assertEqual(self.github()["pulls"], [])

    def test_boxes_can_come_from_stdin(self):
        self.tasks("- [ ] Existing.")
        code, _, err = self.publish("-", stdin="## Work\n\n- [ ] From stdin.\n")
        self.assertEqual((code, err), (0, ""))
        branch = self.github()["pulls"][0]["headRefName"]
        self.assertIn("- [ ] From stdin.", self.branch_tasks(branch).decode())

    def test_an_end_marker_above_a_box_typed_below_it_is_removed(self):
        marker = "<!-- end of tasks -->\n"
        example = f"```markdown\n- [ ] Example.\n\n{marker}```\n"
        source = f"## Work\n\n{example}\n- [ ] One.\n\n{marker}\n- [ ] Typed by hand.\n"
        ended = ensure_end_marker(source)
        self.assertEqual(ended, f"## Work\n\n{example}\n- [ ] One.\n\n- [ ] Typed by hand.\n\n"
                                f"{marker}")
        self.assertEqual(ensure_end_marker(ended), ended)
        self.assertEqual([task.text for task in parse_tasks(ended)], ["One.", "Typed by hand."])

    def test_an_existing_end_marker_stays_at_the_end_once(self):
        self.push("trunk", "TASKS.md",
                  "## Work\n\n- [ ] Existing.\n\n<!-- end of tasks -->\n")
        path = self.input("## Work\n\n- [ ] New task.\n")
        code, _, err = self.publish(path)
        self.assertEqual((code, err), (0, ""))
        text = self.branch_tasks(self.github()["pulls"][0]["headRefName"]).decode()
        self.assertEqual(text, "## Work\n\n- [ ] Existing.\n\n- [ ] New task.\n"
                               "\n<!-- end of tasks -->\n")
        self.assertEqual(text.count("<!-- end of tasks -->"), 1)

    def _merge_worker_checking_last_box(self, publish_text):
        base = "## Work\n\n- [ ] Last.\n\n<!-- end of tasks -->\n"
        start = self.push("trunk", "TASKS.md", base)
        worker = "workq/wq-0000000a/at-0000000a"
        git(self.remote, "update-ref", f"refs/heads/{worker}", start)
        self.push(worker, "TASKS.md",
                  "## Work\n\n- [x] Last. <!-- workq:wq-0000000a -->\n"
                  "\n<!-- end of tasks -->\n")
        code, _, err = self.publish(self.input(publish_text))
        self.assertEqual((code, err), (0, ""))
        target = self.github()["pulls"][0]["headRefName"]
        git(self.remote, "update-ref", "refs/heads/trunk",
            git(self.remote, "rev-parse", target))
        work = self.root / "merge-check"
        subprocess.run(["git", "clone", "--quiet", str(self.remote), str(work)], check=True)
        git(work, "config", "user.email", "test@example.invalid")
        git(work, "config", "user.name", "test")
        git(work, "fetch", "--quiet", "origin", target, worker)
        git(work, "checkout", "--quiet", "-B", "target", f"origin/{target}")
        merge = subprocess.run(
            ["git", "-C", str(work), "merge", "--no-ff", "--no-edit", f"origin/{worker}"],
            capture_output=True, text=True)
        self.assertEqual(merge.returncode, 0, merge.stderr)
        return (work / "TASKS.md").read_text(encoding="utf-8")

    def test_a_published_box_merges_cleanly_with_a_branch_checking_the_last_box(self):
        text = self._merge_worker_checking_last_box("## Work\n\n- [ ] New after last.\n")
        self.assertIn("- [x] Last.", text)
        self.assertIn("- [ ] New after last.", text)
        self.assertNotIn("<<<<<<<", text)
        self.assertTrue(text.endswith("\n\n<!-- end of tasks -->\n"))

    def test_a_published_section_merges_cleanly_with_a_branch_checking_the_last_box(self):
        text = self._merge_worker_checking_last_box("## Later\n\n- [ ] Future task.\n")
        self.assertIn("- [x] Last.", text)
        self.assertIn("## Later\n\n- [ ] Future task.", text)
        self.assertNotIn("<<<<<<<", text)
        self.assertTrue(text.endswith("\n\n<!-- end of tasks -->\n"))

    def test_steps_and_needs_are_published(self):
        self.tasks("- [ ] (reader) Read.")
        path = self.input("""## Work

- [ ] (writer) Write.
  Needs: reader
  - [ ] First.
  - [ ] Second.
""")
        code, _, err = self.publish(path)
        self.assertEqual((code, err), (0, ""))
        branch = self.github()["pulls"][0]["headRefName"]
        text = self.branch_tasks(branch).decode()
        self.assertIn("- [ ] (writer) Write.\n  Needs: reader\n  - [ ] First.\n  - [ ] Second.\n",
                      text)
        self.assertTrue(text.endswith("\n\n<!-- end of tasks -->\n"))

    def test_each_refusal_is_reported_with_its_file_line_and_nothing_is_published(self):
        self.tasks("- [ ] Open.", "- [x] Done in tasks.")
        self.push("trunk", "COMPLETED.md",
                  "# Completed tasks\n\n## trunk\n\n### wq-0000000a: PR 1, 2026-01-01, alice\n\n"
                  "- [x] Finished. <!-- workq:wq-0000000a -->\n")
        path = self.input("""## Work

- [ ] 
- [x] Already done.
- [ ] Open.
- [ ] Finished.
- [ ] Missing need.
  Needs: nobody
""")
        before = git(self.remote, "for-each-ref")
        code, out, err = self.publish(path)
        self.assertEqual((code, out), (1, ""))
        for part in ("line 3: malformed", "line 4: already checked",
                     "line 5: duplicates existing task", "line 6: duplicates existing task",
                     "line 7: it needs nobody, which no task has"):
            self.assertIn(part, err)
        self.assertEqual(git(self.remote, "for-each-ref"), before)
        self.assertEqual(self.github()["pulls"], [])

    def test_a_missing_heading_is_added_at_the_end(self):
        self.tasks("- [ ] Existing.")
        path = self.input("## Brand New\n\n- [ ] Fresh.\n")
        code, _, err = self.publish(path)
        self.assertEqual((code, err), (0, ""))
        text = self.branch_tasks(self.github()["pulls"][0]["headRefName"]).decode()
        self.assertEqual(text, "## Work\n\n- [ ] Existing.\n\n## Brand New\n\n- [ ] Fresh.\n"
                               "\n<!-- end of tasks -->\n")

    def test_crlf_files_keep_their_line_endings(self):
        self.push("trunk", "TASKS.md", "## Work\r\n\r\n- [ ] Existing.\r\n")
        path = self.input("## Work\r\n\r\n- [ ] New task.\r\n")
        code, _, err = self.publish(path)
        self.assertEqual((code, err), (0, ""))
        data = self.branch_tasks(self.github()["pulls"][0]["headRefName"])
        self.assertEqual(data, b"## Work\r\n\r\n- [ ] Existing.\r\n\r\n- [ ] New task.\r\n"
                               b"\r\n<!-- end of tasks -->\r\n")

    def test_a_null_target_says_so_and_changes_nothing(self):
        self.tasks("- [ ] Existing.")
        self.config('{"target": null}')
        before = git(self.remote, "for-each-ref")
        code, out, err = self.publish(self.input("- [ ] New.\n"))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no work is offered", err)
        self.assertIn("null", err)
        self.assertEqual(git(self.remote, "for-each-ref"), before)

    def test_merge_merges_the_pull_request_or_leaves_it_open_on_refusal(self):
        self.tasks("- [ ] Existing.")
        path = self.input("## Work\n\n- [ ] New.\n")
        self.save_pulls([], merge_error="Pull request is not mergeable")
        code, _, err = self.publish(path, "--merge")
        self.assertEqual(code, 1)
        self.assertIn("not mergeable", err)
        [pull] = self.github()["pulls"]
        self.assertEqual(pull["state"], "OPEN")
        self.save_pulls([pull])
        code, out, err = self.publish(path, "--merge")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("and merged it", out)
        self.assertNotIn("already", out)
        [merged] = self.github()["pulls"]
        self.assertEqual((merged["number"], merged["state"]), (pull["number"], "MERGED"))
        code, out, err = self.publish(path, "--merge")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("already published", out)
        self.assertEqual(len(self.github()["pulls"]), 1)

    def test_wait_merges_once_the_checks_are_done_or_leaves_the_pull_request_open(self):
        self.tasks("- [ ] Existing.")
        path = self.input("## Work\n\n- [ ] New task.\n")
        check = {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE"}
        self.save_pulls([], checks=[check])
        with test_check_wait.Clock().running():
            code, _, err = self.publish(path, "--wait")
        self.assertEqual(code, 1)
        self.assertIn("failed check: tests is FAILURE", err)
        self.assertIn("running this again carries on", err)
        [pull] = self.github()["pulls"]
        self.assertEqual(pull["state"], "OPEN")

        self.save_pulls([pull], checks=[{**check, "status": "IN_PROGRESS", "conclusion": None}])
        def pass_the_check():
            if self.github()["pulls"][0]["state"] == "OPEN":
                self.save_pulls([pull], checks=[{**check, "conclusion": "SUCCESS"}])
        with test_check_wait.Clock(pass_the_check).running():
            code, out, err = self.publish(path, "--wait")
        self.assertEqual(code, 0, err)
        self.assertIn("waiting for PR 100: tests is IN_PROGRESS", err)
        self.assertIn("and merged it", out)
        [merged] = self.github()["pulls"]
        self.assertEqual(merged["state"], "MERGED")
        merge = [call for call in self.gh_calls() if call[:2] == ["pr", "merge"]][-1]
        self.assertIn("--match-head-commit", merge)

    def test_a_failure_at_each_stage_carries_on_without_a_second_publication(self):
        for owner, name, after in (
                (Queue, "commit", False), (Queue, "commit", True),
                (Queue, "push_branch", False), (Queue, "push_branch", True),
                (PullRequests, "create", False), (PullRequests, "create", True),
                (PullRequests, "merge", False), (PullRequests, "merge", True)):
            with self.subTest(owner=owner.__name__, name=name, after=after):
                self.save_pulls([])
                for ref in git(self.remote, "for-each-ref", "--format=%(refname)",
                               "refs/heads/workq-publish").splitlines():
                    git(self.remote, "update-ref", "-d", ref)
                self.tasks("- [ ] Existing.")
                path = self.input("## Work\n\n- [ ] New.\n")
                with crash(owner, name, after), self.assertRaises(Crash):
                    self.publish(path, "--merge")
                code, _, err = self.publish(path, "--merge")
                self.assertEqual(code, 0, err)
                pulls = self.github()["pulls"]
                self.assertEqual(len(pulls), 1)
                self.assertEqual(pulls[0]["state"], "MERGED")
                self.assertEqual(self.branch_tasks(pulls[0]["headRefName"]).decode(),
                                 "## Work\n\n- [ ] Existing.\n\n- [ ] New.\n"
                                 "\n<!-- end of tasks -->\n")
                self.assertEqual(len(self.pr_branches()), 1)


if __name__ == "__main__":
    unittest.main()
