"""`workq submit`, against a local bare repo and a stand-in for `gh`."""
import contextlib
import io
import json
import subprocess
import sys
import unittest
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from workq import cli, submitting
from workq.claims import LostRace, Queue
from workq.github import GitHubError, PullRequests

# Keeps pull requests in gh.json beside it, and logs its arguments. Like the real one, it refuses a
# second open pull request from a branch, and one from a branch that was not pushed.
FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, subprocess, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
pulls = json.loads((here / "gh.json").read_text())
options = dict(zip(args[2::2], args[3::2]))
if args[:2] == ["pr", "list"]:
    assert options["--json"] == "number,state,baseRefName,isCrossRepository", args
    assert options["--state"] == "all", args
    print(json.dumps([{{"isCrossRepository": pull.get("fork", False), "number": pull["number"],
                       "state": pull["state"], "baseRefName": pull["baseRefName"]}}
                      for pull in pulls if pull["headRefName"] == options["--head"]]))
elif args[:2] == ["pr", "create"]:
    assert options["--body-file"] == "-", args
    head = options["--head"]
    if any((pull["headRefName"], pull["state"], pull.get("fork")) == (head, "OPEN", None)
           for pull in pulls):
        sys.exit("a pull request for this branch already exists")
    subprocess.run(["git", "-C", options["--repo"], "rev-parse", "--quiet", "--verify",
                    "refs/heads/" + head], check=True, stdout=subprocess.DEVNULL)
    number = len(pulls) + 1
    pulls.append({{"number": number, "state": "OPEN", "headRefName": head,
                  "baseRefName": options["--base"], "title": options["--title"],
                  "body": sys.stdin.read()}})
    (here / "gh.json").write_text(json.dumps(pulls))
    print(f"https://example.invalid/o/r/pull/{{number}}")
else:
    sys.exit(f"unexpected: {{args}}")
