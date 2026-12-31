"""`workq review`, against a local bare repo and a stand-in for `gh`."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

from tests import test_submitting
from tests.repos import git, link_program

REVIEW_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
if args[:2] != ["pr", "view"]:
    sys.exit("unexpected gh call: " + repr(args))
number = int(args[2])
fields = args[args.index("--json") + 1]
state = json.loads((here / "pr.json").read_text())
if state["number"] != number:
    sys.exit(f"no pull request {{number}}")
if fields == "files":
    key = "files"
elif fields == "statusCheckRollup":
    key = "statusCheckRollup"
else:
    key = "core"
if key in state.get("fail", {{}}):
    sys.exit(state["fail"][key])
if key == "files":
    print(json.dumps({{"files": state.get("files", [])}}))
elif key == "statusCheckRollup":
    print(json.dumps({{"statusCheckRollup": state.get("statusCheckRollup", [])}}))
else:
    data = {{}}
    for name in fields.split(","):
        if name not in state:
            sys.exit(f"missing field {{name}}")
        data[name] = state[name]
    print(json.dumps(data))
"""


class ReviewTest(test_submitting.SubmittingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", REVIEW_GH)

    def make_pr(self, claim, number=5, **overrides):
        git(self.repo, "push", "--quiet", "origin", claim.branch)
        self.queue.submit(claim.task, claim.attempt, number)
        state = {
            "number": number,
            "state": "OPEN",
            "baseRefName": "trunk",
            "headRefName": claim.branch,
            "isCrossRepository": False,
            "comments": [
                {"body": "Maintainer note: looks worth a look."},
                {"body": f"Task: {claim.task}\nAttempt: {claim.attempt}\n"
                         f"PR: https://example.invalid/pull/{number}\nFinal state: submitted\n\n"
                         "Implemented the task and ran the tests."},
            ],
            "files": [{"path": "parser.py"}],
            "statusCheckRollup": [
                {"__typename": "CheckRun", "name": "tests", "status": "COMPLETED",
                 "conclusion": "SUCCESS", "completedAt": "2999-01-01T00:00:00Z",
                 "detailsUrl": "https://example.invalid/check/tests"},
            ],
        }
        state.update(overrides)
        (self.bin / "pr.json").write_text(json.dumps(state))
        return state

    def review(self, pull="5", *options):
        return self.workq("review", str(pull), *options)

    def test_a_clean_pull_request_has_all_the_facts(self):
        self.claim = self.start()
        self.make_pr(self.claim)
        before = (git(self.repo, "status", "--porcelain"),
                  git(self.repo, "rev-parse", "HEAD"),
                  git(self.remote, "for-each-ref"))
        code, out, err = self.review("5", "--diff")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("PR 5: open", out)
        self.assertIn(f"Task: {self.claim.task}", out)
        self.assertIn(test_submitting.TEXT, out)
        self.assertIn("Worker: bob", out)
        self.assertIn(f"Attempt: {self.claim.attempt}", out)
        self.assertIn("parser.py", out)
        self.assertIn("tests: SUCCESS", out)
        self.assertIn("Implemented the task and ran the tests.", out)
        self.assertIn("Merge: clean", out)
        self.assertIn("Target moved since checks ran: no", out)
        self.assertIn("diff --git", out)
        self.assertNotIn("Warning:", out)
        self.assertNotIn("Could not read:", out)
        after = (git(self.repo, "status", "--porcelain"),
                 git(self.repo, "rev-parse", "HEAD"),
                 git(self.remote, "for-each-ref"))
        self.assertEqual(after, before)

        code, out, err = self.review("5", "--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual(data["number"], 5)
        self.assertEqual(data["state"], "open")
        self.assertEqual(data["branch"], self.claim.branch)
        self.assertEqual(data["target"], "trunk")
        self.assertEqual(data["task"]["id"], self.claim.task)
        self.assertEqual(data["task"]["text"], test_submitting.TEXT)
        self.assertEqual(data["worker"], "bob")
        self.assertEqual(data["attempt"], self.claim.attempt)
        self.assertEqual(data["files"], ["parser.py"])
        self.assertEqual(data["checks"][0]["name"], "tests")
        self.assertEqual(data["checks"][0]["result"], "SUCCESS")
        self.assertIn("Implemented the task", data["report"])
        self.assertEqual(data["merge"], {"clean": True, "conflicts": []})
        self.assertIs(data["target_moved_since_checks"], False)
        self.assertEqual(data["warnings"], [])
        self.assertEqual(data["errors"], [])
        self.assertIsNone(data["diff"])

        code, out, err = self.review(self.claim.task)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("PR 5: open", out)

    def test_a_conflict_is_reported(self):
        self.claim = self.start()
        self.make_pr(self.claim)
        self.push("trunk", "parser.py", "other\n")
        code, out, err = self.review("5")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Merge: conflict", out)
        self.assertIn("parser.py", out)
        self.assertIn("GitHub does not run checks", out)
        self.assertIn("conflict", out.lower())
        code, out, err = self.review("5", "--json")
        data = json.loads(out)
        self.assertEqual(data["merge"], {"clean": False, "conflicts": ["parser.py"]})
        self.assertTrue(any("GitHub does not run checks" in warning
                            for warning in data["warnings"]))

    def test_a_failed_check_is_reported(self):
        self.claim = self.start()
        self.make_pr(self.claim, statusCheckRollup=[
            {"__typename": "CheckRun", "name": "tests", "status": "COMPLETED",
             "conclusion": "FAILURE", "completedAt": "2999-01-01T00:00:00Z"},
            {"__typename": "StatusContext", "context": "lint", "state": "SUCCESS",
             "updatedAt": "2999-01-01T00:00:00Z"},
        ])
        code, out, err = self.review("5")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("tests: FAILURE", out)
        self.assertIn("lint: SUCCESS", out)
        code, out, err = self.review("5", "--json")
        data = json.loads(out)
        self.assertEqual([(item["name"], item["result"]) for item in data["checks"]],
                         [("tests", "FAILURE"), ("lint", "SUCCESS")])

    def test_target_moved_since_the_checks_ran(self):
        self.claim = self.start()
        self.make_pr(self.claim, statusCheckRollup=[
            {"__typename": "CheckRun", "name": "tests", "status": "COMPLETED",
             "conclusion": "SUCCESS", "completedAt": "1999-01-01T00:00:00Z"},
        ])
        code, out, err = self.review("5")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Target moved since checks ran: yes", out)
        code, out, err = self.review("5", "--json")
        self.assertIs(json.loads(out)["target_moved_since_checks"], True)

    def test_a_pull_request_that_no_task_belongs_to(self):
        base = self.tasks("- [ ] Work item.")
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        git(self.repo, "checkout", "--quiet", "-b", "random-branch", base)
        (self.repo / "extra.txt").write_text("extra\n", newline="\n")
        git(self.repo, "add", "extra.txt")
        git(self.repo, "commit", "--quiet", "-m", "Extra")
        git(self.repo, "push", "--quiet", "origin", "random-branch")
        (self.bin / "pr.json").write_text(json.dumps({
            "number": 7, "state": "OPEN", "baseRefName": "trunk",
            "headRefName": "random-branch", "isCrossRepository": False,
            "comments": [{"body": "No task markers here."}],
            "files": [{"path": "extra.txt"}],
            "statusCheckRollup": [],
        }))
        code, out, err = self.review("7")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Task: none", out)
        self.assertIn("Worker: unknown", out)
        self.assertIn("no task record belongs to this pull request", out)
        self.assertIn("extra.txt", out)
        self.assertIn("Merge: clean", out)
        data = json.loads(self.review("7", "--json")[1])
        self.assertIsNone(data["task"])
        self.assertIsNone(data["worker"])

    def test_nothing_from_the_pull_request_runs_without_test(self):
        self.claim = self.start()
        marker = self.root / "marker.txt"
        (self.repo / "marker.py").write_text(
            f"open({str(marker)!r}, 'w').write('ran')\n", newline="\n", encoding="utf-8")
        git(self.repo, "add", "marker.py")
        git(self.repo, "commit", "--quiet", "-m", "Add marker script")
        self.make_pr(self.claim, files=[{"path": "parser.py"}, {"path": "marker.py"}])
        code, out, err = self.review("5", "--diff")
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(marker.exists())
        command = f'"{sys.executable}" marker.py'
        code, out, err = self.review("5", "--test", command)
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(marker.exists())
        self.assertIn(f"Test: {command} — passed, exit 0, in ", out)
        data = json.loads(self.review("5", "--test", command, "--json")[1])
        self.assertEqual((data["test"]["command"], data["test"]["exit_code"]),
                         (command, 0))

    def test_a_component_that_cannot_be_read_is_named_and_the_rest_shown(self):
        self.claim = self.start()
        self.make_pr(self.claim, fail={"statusCheckRollup": "gh: connection reset"})
        code, out, err = self.review("5")
        self.assertEqual((code, err), (1, ""))
        self.assertIn("Checks: could not read", out)
        self.assertIn("Could not read:", out)
        self.assertIn("checks:", out)
        self.assertIn("Merge: clean", out)
        self.assertIn("parser.py", out)
        data = json.loads(self.review("5", "--json")[1])
        self.assertIsNone(data["checks"])
        self.assertTrue(any(error.startswith("checks:") for error in data["errors"]))

    def test_plain_warnings_for_sensitive_changes_and_other_boxes(self):
        self.claim = self.start()
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        (self.repo / "TASKS.md").write_text(
            git(self.repo, "show", "HEAD:TASKS.md").replace("- [ ] Another task.",
                                                             "- [x] Another task.") + "\n",
            newline="\n")
        for path in (".github/workflows/ci.yml", "AGENTS.md", "CLAUDE.md"):
            full = self.repo / path
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text("changed\n", newline="\n", encoding="utf-8")
        git(self.repo, "add", "TASKS.md", ".github/workflows/ci.yml", "AGENTS.md", "CLAUDE.md")
        git(self.repo, "commit", "--quiet", "-m", "Touch sensitive files and another box")
        self.make_pr(self.claim, files=[{"path": "parser.py"}, {"path": "TASKS.md"},
                                        {"path": ".github/workflows/ci.yml"},
                                        {"path": "AGENTS.md"}, {"path": "CLAUDE.md"}])
        code, out, err = self.review("5")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("changes .github/", out)
        self.assertIn("changes AGENTS.md", out)
        self.assertIn("changes CLAUDE.md", out)
        self.assertIn("changes boxes in TASKS.md other than its own", out)
        data = json.loads(self.review("5", "--json")[1])
        self.assertEqual(len(data["warnings"]), 4)

    def test_a_fork_fetches_its_pull_ref_and_is_not_matched_to_a_claim(self):
        self.claim = self.start()
        self.make_pr(self.claim, number=12, isCrossRepository=True,
                     files=[{"path": "fork.txt"}])
        base = self.claim.base
        git(self.repo, "checkout", "--quiet", "-b", "fork-temp", base)
        (self.repo / "fork.txt").write_text("fork work\n", newline="\n")
        git(self.repo, "add", "fork.txt")
        git(self.repo, "commit", "--quiet", "-m", "Fork work")
        git(self.repo, "push", "--quiet", "origin", "fork-temp:refs/pull/12/head")
        code, out, err = self.review("12", "--diff")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Task: none", out)
        self.assertIn("no task record belongs to this pull request", out)
        self.assertIn("Merge: clean", out)
        self.assertIn("fork.txt", out)
        self.assertNotIn("parser.py", out)

    def test_a_fork_never_falls_back_to_the_branch_name(self):
        self.claim = self.start()
        self.make_pr(self.claim, number=13, isCrossRepository=True,
                     files=[{"path": "parser.py"}])
        code, out, err = self.review("13", "--diff")
        self.assertEqual((code, err), (1, ""))
        self.assertIn("from the fork", out)
        self.assertNotIn("diff --git", out)

    def test_a_new_target_task_is_not_a_warning_about_other_boxes(self):
        self.claim = self.start()
        self.make_pr(self.claim)
        tasks = git(self.remote, "show", "trunk:TASKS.md")
        self.push("trunk", "TASKS.md", tasks + "\n- [ ] Added on the target.\n")
        code, out, err = self.review("5")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("boxes in TASKS.md other than its own", out)

    def test_target_moved_uses_the_earliest_check_start(self):
        self.claim = self.start()
        self.make_pr(self.claim, statusCheckRollup=[
            {"__typename": "CheckRun", "name": "slow", "status": "COMPLETED",
             "conclusion": "SUCCESS", "startedAt": "1999-01-01T00:00:00Z",
             "completedAt": "2999-01-01T00:00:00Z"},
            {"__typename": "CheckRun", "name": "later", "status": "COMPLETED",
             "conclusion": "SUCCESS", "startedAt": "2999-01-01T00:00:00Z",
             "completedAt": "2999-01-01T00:00:00Z"},
        ])
        code, out, err = self.review("5")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Target moved since checks ran: yes", out)

    def test_a_failing_test_exits_with_1(self):
        self.claim = self.start()
        self.make_pr(self.claim)
        script = self.root / "failing_test.py"
        script.write_text("raise SystemExit(3)\n", newline="\n")
        command = f'"{sys.executable}" "{script}"'
        code, out, err = self.review("5", "--test", command)
        self.assertEqual((code, err), (1, ""))
        self.assertIn("exit 3", out)

    def run_test(self, source, *args):
        """Review with a test that runs `source`, and return the status and the output."""
        script = self.root / "output_test.py"
        script.write_text(source, newline="\n", encoding="utf-8")
        return self.review("5", "--test", f'"{sys.executable}" "{script}"', *args)

    def shown(self, out):
        """Return the line about what was left out, the output lines shown, and the log."""
        lines = out.split("\n")
        start = next(i for i, line in enumerate(lines) if line.startswith("Test: ")) + 1
        note, log = lines[start].strip("() ").split("; the whole output is in ")
        output = []
        for line in lines[start + 1:]:
            if not line.startswith("  "):
                break
            output.append(line[2:])
        log = Path(log.removesuffix(")"))
        self.addCleanup(log.unlink, missing_ok=True)
        self.assertFalse(log.resolve().is_relative_to(self.repo.resolve()))
        return note, output, log

    def test_a_pass_shows_the_last_5_lines_and_a_failure_the_last_40(self):
        self.claim = self.start()
        self.make_pr(self.claim)
        for status, word, kept in ((0, "passed", 5), (3, "FAILED", 40)):
            with self.subTest(status=status):
                code, out, err = self.run_test(
                    f"for n in range(100): print('line', n)\nraise SystemExit({status})\n")
                self.assertEqual((code, err), (int(bool(status)), ""))
                self.assertIn(f" — {word}, exit {status}, in ", out)
                note, output, log = self.shown(out)
                self.assertEqual(note, f"left out {100 - kept} earlier lines")
                self.assertEqual(output, [f"line {n}" for n in range(100 - kept, 100)])
                self.assertEqual(log.read_text().splitlines(),
                                 [f"line {n}" for n in range(100)])

    def test_control_characters_and_long_lines_are_shown_safely(self):
        self.claim = self.start()
        self.make_pr(self.claim)
        code, out, err = self.run_test(
            "import sys\n"
            "sys.stdout.buffer.write(b'\\x1b[2Jred\\x07\\x00\\x0c\\tend\\n' + b'a' * 2000)\n")
        self.assertEqual((code, err), (0, ""))
        for character in "\x1b\x07\x00\x0c":
            self.assertNotIn(character, out)
        note, output, log = self.shown(out)
        self.assertEqual(note, "left out 1500 characters of long lines")
        self.assertEqual(output, ["\\x1b[2Jred\\x07\\x00\\x0c\tend", "a" * 500 + " [cut]"])
        self.assertEqual(log.read_bytes(), b"\x1b[2Jred\x07\x00\x0c\tend\n" + b"a" * 2000)

    def test_output_without_a_line_break_and_no_output(self):
        self.claim = self.start()
        self.make_pr(self.claim)
        for source, note, output in (("print('x', end='')\n", "nothing left out", ["x"]),
                                     ("pass\n", "no output", [])):
            with self.subTest(source=source):
                code, out, err = self.run_test(source)
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(self.shown(out)[:2], (note, output))

    def test_json_has_the_whole_output(self):
        self.claim = self.start()
        self.make_pr(self.claim)
        code, out, err = self.run_test("for n in range(100): print(n)\n", "--json")
        self.assertEqual((code, err), (0, ""))
        test = json.loads(out)["test"]
        self.addCleanup(Path(test["log"]).unlink, missing_ok=True)
        self.assertEqual(test["output"].split(), [str(n) for n in range(100)])
        self.assertIsInstance(test["seconds"], float)

    def test_a_test_that_cannot_run_on_a_conflict_exits_with_1(self):
        self.claim = self.start()
        self.make_pr(self.claim)
        self.push("trunk", "parser.py", "other\n")
        script = self.root / "never_runs.py"
        script.write_text("raise SystemExit(0)\n", newline="\n")
        command = f'"{sys.executable}" "{script}"'
        code, out, err = self.review("5", "--test", command)
        self.assertEqual((code, err), (1, ""))
        self.assertIn("not run: the pull request does not merge cleanly", out)

    def test_the_help_warns_that_test_runs_the_pull_request(self):
        result = subprocess.run(
            [sys.executable, "-m", "workq", "review", "--help"],
            cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        help_text = " ".join(result.stdout.split())
        self.assertIn("this runs the pull request's code on this machine", help_text)
        self.assertIn("exits with 1", help_text)


if __name__ == "__main__":
    unittest.main()
