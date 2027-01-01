"""`workq propose`, against a local remote and a stand-in for `gh`."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from workq.github import GitHubError, Issues

FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
state_path = here / "gh.json"
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
if not state_path.exists():
    sys.exit("To get started with GitHub CLI, please run: gh auth login")
state = json.loads(state_path.read_text())
if state.get("issues_disabled"):
    sys.exit("GraphQL: Issues are disabled for this repository")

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

def issue_json(issue):
    return {{"number": issue["number"], "title": issue["title"], "body": issue["body"],
             "author": {{"login": issue["author"]}}}}

if args[0] == "api":
    endpoint = args[1]
    if "/collaborators/" in endpoint:
        user = endpoint.split("/")[-2]
        permission = state.get("permissions", {{}}).get(user)
        if permission is None:
            sys.exit("gh: Not Found (HTTP 404)")
        print(json.dumps({{"permission": permission}}))
    elif endpoint == "repos/{{owner}}/{{repo}}":
        print(json.dumps({{"has_issues": state.get("has_issues", True)}}))
    else:
        sys.exit(f"unexpected api: {{args}}")
elif args[:2] == ["issue", "list"]:
    opts = options(2)
    issues = [issue for issue in state.get("issues", [])
              if opts.get("--state", "open") in ("all", issue.get("state", "open"))
              and all(word in issue["title"].lower()
                      for word in opts.get("--search", "").replace("in:title", "").split())]
    issues = issues[:int(opts.get("--limit", 30))]
    print(json.dumps([issue_json(issue) for issue in issues]))
elif args[:2] == ["issue", "view"]:
    number = int(args[2])
    issue = next((i for i in state.get("issues", []) if i["number"] == number), None)
    if issue is None:
        sys.exit("issue not found")
    print(json.dumps(issue_json(issue)))
elif args[:2] == ["issue", "create"]:
    opts = options(2)
    assert opts["--body-file"] == "-", args
    body = sys.stdin.read()
    number = max((i["number"] for i in state.get("issues", [])), default=0) + 1
    state.setdefault("issues", []).append({{
        "number": number, "title": opts["--title"], "body": body,
        "author": state.get("viewer", "alice"), "state": "open"}})
    save()
    print(f"https://example.invalid/o/r/issues/{{number}}")
else:
    sys.exit(f"unexpected: {{args}}")
"""

TASKS = "## Work\n\n- [ ] Existing.\n"
NEW = "## Work\n\n- [ ] New task.\n- [ ] Another task.\n"


class ProposeTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)
        self.tasks("- [ ] Existing.")
        self.save(issues=[])

    def save(self, **state):
        current = self.github()
        current.update(state)
        (self.bin / "gh.json").write_text(json.dumps(current))

    def github(self):
        path = self.bin / "gh.json"
        if not path.exists():
            return {"issues": []}
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {"issues": []}

    def input(self, text, name="proposal.md"):
        path = self.root / name
        path.write_bytes(text.encode("utf-8"))
        return str(path)

    def propose(self, *args, stdin=None):
        if stdin is None:
            return self.workq("propose", *args)
        with mock.patch("sys.stdin", io.StringIO(stdin)):
            return self.workq("propose", *args)

    def issues(self):
        return self.github().get("issues", [])

    def test_propose_opens_one_issue_holding_the_file_without_touching_tasks(self):
        path = self.input(NEW)
        before = (git(self.remote, "for-each-ref"), git(self.remote, "show", "trunk:TASKS.md"))
        code, out, err = self.propose(path)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("2 task(s)", out)
        self.assertIn("#1", out)
        [issue] = self.issues()
        self.assertEqual((issue["number"], issue["body"]), (1, NEW))
        self.assertTrue(issue["title"].startswith("[workq-proposal "))
        self.assertIn("[workq-proposal ", issue["title"])
        after = (git(self.remote, "for-each-ref"), git(self.remote, "show", "trunk:TASKS.md"))
        self.assertEqual(after, before)
        code, out, err = self.propose("-", stdin=NEW)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("already open", out)
        self.assertEqual(len(self.issues()), 1)

    def test_plain_idea_keeps_its_title_and_text_and_reuses_the_issue(self):
        idea = "Show waiting tasks\n\n  Keep this indentation.\n"
        path = self.input(idea)
        code, out, err = self.propose(path)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("proposed idea", out)
        [issue] = self.issues()
        self.assertEqual(issue["title"], "Show waiting tasks")
        self.assertTrue(issue["body"].startswith(idea))
        self.assertIn("already open", self.propose("-", stdin=idea)[1])
        issue["state"] = "closed"
        self.save(issues=[issue])
        self.assertIn("closed", self.propose(path)[1])
        self.assertEqual(len(self.issues()), 1)

    def test_list_show_and_publish_an_idea(self):
        self.propose("-", stdin="More detail\n\nShow the reason.\n")
        self.propose("-", stdin=NEW)
        issues = self.issues()
        issues[0]["body"] = issues[0]["body"].replace("reason", "reason\x1b[31m")
        self.save(issues=issues)
        code, out, err = self.propose()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("idea  More detail", out)
        self.assertIn("tasks  [workq-proposal", out)
        code, out, err = self.propose("--show", "1")
        self.assertEqual(code, 0)
        self.assertEqual(out, "More detail\n\nShow the reason [31m.\n")
        code, out, err = self.workq("publish", self.input(out), "--dry-run")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no task yet", err)

    def test_a_long_first_line_is_shortened_in_the_title_only(self):
        idea = "Show " + "waiting tasks " * 30 + "\n\nMore.\n"
        self.assertEqual(self.propose("-", stdin=idea)[0], 0)
        [issue] = self.issues()
        self.assertEqual(len(issue["title"]), 256)
        self.assertTrue(issue["title"].endswith("..."))
        self.assertTrue(issue["body"].startswith(idea))
        self.save(issues=[{**issue, "state": "closed"}])
        self.assertIn("closed", self.propose("-", stdin=idea)[1])

    def test_an_idea_is_still_one_after_its_line_endings_change(self):
        idea = "Show waiting tasks\n\nSay why.\n"
        self.assertEqual(self.propose("-", stdin=idea)[0], 0)
        [issue] = self.issues()
        self.save(issues=[{**issue, "body": issue["body"].replace("\n", "\r\n")}])
        self.assertIn("idea  Show waiting tasks", self.propose()[1])
        self.assertEqual(self.propose("--show", "1")[:2], (0, idea))
        out = self.propose("-", stdin=idea)[1]
        self.assertIn("already open", out)
        self.assertNotIn("edited", out)
        self.assertEqual(len(self.issues()), 1)

    def test_many_closed_issues_do_not_stop_a_new_idea(self):
        idea = "Show waiting tasks\n"
        self.assertEqual(self.propose("-", stdin=idea)[0], 0)
        copy = {**self.issues()[0], "state": "closed"}
        other = {"title": "Something else", "body": "", "author": "alice", "state": "closed"}
        many = [{**other, "number": number} for number in range(2, 1002)]
        # The closed copy is found among more issues than one listing returns.
        self.save(issues=[*many, copy])
        self.assertIn("closed", self.propose("-", stdin=idea)[1])
        # Even the search by title returns too many: the idea is opened.
        self.save(issues=[{**item, "title": "Show waiting tasks"} for item in many])
        code, out, err = self.propose("-", stdin=idea)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("proposed idea", out)

    def test_the_title_of_a_heading_has_no_hash(self):
        idea = "## Show waiting tasks\n\nMore.\n"
        self.assertEqual(self.propose("-", stdin=idea)[0], 0)
        [issue] = self.issues()
        self.assertEqual(issue["title"], "Show waiting tasks")
        self.assertTrue(issue["body"].startswith(idea))
        code, _, err = self.propose("-", stdin="#\n\nOnly a hash.\n")
        self.assertEqual(code, 1)
        self.assertIn("title", err)
        self.assertEqual(self.propose("-", stdin="#12 is confusing\n")[0], 0)
        self.assertEqual(self.issues()[-1]["title"], "#12 is confusing")

    def test_empty_input_is_rejected(self):
        code, out, err = self.propose(self.input(""))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("empty", err)
        self.assertEqual(self.issues(), [])

    def test_boxes_from_stdin_are_proposed(self):
        code, out, err = self.propose("-", stdin=NEW)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("#1", out)
        self.assertEqual(self.issues()[0]["body"], NEW)

    def test_a_malformed_box_is_reported_and_no_issue_is_opened(self):
        path = self.input("## Work\n\n- [ ] Good.\n- [ ]No space.\n")
        before = git(self.remote, "for-each-ref")
        code, out, err = self.propose(path)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("line 4: malformed box", err)
        self.assertEqual(self.issues(), [])
        self.assertEqual(git(self.remote, "for-each-ref"), before)

    def test_a_repeated_run_after_a_failed_create_reuses_the_issue(self):
        path = self.input(NEW)
        real_create = Issues.create

        def create_then_fail(issues, title, body):
            real_create(issues, title, body)
            raise GitHubError("network failed after creating")

        with mock.patch.object(Issues, "create", create_then_fail):
            code, _, err = self.propose(path)
        self.assertEqual(code, 1)
        self.assertIn("network failed", err)
        self.assertEqual(len(self.issues()), 1)
        code, out, err = self.propose(path)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("already open", out)
        self.assertIn("#1", out)
        self.assertEqual(len(self.issues()), 1)

    def test_list_shows_authors_and_write_access_and_sanitizes_titles(self):
        self.save(issues=[
            {"number": 2, "title": "[workq-proposal abcdefabcdef] Bad\x1b[31m title", "body": "",
             "author": "bob", "state": "open"},
            {"number": 1, "title": "[workq-proposal 123456789abc] Good", "body": "",
             "author": "alice", "state": "open"},
            {"number": 3, "title": "ordinary issue", "body": "", "author": "alice",
             "state": "open"}], permissions={"alice": "write", "bob": "read"})
        code, out, err = self.propose()
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("\x1b", out)
        self.assertIn("#1  alice (has write access)", out)
        self.assertIn("#2  bob (no write access)", out)
        self.assertIn("Bad [31m title", out)
        self.assertNotIn("#3", out)

    def test_a_retitled_issue_is_still_found_by_its_body(self):
        path = self.input(NEW)
        self.assertEqual(self.propose(path)[0], 0)
        [issue] = self.issues()
        self.save(issues=[{**issue, "title": "renamed by hand"}])
        code, out, err = self.propose(path)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("already open", out)
        self.assertEqual(len(self.issues()), 1)

    def test_show_prints_edited_issue_text_safely_and_never_publishes(self):
        path = self.input(NEW)
        self.assertEqual(self.propose(path)[0], 0)
        edited = "## Work\n\n- [ ] Edited.\x1b[2J\n"
        self.save(issues=[{**self.issues()[0], "body": edited}],
                  permissions={"alice": "write"})
        before = (git(self.remote, "for-each-ref"), git(self.remote, "show", "trunk:TASKS.md"))
        code, out, err = self.propose("--show", "1")
        self.assertEqual(code, 0)
        self.assertIn("- [ ] Edited.", out)
        self.assertNotIn("\x1b", out)
        self.assertIn("alice", err)
        self.assertIn("has write access", err)
        self.assertEqual((git(self.remote, "for-each-ref"), git(self.remote, "show", "trunk:TASKS.md")),
                         before)
        code, out, err = self.propose(path)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("edited", out)
        self.assertEqual(len(self.issues()), 1)
        self.assertEqual(self.issues()[0]["body"], edited)

    def test_show_refuses_an_issue_that_is_not_a_proposal(self):
        self.save(issues=[{"number": 5, "title": "Ordinary issue", "body": "## Work\n\n- [ ] X.\n",
                           "author": "stranger", "state": "open"}],
                  permissions={"stranger": "read"})
        before = (git(self.remote, "for-each-ref"), git(self.remote, "show", "trunk:TASKS.md"))
        code, out, err = self.propose("--show", "5")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("not a workq proposal", err)
        self.assertEqual((git(self.remote, "for-each-ref"), git(self.remote, "show", "trunk:TASKS.md")),
                         before)

    def test_show_reports_author_and_unknown_write_access_on_stderr(self):
        path = self.input(NEW)
        self.assertEqual(self.propose(path)[0], 0)
        self.save(permissions={})
        code, out, err = self.propose("--show", "1")
        self.assertEqual(code, 0)
        self.assertIn("- [ ] New task.", out)
        self.assertIn("alice", err)
        self.assertIn("write access unknown", err)

    def test_a_closed_proposal_is_not_opened_again(self):
        path = self.input(NEW)
        self.assertEqual(self.propose(path)[0], 0)
        self.save(issues=[{**self.issues()[0], "state": "closed"}])
        code, out, err = self.propose(path)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("closed", out)
        self.assertIn("#1", out)
        self.assertEqual(len(self.issues()), 1)
        self.assertEqual(self.issues()[0]["state"], "closed")

    def test_line_ending_and_trailing_newline_changes_are_not_edits(self):
        path = self.input(NEW)
        self.assertEqual(self.propose(path)[0], 0)
        edited = NEW.replace("\n", "\r\n").rstrip("\n")
        self.save(issues=[{**self.issues()[0], "body": edited}])
        code, out, err = self.propose(path)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("already open", out)
        self.assertNotIn("edited", out)
        self.assertEqual(len(self.issues()), 1)
        self.assertEqual(self.issues()[0]["body"], edited)

    def test_issues_turned_off_says_so_without_creating_anything(self):
        self.save(has_issues=False, issues_disabled=True)
        code, out, err = self.propose(self.input(NEW))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("issues are turned off", err)
        self.assertEqual(self.issues(), [])

    def test_show_reports_a_missing_issue(self):
        code, out, err = self.propose("--show", "99")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("issue not found", err)


if __name__ == "__main__":
    unittest.main()