"""

TEXT = "Parse `v1.2` files. Tests cover both line endings."


class SubmittingTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)

    def start(self, *, target="trunk", expired=False, text=TEXT, box=None):
        """Claim a task as bob and commit some work for it in the clone."""
        base = self.tasks(box or f"- [ ] {text}", "- [ ] Another task.", branch=target)
        self.claim = self.hold(text, task=box and box.split("workq:")[1][:11], expired=expired,
                               target=target, base=base)
        git(self.repo, "fetch", "--quiet", "origin", target)
        git(self.repo, "checkout", "--quiet", "-b", self.claim.branch, base)
        self.work("parser.py")
        return self.claim

    def work(self, name):
        (self.repo / name).write_text("work\n", newline="\n")
        git(self.repo, "add", name)
        git(self.repo, "commit", "--quiet", "-m", f"Write {name}")

    def back(self):
        git(self.repo, "checkout", "--quiet", self.claim.branch)

    def submit(self, description="It parses.\n", *options):
        with mock.patch("sys.stdin", io.StringIO(description)):
            return self.workq("submit", self.claim.task, "--attempt", self.claim.attempt, *options)

    def record(self):
        return self.queue.load().claims[self.claim.task]

    def on_github(self):
        return json.loads((self.bin / "gh.json").read_text())

    def set_state(self, state):
        [pull] = self.on_github()
        self.pulls({**pull, "state": state})

    def created(self):
        return sum(call[:2] == ["pr", "create"] for call in self.gh_calls())

    def everything(self):
        return (git(self.remote, "for-each-ref"), git(self.repo, "rev-parse", "HEAD"),
                git(self.repo, "status", "--porcelain"), self.on_github())

    def assert_refused(self, reason, *options):
        """Submitting says why not, and changes nothing here, on the remote or on GitHub."""
        before = self.everything()
        code, out, err = self.submit("It parses.\n", *options)
        self.assertEqual((code, out), (1, ""))
        self.assertIn(reason, err)
        self.assertEqual(self.everything(), before)
        return err

    def assert_delivered(self):
        """There is one pull request, it holds the checked box, and the record names it."""
        [pull] = self.on_github()
        self.assertEqual(self.created(), 1)
        self.assertEqual((self.record().state, self.record().pr), ("submitted", pull["number"]))
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(git(self.remote, "rev-parse", self.claim.branch),
                         git(self.repo, "rev-parse", "HEAD"))
        self.assertIn(f"- [x] {self.claim.text} <!-- workq:{self.claim.task} -->\n",
                      git(self.remote, "show", f"{self.claim.branch}:TASKS.md"))
        self.assertEqual(self.commits(), [f"Check off {self.claim.task}", "Write parser.py"])

    def refuse_commits(self):
        """Install a hook that makes `git commit` fail, and return its path."""
        hook = self.root / "hooks" / "pre-commit"
        hook.parent.mkdir()
        hook.write_text("#!/bin/sh\necho no commits today >&2\nexit 1\n", newline="\n")
        hook.chmod(0o755)
        git(self.repo, "config", "core.hooksPath", str(hook.parent))
        return hook

    def commits(self):
        return git(self.repo, "log", "--format=%s", f"{self.claim.base}..").splitlines()


class SubmitTest(SubmittingTest):
    def test_one_command_delivers_the_result(self):
        claim = self.start(target="sprint/first")
        self.tasks("- [ ] On trunk.")
        code, out, err = self.submit("It parses.\n\nAll tests pass.\n")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), json.loads(self.record().to_json()))
        self.assert_delivered()
        [pull] = self.on_github()
        self.assertEqual((pull["baseRefName"], pull["headRefName"], pull["title"]),
                         ("sprint/first", claim.branch, "Parse `v1.2` files"))
        self.assertEqual(pull["body"], f"Task: {claim.task}\nAttempt: {claim.attempt}\n\n"
                                       "It parses.\n\nAll tests pass.\n")
        self.assertEqual(git(self.repo, "diff", "--name-only", "HEAD~"), "TASKS.md")

    def test_every_step_must_be_checked_first(self):
        steps = "  - [{}] Read it.\n  - [{}] Write it."
        self.start(text="Parse files. - [ ] Read it. - [ ] Write it.",
                   box="- [ ] Parse files. <!-- workq:wq-0000000a -->\n" + steps.format(" ", " "))
        path = self.repo / "TASKS.md"
        start = path.read_text()
        self.assert_refused("line 4, 'Read it.'; line 5, 'Write it.'")
        path.write_text(start.replace(steps.format(" ", " "), steps.format("x", " ")), newline="\n")
        git(self.repo, "commit", "--quiet", "-a", "-m", "Read it")
        self.assert_refused("unchecked steps: line 5, 'Write it.'")
        path.write_text(start.replace(steps.format(" ", " "), steps.format("x", "x")), newline="\n")
        self.assert_refused("unchecked steps: line 5, 'Write it.'")  # it is not committed
        git(self.repo, "commit", "--quiet", "-a", "-m", "Write it")

        self.assertEqual(self.submit()[0], 0)
        self.assertEqual(git(self.remote, "show", f"{self.claim.branch}:TASKS.md") + "\n",
                         start.replace("[ ] Parse", "[x] Parse").replace(
                             steps.format(" ", " "), steps.format("x", "x")))
        self.assertEqual(self.commits()[0], "Check off wq-0000000a")
        self.assertEqual(self.on_github()[0]["title"], "Parse files")

    def test_a_step_that_changed_on_the_target(self):
        box = "- [{}] Parse files. <!-- workq:wq-0000000a -->\n  - [x] {}"
        self.start(text="Parse files. - [ ] Read it.", box=box.format(" ", "Read it."))
        self.tasks(box.format(" ", "Read them."))
        self.assert_refused("has changed in TASKS.md on trunk")

    def test_the_description_can_come_from_a_file_and_already_have_the_ids(self):
        claim = self.start()
        text = f"Done.\n\nTask: {claim.task}\nAttempt: {claim.attempt}\n"
        (self.root / "body.md").write_text(text)
        (self.repo / "src").mkdir()
        with contextlib.chdir(self.repo / "src"), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["submit", claim.task, "--attempt", claim.attempt,
                             "--description", str(self.root / "body.md")])
        self.assertEqual(code, 0)
        self.assert_delivered()
        self.assertEqual(self.on_github()[0]["body"], text)

    def test_a_box_that_is_already_finished_is_not_committed_again(self):
        self.start()
        path = self.repo / "TASKS.md"
        path.write_text(path.read_text().replace(
            f"[ ] {TEXT}", f"[x] {TEXT} <!-- workq:{self.claim.task} -->"), newline="\n")
        git(self.repo, "commit", "--quiet", "-a", "-m", f"Check off {self.claim.task}")
        self.assertEqual(self.submit()[0], 0)
        self.assert_delivered()

    def test_a_tagged_task_past_its_deadline_and_without_a_target_is_submitted(self):
        self.start(expired=True, box=f"- [ ] {TEXT} <!-- workq:wq-0000000a -->")
        path = ".workq/claims/wq-0000000a.json"
        record = json.loads(git(self.remote, "show", f"work-queue:{path}"))
        del record["target"]
        self.push("work-queue", path, json.dumps(record))
        self.assertEqual(self.submit()[0], 0)
        self.assert_delivered()
        self.assertEqual(self.on_github()[0]["baseRefName"], "trunk")

    def test_line_endings_are_kept(self):
        self.start()
        path = self.repo / "TASKS.md"
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        git(self.repo, "commit", "--quiet", "-a", "-m", "Use CRLF")
        self.assertEqual(self.submit()[0], 0)
        content = path.read_bytes()
        self.assertEqual(content.count(b"\n"), content.count(b"\r\n"))
        self.assertEqual(git(self.repo, "diff", "--shortstat", "HEAD~"),
                         "1 file changed, 1 insertion(+), 1 deletion(-)")

    def test_a_pull_request_from_a_fork_is_not_taken_for_the_result(self):
        self.start()
        self.pulls({"number": 1, "state": "OPEN", "headRefName": self.claim.branch,
                    "baseRefName": "trunk", "fork": True})
        self.assertEqual(self.submit()[0], 0)
        self.assertEqual((self.created(), self.record().pr), (1, 2))


class WindowsLineEndingsTest(SubmittingTest):
    """With `core.autocrlf=true`, TASKS.md has CRLF line endings in the checkout and LF in Git."""

    def start(self, **options):
        super().start(**options)
        self.path = self.repo / "TASKS.md"
        git(self.repo, "config", "core.autocrlf", "true")
        self.path.unlink()  # Git converts a file only when it writes it
        git(self.repo, "checkout", "--quiet", "--", "TASKS.md")
        self.assert_endings("lf", "crlf")

    def assert_endings(self, stored, checked_out):
        # The other helpers read text, in which both kinds of line ending look the same.
        self.assertEqual(git(self.repo, "ls-files", "--eol", "TASKS.md").split()[:2],
                         [f"i/{stored}", f"w/{checked_out}"])

    def edit(self, old, new):
        content = self.path.read_bytes()
        self.assertEqual(content.count(old.encode()), 1)
        self.path.write_bytes(content.replace(old.encode(), new.encode()))

    def assert_submitted(self):
        code, _, err = self.submit()
        self.assertEqual(code, 0, err)
        self.assert_delivered()
        self.assert_endings("lf", "crlf")
        self.assertEqual(git(self.repo, "diff", "--shortstat", "HEAD~"),
                         "1 file changed, 1 insertion(+), 1 deletion(-)")

    def test_a_plain_submit(self):
        self.start()
        self.assert_submitted()

    def test_a_box_checked_by_hand(self):
        self.start()
        self.edit(f"[ ] {TEXT}", f"[x] {TEXT}")
        self.assert_submitted()

    def test_a_box_checked_by_hand_with_its_id(self):
        self.start()
        self.edit(f"[ ] {TEXT}", f"[x] {TEXT} <!-- workq:{self.claim.task} -->")
        self.assert_submitted()

    def test_a_commit_that_failed(self):
        self.start()
        hook = self.refuse_commits()
        code, _, err = self.submit()
        self.assertEqual(code, 1)
        self.assertIn("no commits today", err)
        self.assert_endings("lf", "crlf")
        self.assertIn("TASKS.md", git(self.repo, "status", "--porcelain"))
        hook.unlink()
        self.assert_submitted()

    def test_another_uncommitted_edit(self):
        self.start()
        self.edit(f"[ ] {TEXT}", f"[x] {TEXT}")
        self.edit("Another task.", "Another task, reworded.")
        content = self.path.read_bytes()
        self.assert_refused("commit or remove these changes first:\n   M TASKS.md")
        self.assertEqual(self.path.read_bytes(), content)

    def test_a_file_that_was_committed_with_them(self):
        """Git leaves such a file alone, although it would convert a new one."""
        super().start()
        self.path = self.repo / "TASKS.md"
        self.path.write_bytes(self.path.read_bytes().replace(b"\n", b"\r\n"))
        git(self.repo, "commit", "--quiet", "-a", "-m", "Use CRLF")
        git(self.repo, "config", "core.autocrlf", "true")
        self.edit(f"[ ] {TEXT}", f"[x] {TEXT}")
        code, _, err = self.submit()
        self.assertEqual(code, 0, err)
        self.assert_endings("crlf", "crlf")
        self.assertEqual(git(self.repo, "diff", "--shortstat", "HEAD~"),
                         "1 file changed, 1 insertion(+), 1 deletion(-)")

    def test_line_endings_changed_by_hand_without_the_setting(self):
        self.start()
        git(self.repo, "config", "core.autocrlf", "false")
        self.edit(f"[ ] {TEXT}", f"[x] {TEXT}")
        self.assert_refused("commit or remove these changes first")


class RefusalTest(SubmittingTest):
    def test_uncommitted_work(self):
        self.start()
        tasks = self.repo / "TASKS.md"
        for path, content in ((self.repo / "new.py", "new\n"),
                              (self.repo / "parser.py", "changed\n"),
                              (tasks, tasks.read_text() + "\n- [ ] Follow up.\n")):
            for staged in (False, True):
                with self.subTest(path.name, staged=staged):
                    path.write_text(content, newline="\n")
                    if staged:
                        git(self.repo, "add", path.name)
                    self.assert_refused(path.name)
                    git(self.repo, "reset", "--quiet", "--hard")
                    if path.name == "new.py":
                        path.unlink(missing_ok=True)

    def test_a_checkout_that_does_not_hold_the_result(self):
        self.start()
        git(self.repo, "checkout", "--quiet", "--detach")
        self.assert_refused("no branch")
        git(self.repo, "checkout", "--quiet", "-b", "other")
        self.assert_refused(f"on other, not {self.claim.branch}")
        self.back()
        git(self.repo, "reset", "--quiet", "--hard", self.claim.base)
        self.assert_refused("nothing to submit")
        git(self.repo, "checkout", "--quiet", "--orphan", "unrelated")
        git(self.repo, "commit", "--quiet", "-m", "Unrelated")
        git(self.repo, "branch", "--quiet", "-M", self.claim.branch)
        self.assert_refused("does not contain")

    def test_a_task_that_changed_on_its_target(self):
        tag = " <!-- workq:wq-0000000a -->"
        self.start(box=f"- [ ] {TEXT}{tag}")
        for box, reason in ((f"- [ ] Something else.{tag}", "has changed"),
                            ("- [ ] Another task.", "0 boxes"),
                            (f"- [ ] {TEXT}{tag}\n\n- [ ] Copy.{tag}", "2 boxes"),
                            (f"- [x] {TEXT}{tag}", "already checked")):
            with self.subTest(reason):
                self.tasks(box)
                self.assert_refused(reason)
        # The same words, wrapped differently, are the same task, though the checkoff now
        # conflicts with the target's new wrapping until that is settled.
        self.tasks(f"- [ ] {TEXT.replace('. ', '.' + chr(10) + '  ')}{tag}")
        before = self.everything()
        code, out, err = self.submit()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("conflicts with trunk in:\n  TASKS.md", err)
        self.assertNotIn("has changed", err)
        self.assertEqual(self.everything(), before)
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        subprocess.run(["git", "-C", str(self.repo), "merge", "--no-edit", "--no-ff",
                        "origin/trunk"], check=True, capture_output=True)
        self.assertEqual(self.submit()[0], 0)

    def test_a_task_moved_to_another_heading(self):
        self.start()
        self.push("trunk", "TASKS.md", f"## Later\n\n- [ ] {TEXT}\n")
        self.assert_refused("0 boxes")

    def test_a_stale_worker_whose_task_was_reassigned(self):
        stale = self.start(expired=True)
        self.queue.claim(self.queue.load(), ["Work"], TEXT, stale.base, "carol",
                         target="trunk", take_expired=True)
        self.assert_refused("(carol), not")
        self.assertEqual(self.gh_calls(), [])

    def test_a_task_reassigned_while_the_result_was_pushed(self):
        stale = self.start(expired=True)
        push = submitting._Checkout.push

        def slow_push(checkout, branch):
            push(checkout, branch)
            self.queue.claim(self.queue.load(), ["Work"], TEXT, stale.base, "carol",
                             target="trunk", take_expired=True)
        with mock.patch.object(submitting._Checkout, "push", slow_push):
            code, _, err = self.submit()
        self.assertEqual(code, 1)
        self.assertIn("(carol), not", err)
        self.assertEqual(self.created(), 0)

    def test_a_paused_task(self):
        self.start()
        self.queue.pause(self.claim.task, self.claim.attempt, "Stuck.")
        self.assert_refused("is paused")

    def test_an_empty_or_missing_description(self):
        self.start()
        self.assertIn("needs a description", self.submit(" \n")[2])
        code, _, err = self.workq("submit", self.claim.task, "--attempt", self.claim.attempt,
                                  "--description", str(self.root / "missing.md"))
        self.assertEqual(code, 1)
        self.assertIn("missing.md", err)
        self.assertEqual(self.record().state, "claimed")

    def test_a_pull_request_into_another_branch(self):
        self.start()
        self.pulls({"number": 1, "state": "OPEN", "headRefName": self.claim.branch,
                    "baseRefName": "elsewhere"})
        self.assert_refused("goes to elsewhere")

    def test_a_result_branch_with_other_commits_is_not_overwritten(self):
        self.start()
        self.work("more.py")
        git(self.repo, "push", "--quiet", "origin", self.claim.branch)
        pushed = git(self.remote, "rev-parse", self.claim.branch)
        git(self.repo, "reset", "--quiet", "--hard", "HEAD~")
        code, _, err = self.submit()
        self.assertEqual(code, 1)
        self.assertIn("git push failed", err)
        self.assertEqual(git(self.remote, "rev-parse", self.claim.branch), pushed)
        self.assertEqual((self.created(), self.record().state), (0, "claimed"))


class ConflictTest(SubmittingTest):
    def start_touching(self, *, blank=False):
        """Start with two adjacent boxes, with the target checking the first one."""
        gap = "\n\n" if blank else "\n"
        box = f"- [ ] First.{gap}- [ ] Second. <!-- workq:wq-0000000a -->"
        target = (f"- [x] First. <!-- workq:wq-0000000b -->{gap}"
                  "- [ ] Second. <!-- workq:wq-0000000a -->")
        self.start(text="Second.", box=box)
        self.tasks(target, "- [ ] Another task.")

    def test_a_touching_box_checked_on_the_target_conflicts_with_the_checkoff(self):
        self.start_touching()
        before = self.everything()
        code, out, err = self.submit()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("conflicts with trunk in:\n  TASKS.md", err)
        self.assertIn("merge trunk into the attempt's branch", err)
        self.assertEqual(self.everything(), before)

    def test_a_touching_box_with_a_blank_line_does_not_conflict(self):
        self.start_touching(blank=True)
        code, _, err = self.submit()
        self.assertEqual(code, 0, err)
        self.assert_delivered()

    def test_submitting_again_after_merging_around_the_touching_conflict(self):
        self.start_touching()
        self.assertEqual(self.submit()[0], 1)
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        subprocess.run(["git", "-C", str(self.repo), "merge", "--no-edit", "--no-ff",
                        "origin/trunk"], check=True, capture_output=True)
        code, _, err = self.submit()
        self.assertEqual(code, 0, err)
        [pull] = self.on_github()
        self.assertEqual((self.record().state, self.record().pr), ("submitted", pull["number"]))
        text = git(self.remote, "show", f"{self.claim.branch}:TASKS.md")
        self.assertIn("- [x] First.", text)
        self.assertIn(f"- [x] Second. <!-- workq:{self.claim.task} -->", text)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_submitting_again_after_checking_the_box_by_hand(self):
        self.start_touching()
        self.assertEqual(self.submit()[0], 1)
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        subprocess.run(["git", "-C", str(self.repo), "merge", "--no-edit", "--no-ff",
                        "origin/trunk"], check=True, capture_output=True)
        path = self.repo / "TASKS.md"
        path.write_text(path.read_text().replace("- [ ] Second.", "- [x] Second."), newline="\n")
        code, _, err = self.submit()
        self.assertEqual(code, 0, err)
        [pull] = self.on_github()
        self.assertEqual((self.record().state, self.record().pr), ("submitted", pull["number"]))
        text = git(self.remote, "show", f"{self.claim.branch}:TASKS.md")
        self.assertIn("- [x] First.", text)
        self.assertIn(f"- [x] Second. <!-- workq:{self.claim.task} -->", text)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_checking_an_untagged_box_by_hand_then_submitting(self):
        base = self.tasks("- [ ] First.\n- [ ] Second.", "- [ ] Another task.")
        self.claim = self.hold("Second.", base=base)
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        git(self.repo, "checkout", "--quiet", "-b", self.claim.branch, base)
        self.work("parser.py")
        self.tasks("- [x] First. <!-- workq:wq-0000000b -->\n- [ ] Second.", "- [ ] Another task.")
        self.assertEqual(self.submit()[0], 1)
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        subprocess.run(["git", "-C", str(self.repo), "merge", "--no-edit", "--no-ff",
                        "origin/trunk"], check=True, capture_output=True)
        path = self.repo / "TASKS.md"
        path.write_text(path.read_text().replace("- [ ] Second.", "- [x] Second."), newline="\n")
        code, _, err = self.submit()
        self.assertEqual(code, 0, err)
        self.assertIn(f"- [x] Second. <!-- workq:{self.claim.task} -->\n",
                      git(self.remote, "show", f"{self.claim.branch}:TASKS.md"))

    def test_a_clean_merge_with_a_moved_target_proceeds(self):
        self.start()
        self.push("trunk", "other.py", "other\n")
        self.assertEqual(self.submit()[0], 0)
        self.assert_delivered()

    def test_a_conflict_names_the_files_and_changes_nothing(self):
        self.start()
        self.push("trunk", "parser.py", "other\n")
        before = self.everything()
        code, out, err = self.submit()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("parser.py", err)
        self.assertIn("merge trunk into the attempt's branch", err)
        self.assertIn("run the tests", err)
        self.assertIn("submit again", err)
        self.assertEqual(self.everything(), before)

    def test_submitting_again_after_settling_a_conflict_works(self):
        self.start()
        self.push("trunk", "parser.py", "other\n")
        self.assertEqual(self.submit()[0], 1)
        git(self.repo, "fetch", "--quiet", "origin", "trunk")
        subprocess.run(["git", "-C", str(self.repo), "merge", "--no-edit", "--no-ff",
                        "origin/trunk"], capture_output=True)
        (self.repo / "parser.py").write_text("resolved\n", newline="\n")
        git(self.repo, "add", "parser.py")
        git(self.repo, "commit", "--quiet", "--no-edit")
        code, _, err = self.submit()
        self.assertEqual(code, 0, err)
        self.assertEqual((self.record().state, self.record().pr), ("submitted", 1))
        self.assertEqual(self.created(), 1)

    def test_an_open_pull_request_can_be_recorded_despite_a_conflict(self):
        self.start()
        create = PullRequests.create

        def crash_after_create(*args, **kwargs):
            create(*args, **kwargs)
            raise GitHubError("crash")
        with mock.patch.object(PullRequests, "create", crash_after_create):
            code, _, _ = self.submit()
        self.assertEqual(code, 1)
        self.push("trunk", "parser.py", "other\n")
        code, _, err = self.submit()
        self.assertEqual(code, 0, err)
        self.assertEqual((self.record().state, self.record().pr), ("submitted", 1))
        self.assertEqual(self.created(), 1)


class RunAgainTest(SubmittingTest):
    def crash(self, owner, name, *, after):
        """Submit, failing just before or after one step."""
        step = getattr(owner, name)

        def crashing(*args, **kwargs):
            if after:
                step(*args, **kwargs)
            raise GitHubError("crash")
        with mock.patch.object(owner, name, crashing):
            code, _, err = self.submit()
        self.assertEqual(code, 1)
        self.assertIn("crash", err)

    def test_a_crash_before_or_after_any_step(self):
        for owner, name in ((submitting._Checkout, "finish_task"), (submitting._Checkout, "push"),
                            (PullRequests, "create"), (Queue, "submit")):
            for after in (False, True):
                with self.subTest(name, after=after):
                    self.pulls()
                    (self.bin / "gh.log").unlink(missing_ok=True)
                    self.start(text=f"Task {name} {after}.")
                    self.crash(owner, name, after=after)
                    code, _, err = self.submit("Written the second time.")
                    self.assertEqual(code, 0, err)
                    self.assert_delivered()

    def test_a_commit_that_failed(self):
        self.start()
        hook = self.refuse_commits()
        code, _, err = self.submit()
        self.assertEqual(code, 1)
        self.assertIn("no commits today", err)
        self.assertIn("TASKS.md", git(self.repo, "status", "--porcelain"))
        hook.unlink()
        self.assertEqual(self.submit()[0], 0)
        self.assert_delivered()

    def test_again_after_it_succeeded(self):
        self.start()
        self.assertEqual(self.submit()[0], 0)
        before = self.everything()
        code, out, err = self.submit()
        self.assertEqual((code, json.loads(out)["pr"]), (0, 1))
        self.assertIn("already submitted as PR 1", err)
        self.assertEqual(self.everything(), before)

    def test_a_pull_request_closed_without_merging(self):
        self.start()
        self.crash(PullRequests, "create", after=True)
        self.set_state("CLOSED")
        self.assert_refused("PR 1 for")
        self.queue.submit(self.claim.task, self.claim.attempt, 1)
        self.assert_refused("closed without merging")
        self.assertEqual(self.created(), 1)

    def test_a_pull_request_merged_before_it_was_recorded(self):
        self.start()
        self.crash(PullRequests, "create", after=True)
        self.set_state("MERGED")
        self.tasks(f"- [x] {TEXT} <!-- workq:{self.claim.task} -->")
        git(self.remote, "update-ref", "-d", f"refs/heads/{self.claim.branch}")
        code, _, err = self.submit()
        self.assertEqual(code, 0)
        self.assertIn("already merged", err)
        self.assertEqual((self.record().state, self.record().pr), ("submitted", 1))
        self.assertEqual(self.created(), 1)
        self.assertEqual(git(self.remote, "for-each-ref", f"refs/heads/{self.claim.branch}"), "")

    def test_a_lost_race_while_recording_is_retried(self):
        self.start()
        publish, lost = Queue._publish, []

        def losing(queue, *args):
            if not lost:
                lost.append(True)
                raise LostRace("somebody else was first")
            return publish(queue, *args)
        with mock.patch.object(Queue, "_publish", losing):
            self.assertEqual(self.submit()[0], 0)
        self.assert_delivered()


class TitleTest(unittest.TestCase):
    def test_the_title_is_the_first_sentence(self):
        for text, title in (("Read v1.2 files. Then stop.", "Read v1.2 files"),
                            ("Why? Because.", "Why?"), ("No full stop", "No full stop"),
                            ("x" * 101, "x" * 97 + "...")):
            self.assertEqual(submitting._title(text), title)
