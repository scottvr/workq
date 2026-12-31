"""`workq init`, against a local bare repo and a stand-in for `gh`."""
import contextlib
import json
import sys
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from tests import test_sprints
from tests.repos import git, link_script
from tests.test_sprints import PROTECTION, Crash
from workq.claims import Queue
from workq.github import PullRequests, Repo, standard_protection
from workq.setting_up import STARTERS, starter_files
from workq.tasks import parse_tasks

# Like GitHub: a branch that requires pull requests takes no push once it exists.
UPDATE_HOOK = f"""#!{sys.executable} -IS
import json, pathlib, sys
state = json.loads(pathlib.Path("../bin/github.json").read_text())
branch = sys.argv[1].removeprefix("refs/heads/")
settings = state["protection"].get(branch) or {{}}
rules = state.get("rules", {{}}).get(branch, [])
if sys.argv[2].strip("0") and ("pull_request" in rules
                               or settings.get("required_pull_request_reviews") is not None):
    sys.exit("changes must be made through a pull request")
"""
CLAIMS = "docs/CLAIMS.md"


@contextlib.contextmanager
def crash(owner, name, number, after):
    """Raise Crash in call `number` of a method, counted from 0, before or after its work."""
    real, calls = getattr(owner, name), []

    def run(*args, **kwargs):
        calls.append(args)
        stop = len(calls) == number + 1
        if stop and not after:
            raise Crash
        result = real(*args, **kwargs)
        if stop:
            raise Crash
        return result
    with mock.patch.object(owner, name, run):
        yield


class InitTest(test_sprints.SprintTest):
    def prepare(self):
        """Make a repo on GitHub that has code and nothing of workq's."""
        super().prepare()
        link_script(self.remote / "hooks" / "update", UPDATE_HOOK)
        self.github(protection={})
        for branch in ("trunk", "work-queue"):
            git(self.remote, "update-ref", "-d", f"refs/heads/{branch}")
        self.push("trunk", "code", "x\n")

    def init(self, *options):
        return self.workq("init", *(options or ("--yes",)))

    def succeed(self):
        code, out, err = self.init()
        self.assertEqual((code, err), (0, ""), out)
        return out

    def everything(self):
        """All that a run can change."""
        return (git(self.remote, "for-each-ref"), self.github(),
                git(self.repo, "status", "--porcelain=v2", "--branch"))

    def assert_files(self, branch="trunk"):
        for path, content in starter_files().items():
            self.assertEqual(self.file(branch, path), content.strip(), path)
        self.assertEqual(self.file(branch, ".gitignore"), "/.workers/")

    def assert_set_up(self):
        self.assert_files()
        self.assertEqual(git(self.remote, "ls-tree", "work-queue"), "")
        self.assertEqual(git(self.remote, "rev-list", "--count", "work-queue"), "1")
        self.assertEqual(self.github()["protection"], {
            branch: {name: value for name, value in standard_protection(reviews).items()
                     if name != "required_signatures"}
            for branch, reviews in (("trunk", True), ("work-queue", False))})
        self.assertEqual(self.github()["pulls"], [])

    def test_a_repo_with_code_is_set_up_in_one_run(self):
        out = self.succeed()
        self.assert_set_up()
        self.assertEqual(self.file("trunk", "code"), "x")
        self.assertEqual(git(self.remote, "rev-parse", "trunk^"), self.start)
        self.assertIn("git pull", out)
        self.assertIn('logins = ["YOUR-LOGIN"]', out)  # suggested, and not written
        # Nobody can claim the example.
        self.assertEqual(self.workq("claim", "--worker", "eve")[0], 3)
        self.tasks("- [ ] One.")
        self.assertEqual(self.workq("claim", "--worker", "eve")[0], 0)

    def test_an_empty_repo_is_set_up_in_one_run(self):
        self.empty()
        self.succeed()
        self.assert_set_up()
        self.assertEqual(git(self.remote, "rev-list", "--count", "trunk"), "1")
        git(self.repo, "pull", "--quiet", "--ff-only", "origin", "trunk")
        self.assertTrue((self.repo / "TASKS.md").exists())

    def empty(self):
        """Take away every commit, on GitHub and in the clone."""
        git(self.remote, "update-ref", "-d", "refs/heads/trunk")
        git(self.repo, "symbolic-ref", "HEAD", "refs/heads/trunk")
        git(self.repo, "update-ref", "-d", "refs/heads/trunk")
        (self.repo / ".git" / "index").unlink()  # a clone of an empty repo has none

    def test_commits_that_were_never_pushed_to_an_empty_repo_are_not_passed_over(self):
        git(self.remote, "update-ref", "-d", "refs/heads/trunk")
        before = self.everything()
        self.assert_refused(self.init(), "push them to trunk first")
        self.assertEqual(self.everything(), before)

    def test_staged_files_in_an_empty_repo_are_not_passed_over(self):
        self.empty()
        (self.repo / "code").write_text("x")
        git(self.repo, "add", "code")
        before = self.everything()
        self.assert_refused(self.init(), "push them to trunk first")
        self.assertEqual(self.everything(), before)

    def test_files_that_are_there_are_kept(self):
        self.push("trunk", CLAIMS, "Our own rules.\n")
        self.push("trunk", "TASKS.md", "- [ ] Ours.\n")
        self.push("trunk", ".gitignore", "*.pyc\r\nbuild/")
        out = self.succeed()
        self.assertEqual(self.file("trunk", CLAIMS), "Our own rules.")
        self.assertEqual(self.file("trunk", "TASKS.md"), "- [ ] Ours.")
        self.assertEqual(git(self.remote, "cat-file", "blob", "trunk:docs/BOOTSTRAP.md"),
                         starter_files()["docs/BOOTSTRAP.md"].strip())
        ignored = Queue(self.repo).read_branch("trunk", ".gitignore")[1]
        self.assertEqual(ignored, "*.pyc\r\nbuild/\r\n/.workers/\r\n")
        self.assertIn(f"{CLAIMS} is not the same", out)
        self.assertNotIn("TASKS.md is not the same", out)

    def test_a_repo_that_is_set_up_is_left_alone(self):
        self.succeed()
        before = self.everything()
        for options in (("--yes",), ()):  # there is nothing to ask about
            code, out, err = self.workq("init", *options)
            self.assertEqual((code, err), (0, ""))
            self.assertNotIn("to do", out)
            self.assertIn("is set up", out)
            self.assertEqual(self.everything(), before)

    def test_files_reach_a_protected_branch_through_one_pull_request(self):
        for name, state in (("protection", {"protection": {"trunk": PROTECTION}}),
                            ("ruleset", {"rules": {"trunk": ["pull_request"]}})):
            with self.subTest(name):
                self.github(protection={}, rules={}, pulls=[])
                self.github(**state)
                out = self.succeed()
                [pull] = self.github()["pulls"]
                self.assertIn(f"Merge PR {pull['number']}", out)
                self.assertEqual(pull["baseRefName"], "trunk")
                self.assertEqual(self.branch("trunk"), self.start)
                self.assert_files(pull["headRefName"])
                self.assertEqual(self.github()["protection"].get("trunk"),
                                 state.get("protection", {}).get("trunk"))
                self.assertIn("work-queue", self.github()["protection"])
                before = self.everything()
                self.assertIn(f"Merge PR {pull['number']}", self.succeed())
                self.assertEqual(self.everything(), before)
                git(self.remote, "update-ref", "-d", f"refs/heads/{pull['headRefName']}")
                git(self.remote, "update-ref", "-d", "refs/heads/work-queue")

    def test_protection_that_is_there_is_never_changed(self):
        ours = {**PROTECTION, "required_pull_request_reviews": None, "lock_branch": False,
                "required_linear_history": True}
        self.github(protection={"trunk": ours})
        self.assertIn("does not require pull requests", self.succeed())
        self.assertEqual(self.github()["protection"]["trunk"], ours)

    def test_a_plan_without_protection_is_explained_and_the_rest_is_done(self):
        self.github(plan_protects=False)
        out = self.succeed()
        self.assertIn("no branch protection for this repo on its current plan", out)
        self.assertIn("nothing stops a mistaken push to trunk", out)
        self.assert_files()
        self.assertTrue(self.branch("work-queue"))
        self.assertNotIn("to do", self.succeed())
        # It is finished later, once GitHub offers it.
        self.github(plan_protects=True)
        self.succeed()
        self.assert_set_up()

    def test_a_plan_that_only_refuses_when_protecting_does_not_stop_it(self):
        real = Repo._api

        def api(repo, path, method="GET", *args, **kwargs):
            self.github(plan_protects=method != "PUT")
            return real(repo, path, method, *args, **kwargs)
        with mock.patch.object(Repo, "_api", api):
            out = self.succeed()
        self.assertEqual(out.count("was not protected: GitHub has no branch protection"), 2)
        self.assert_files()

    def test_everything_is_checked_before_anything_changes(self):
        blocked = {**PROTECTION, "required_pull_request_reviews": {}}
        cases = [("Only the project's lead needs that. A worker does not", {"admin": False}, {}),
                 ("ruleset stops pushes", {"rules": {"work-queue": ["pull_request"]}}, {}),
                 ("this checkout has TASKS.md", {}, {"TASKS.md": "- [ ] Mine.\n"})]
        for part, state, files in cases:
            with self.subTest(part):
                before = self.github()
                self.github(**state)
                for path, content in files.items():
                    (self.repo / path).write_text(content, newline="\n")
                seen = self.everything()
                self.assert_refused(self.init(), part)
                self.assertEqual(self.everything(), seen)
                self.save(before)
                for path in files:
                    (self.repo / path).unlink()
        with self.subTest("a file in place of a directory"):
            self.push("trunk", "docs", "not a directory")
            seen = self.everything()
            self.assert_refused(self.init(), "docs")
            self.assertEqual(self.everything(), seen)
            self.push("trunk", "docs", None)
        with self.subTest("a queue that takes no pushes"):
            self.push("work-queue", "README", "claims")
            self.github(protection={"work-queue": blocked})
            seen = self.everything()
            self.assert_refused(self.init(), "stops pushes")
            self.assertEqual(self.everything(), seen)

    def test_it_asks_first(self):
        before = self.everything()
        code, out, err = self.workq("init")
        self.assertEqual(code, 1)
        self.assertIn("--yes", err)
        for part in ("push to trunk: TASKS.md", "create work-queue", "protect trunk",
                     "protect work-queue"):
            self.assertIn(part, out)
        with mock.patch("sys.stdin") as stdin, mock.patch("builtins.input") as answer:
            stdin.isatty.return_value = True
            answer.side_effect = EOFError  # as on Windows without a terminal, where NUL is one
            code, _, err = self.workq("init")
            self.assertEqual(code, 1)
            self.assertIn("--yes", err)
            answer.side_effect = None
            answer.return_value = ""
            self.assertEqual(self.workq("init")[0], 1)
            self.assertEqual(self.everything(), before)
            answer.return_value = "y"
            self.assertEqual(self.workq("init")[0], 0)
        self.assert_set_up()

    def reset(self):
        for ref in git(self.remote, "for-each-ref", "--format=%(refname)").splitlines():
            if ref != "refs/heads/trunk":
                git(self.remote, "update-ref", "-d", ref)
        git(self.remote, "update-ref", "refs/heads/trunk", self.start)
        self.github(protection={}, pulls=[])

    def test_a_failure_at_any_step_is_finished_by_running_it_again(self):
        # Failing after a step is failing before the next one.
        steps = [(Queue, "push_branch", 0, False), (Queue, "push_branch", 0, True),
                 (Queue, "push_branch", 1, True), (Repo, "protect", 0, True),
                 (Repo, "protect", 1, True)]
        for owner, name, number, after in steps:
            with self.subTest(name, number=number, after=after):
                self.reset()
                with crash(owner, name, number, after), self.assertRaises(Crash):
                    self.init()
                self.succeed()
                self.assert_set_up()
                self.assertEqual(git(self.remote, "rev-list", "--count", "trunk"), "2")

    def test_a_failure_around_the_pull_request_is_finished_without_a_second_one(self):
        # The steps after it are the same as without one.
        steps = [(Queue, "push_branch", 0, True), (PullRequests, "create", 0, True)]
        for owner, name, number, after in steps:
            with self.subTest(name, number=number, after=after):
                self.reset()
                self.github(protection={"trunk": PROTECTION})
                with crash(owner, name, number, after), self.assertRaises(Crash):
                    self.init()
                self.succeed()
                [pull] = self.github()["pulls"]
                self.assert_files(pull["headRefName"])
                self.assertEqual(self.branch("trunk"), self.start)
                self.assertIn("work-queue", self.github()["protection"])


class StarterTest(unittest.TestCase):
    def test_the_starter_offers_no_task(self):
        self.assertEqual(parse_tasks(starter_files()["TASKS.md"]), [])

    def test_every_starter_file_is_installed_with_workq(self):
        root = Path(__file__).parent.parent
        settings = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["setuptools"]
        self.assertIn("workq.starter", settings["packages"])
        self.assertEqual(settings["package-dir"]["workq.starter"], "docs")
        self.assertEqual(sorted(settings["package-data"]["workq.starter"]),
                         sorted(STARTERS.values()))


if __name__ == "__main__":
    unittest.main()
