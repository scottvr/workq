"""Opening and closing sprints, against a local bare repo and a stand-in for `gh`."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_choosing
from tests.repos import copy_prepared, git, link_program, link_script
from workq.claims import MAINTAINER, Queue
from workq.github import CheckResult, GitHubError, PullRequestDetails, PullRequests, Repo

# Keeps its state in github.json beside it. Reports protection in GitHub's shape, which is not the
# shape it is set in.
FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
from urllib.parse import unquote
path = pathlib.Path(__file__).parent / "github.json"
state = json.loads(path.read_text())
args = sys.argv[1:]

def report(settings):
    data = {{"url": "x"}}
    for name, value in settings.items():
        if isinstance(value, bool):
            data[name] = {{"url": "x", "enabled": value}}
        elif value is not None:
            data[name] = {{"url": "x", **value}}
    return data

if args[:2] == ["pr", "list"]:
    options = dict(zip(args[2::2], args[3::2]))
    wanted = options["--state"].upper()
    print(json.dumps([{{name: pull[name] for name in options["--json"].split(",")}}
                      for pull in state["pulls"] if wanted in ("ALL", pull["state"])
                      and options.get("--head") in (None, pull["headRefName"])]))
elif args[:2] == ["pr", "create"]:
    options = dict(zip(args[2::2], args[3::2]))
    number = len(state["pulls"]) + 100
    pull = {{"number": number, "state": "OPEN", "headRefName": options["--head"],
             "url": f"https://example.invalid/pull/{{number}}", "isCrossRepository": False,
             "baseRefName": options["--base"], "mergedAt": None,
             "body": sys.stdin.read()}}
    state["pulls"].append(pull)
    print(pull["url"])
else:
    assert args[0] == "api" and args[2] == "--method", args
    where = args[1].removeprefix("repos/{{owner}}/{{repo}}")
    if not where:
        print(json.dumps({{"permissions": {{"admin": state["admin"]}}, "default_branch": "trunk"}}))
    elif not state.get("plan_protects", True):
        sys.exit("gh: Upgrade to GitHub Pro or make this repository public to enable this feature. "
                 "(HTTP 403)")
    elif where.startswith("/rules/branches/"):
        branch = unquote(where.removeprefix("/rules/branches/").split("?")[0])
        print(json.dumps([{{"type": "deletion", "ruleset_id": number}}
                          for number in state["rulesets"].get(branch, [])]
                         + [{{"type": name, "ruleset_id": 1}}
                            for name in state.get("rules", {{}}).get(branch, [])]))
    else:
        branch, _, rest = where.removeprefix("/branches/").partition("/protection")
        assert "/" not in branch, branch
        branch = unquote(branch)
        if not (path.parent.parent / "remote.git/refs/heads" / branch).exists():
            sys.exit("gh: Branch not found (HTTP 404)")
        if args[3] == "PUT":
            state["protection"][branch] = json.load(sys.stdin)
        elif args[3] == "POST":
            assert rest == "/required_signatures", rest
            state["protection"][branch]["required_signatures"] = True
        elif branch not in state["protection"]:
            sys.exit("gh: Branch not protected (HTTP 404)")
        print(json.dumps(report(state["protection"][branch])))
path.write_text(json.dumps(state))
"""

# Like branch protection: a sprint branch can be created but not pushed to. Tests that stand for
# merging a pull request set MERGING.
UPDATE_HOOK = """#!/bin/sh
case "$1" in refs/heads/sprint/*) ;; *) exit 0 ;; esac
case "$2" in *[!0]*) [ -n "$MERGING" ] ;; esac
"""

# Stands for a pull request that is merged into the sprint while its tests run.
LATE_COMMIT = """
import os, subprocess, sys
commit = subprocess.run(["git", "commit-tree", "-p", "HEAD", "-m", "Late", "HEAD^{tree}"],
                        check=True, capture_output=True, text=True).stdout.strip()
subprocess.run(["git", "push", "--quiet", sys.argv[1], f"{commit}:refs/heads/sprint/first"],
               check=True, env={**os.environ, "MERGING": "1"})
"""

PROTECTION = {
    "required_status_checks": None, "restrictions": None, "enforce_admins": True,
    "required_pull_request_reviews": {
        "dismiss_stale_reviews": False, "require_code_owner_reviews": False,
        "require_last_push_approval": False, "required_approving_review_count": 0},
    **dict.fromkeys(("required_signatures", "required_linear_history", "allow_force_pushes",
                     "allow_deletions", "block_creations", "required_conversation_resolution",
                     "lock_branch", "allow_fork_syncing"), False)}


class Crash(Exception):
    pass


@contextlib.contextmanager
def crash(owner, name, after):
    """Make the first call of a method raise Crash, before or after it does its work."""
    real = getattr(owner, name)

    def run(*args, **kwargs):
        if after:
            real(*args, **kwargs)
        raise Crash
    with mock.patch.object(owner, name, run):
        yield


class SprintTest(test_choosing.ChoosingTest):
    opened_already = False  # whether each test starts with sprint/first open

    @classmethod
    def prepare_copy(cls, directory):
        """Make the starting state. Each test gets a copy, which is much quicker."""
        first = cls()
        try:
            first.prepare()
            shutil.copytree(first.root, directory, symlinks=True, dirs_exist_ok=True)
        finally:
            first.doCleanups()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "copy"
        copy_prepared(self.prepare_copy, self.root)
        self.remote, self.repo = self.root / "remote.git", self.root / "alice"
        self.bin = self.root / "bin"
        self.queue = Queue(self.repo)
        self.start = self.branch("trunk")
        path = mock.patch.dict(os.environ,
                               {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"})
        path.start()
        self.addCleanup(path.stop)

    def prepare(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)
        self.save({"admin": True, "pulls": [], "rulesets": {}, "protection": {"trunk": PROTECTION}})
        hook = self.remote / "hooks" / "update"
        hook.parent.mkdir(exist_ok=True)
        link_script(hook, UPDATE_HOOK)
        self.tasks("- [ ] One.", "- [ ] Two.")
        if self.opened_already:
            self.assertEqual(self.open()[0], 0)

    def save(self, state):
        (self.bin / "github.json").write_text(json.dumps(state))

    def github(self, **changes):
        state = json.loads((self.bin / "github.json").read_text())
        if changes:
            state.update(changes)
            self.save(state)
        return state

    def pull(self, branch, state, number):
        pulls = [pull for pull in self.github()["pulls"] if pull["number"] != number]
        self.github(pulls=[*pulls, {"number": number, "headRefName": branch, "state": state,
                                    "url": f"https://example.invalid/pull/{number}",
                                    "baseRefName": "trunk", "isCrossRepository": False,
                                    "mergedAt": "2026-03-04T05:06:07Z"}])

    def set_state(self, number, state):
        pulls = self.github()["pulls"]
        next(pull for pull in pulls if pull["number"] == number)["state"] = state
        self.github(pulls=pulls)

    def merge(self, branch, path, content):
        """Stand for merging a pull request that writes one file."""
        with mock.patch.dict(os.environ, {"MERGING": "1"}):
            return self.push(branch, path, content)

    def read_config(self):
        return self.queue.config(self.queue.load())

    def branch(self, name):
        return git(self.remote, "for-each-ref", "--format=%(objectname)", f"refs/heads/{name}")

    def file(self, branch, path):
        return git(self.remote, "show", f"{branch}:{path}")

    def open(self, name="first"):
        return self.workq("sprint", "open", name)

    def close(self, test="exit 0"):
        """Close the sprint. `test` must mean the same to `sh` and, on Windows, to `cmd.exe`."""
        return self.workq("sprint", "close", "--test", test)

    def assert_refused(self, result, part):
        code, _, err = result
        self.assertEqual(code, 1, err)
        self.assertIn(part, err)


class OpenTest(SprintTest):
    def test_a_sprint_is_created_protected_and_made_the_target(self):
        code, out, err = self.open()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("sprint/first", out)
        self.assertEqual(self.branch("sprint/first"), self.start)
        self.assertEqual(self.github()["protection"]["sprint/first"],
                         {name: value for name, value in PROTECTION.items()
                          if name != "required_signatures"})
        self.assertEqual(self.read_config(), {"target": "sprint/first"})
        self.assertEqual(json.loads(self.workq("claim", "--worker", "bob")[1])["target"],
                         "sprint/first")

    def test_opening_an_open_sprint_again_changes_nothing(self):
        self.assertEqual(self.open()[0], 0)
        tip, state = self.tip(), self.github()
        code, _, err = self.open()
        self.assertEqual(code, 0)
        self.assertIn("already open", err)
        self.assertEqual((self.tip(), self.github()), (tip, state))

    def test_another_sprint_cannot_open_meanwhile(self):
        self.assertEqual(self.open()[0], 0)
        tip = self.tip()
        self.assert_refused(self.open("second"), "sprint/first is open")
        self.assertEqual((self.tip(), self.branch("sprint/second")), (tip, ""))

    def test_everything_is_checked_before_anything_changes(self):
        def nothing_changed():
            self.assertEqual((self.tip(), self.branch("sprint/first")), (tip, ""))
        tip = self.tip()
        for name in ("", "a/b", "-x", "a..b", "x.lock", "a b"):
            with self.subTest(name):
                code, _, err = self.workq("sprint", "open", "--", name)
                self.assertEqual(code, 1)
                self.assertIn("not a sprint name", err)
        cases = [({"admin": False}, "admin access to the GitHub repo, to protect its branches. "
                                    "Only the project's lead needs that. A worker does not"),
                 ({"rulesets": {"trunk": [7], "sprint/first": [8]}}, "ruleset 7"),
                 ({"protection": {"trunk": {**PROTECTION, "novelty": True}}}, "novelty")]
        for change, part in cases:
            with self.subTest(part):
                before = self.github()
                self.github(**change)
                self.assert_refused(self.open(), part)
                self.save(before)
        nothing_changed()
        self.config('{"target": "elsewhere"}')
        tip = self.tip()
        self.assert_refused(self.open(), "elsewhere is open")
        nothing_changed()

    def test_an_unprotected_default_branch_gives_an_unprotected_sprint(self):
        self.github(protection={})
        code, _, err = self.open()
        self.assertEqual(code, 0)
        self.assertIn("no branch protection", err)
        self.assertEqual(self.github()["protection"], {})

    def test_every_setting_is_copied(self):
        people = {"users": ["ann"], "teams": [], "apps": []}
        reported = {
            "required_status_checks": {"strict": True, "contexts": ["ci", "lint"], "checks": [
                {"context": "lint", "app_id": None}, {"context": "ci", "app_id": 5}]},
            "required_pull_request_reviews": {
                "dismiss_stale_reviews": True, "required_approving_review_count": 2,
                "bypass_pull_request_allowances": {"users": [{"login": "ann"}]}},
            "restrictions": {"users": [{"login": "ann"}], "teams": [], "apps": []},
            "required_signatures": {"enabled": True}, "lock_branch": {"enabled": True}}
        repo, calls = Repo("."), []

        def api(path, method="GET", body=None, kind=dict):
            calls.append((method, path, body))
            return reported
        with mock.patch.object(repo, "_api", api):
            settings = repo.protection("trunk")
            repo.protect("sprint/x", settings)
            path = "/branches/sprint%2Fx/protection"
            self.assertEqual([call[:2] for call in calls[1:]], [
                ("PUT", path), ("POST", f"{path}/required_signatures"), ("GET", path)])
            sent = calls[1][2]
            self.assertEqual(sent["required_status_checks"], {
                "strict": True, "contexts": ["ci", "lint"], "checks": [
                    {"context": "ci", "app_id": 5}, {"context": "lint", "app_id": -1}]})
            self.assertEqual(sent["required_pull_request_reviews"], {
                "dismiss_stale_reviews": True, "required_approving_review_count": 2,
                "bypass_pull_request_allowances": people})
            self.assertEqual(sent["restrictions"], people)
            self.assertIs(sent["lock_branch"], True)
            self.assertIs(sent["enforce_admins"], False)
            with self.assertRaisesRegex(GitHubError, "did not protect"):
                repo.protect("sprint/x", {**settings, "enforce_admins": True})

    def test_a_failure_at_any_step_is_finished_by_running_it_again(self):
        # Failing after a step is failing before the next one.
        steps = [(Queue, "push_branch", False), (Repo, "protect", False),
                 (Queue, "write_config", False), (Queue, "write_config", True)]
        for number, (owner, name, after) in enumerate(steps):
            with self.subTest(name, after=after):
                sprint = f"s{number}"
                with crash(owner, name, after), self.assertRaises(Crash):
                    self.open(sprint)
                self.assertEqual(self.open(sprint)[0], 0)
                self.assertEqual(self.branch(f"sprint/{sprint}"), self.start)
                self.assertIn(f"sprint/{sprint}", self.github()["protection"])
                self.assertEqual(self.read_config(), {"target": f"sprint/{sprint}"})
                self.config('{"target": null}')

    def test_a_branch_left_by_a_failure_is_moved_up_unless_it_is_protected(self):
        for name, merging, moved in (("a", "1", True), ("b", "", False)):
            with self.subTest(name):
                with crash(Repo, "protect", False), self.assertRaises(Crash):
                    self.open(name)
                old = self.branch("trunk")
                new = self.push("trunk", name, "x")
                with mock.patch.dict(os.environ, {"MERGING": merging}):
                    code, _, err = self.open(name)
                self.assertEqual(code, 0, err)
                self.assertEqual(self.branch(f"sprint/{name}"), new if moved else old)
                self.assertEqual("older commit of trunk" in err, not moved)
                self.assertEqual(self.read_config(), {"target": f"sprint/{name}"})
                self.config('{"target": null}')

    def test_a_used_name_is_refused(self):
        self.push("sprint/first", "work", "x")
        self.assert_refused(self.open(), "used before")
        self.hold("One.", target="sprint/second")
        self.assert_refused(self.open("second"), "used before")
        self.pull("sprint-close/third", "MERGED", 5)
        self.assert_refused(self.open("third"), "used before")

    def test_a_queue_that_moves_meanwhile_does_not_stop_it(self):
        real, moved = Queue.write_config, []

        def write(queue, *args):
            if not moved:
                moved.append(self.hold("One."))
            return real(queue, *args)
        with mock.patch.object(Queue, "write_config", write):
            self.assertEqual(self.open()[0], 0)
        self.assertEqual(self.read_config(), {"target": "sprint/first"})
        self.assertIn(moved[0].task, self.queue.load().claims)

    def test_a_target_changed_meanwhile_is_not_overwritten(self):
        real = Repo.protect

        def protect(repo, *args):
            real(repo, *args)
            self.config('{"target": null}')
        with mock.patch.object(Repo, "protect", protect):
            self.assert_refused(self.open(), "just changed")
        self.assertEqual(self.read_config(), {"target": None})

    def test_opening_a_sprint_keeps_holds(self):
        hold = {"task": None, "heading": ["Work"], "text": "One.", "for": "alice",
                "expires_at": "2099-01-01T00:00:00Z"}
        self.config(json.dumps({"target": "trunk", "holds": [hold]}))
        self.assertEqual(self.open()[0], 0)
        self.assertEqual(self.read_config()["holds"], [hold])
        self.assertEqual(self.read_config()["target"], "sprint/first")


class CloseTest(SprintTest):
    opened_already = True

    def deliver(self, text="One.", number=12):
        """Finish a task: its pull request is merged into the sprint."""
        claim = self.hold(text, target="sprint/first")
        self.queue.submit(claim.task, claim.attempt, number)
        self.pull(claim.branch, "MERGED", number)
        self.merge("sprint/first", "work", "done\n")
        return claim

    def closing_pulls(self):
        return [pull for pull in self.github()["pulls"]
                if pull["headRefName"] == "sprint-close/first"]

    def assert_clean(self):
        """No checkout is left behind in the clone."""
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def test_it_waits_for_unfinished_claims_and_takes_no_new_ones(self):
        self.deliver()
        running = self.hold("Two.", target="sprint/first")
        lost = self.hold("Three.", target="sprint/first", expired=True)
        review = self.hold("Four.", target="sprint/first")
        self.queue.submit(review.task, review.attempt, 13)
        paused = self.hold("Five.", target="sprint/first")
        self.queue.pause(paused.task, paused.attempt, "Stuck.")
        other = self.hold("Six.")
        code, out, _ = self.close("echo ran > ran && exit 1")
        self.assertEqual(code, 3)
        for claim in (running, lost, review):
            self.assertIn(claim.task, out)
        for claim in (paused, other):
            self.assertNotIn(claim.task, out)
        self.assertIn("PR 13", out)
        self.assertIn("has expired", out)
        self.assertEqual(self.read_config(), {"target": None, "closing": "sprint/first"})
        self.assertEqual(self.branch("sprint-close/first"), "")
        self.assertEqual(self.workq("claim", "--worker", "eve")[0], 3)
        self.assert_refused(self.open("second"), "unfinished claims")

        for claim in (running, lost):
            self.queue.release(claim.task, MAINTAINER, "Closing.")
        self.pull(review.branch, "MERGED", 13)
        self.assertEqual(self.close()[0], 0)
        self.assertEqual(len(self.closing_pulls()), 1)

    def test_it_opens_one_pull_request_and_merges_nothing(self):
        claim = self.deliver()
        sprint, trunk = self.branch("sprint/first"), self.branch("trunk")
        code, out, _ = self.close()
        self.assertEqual(code, 0)
        [pull] = self.closing_pulls()
        self.assertIn(f"PR {pull['number']}", out)
        self.assertEqual((pull["baseRefName"], pull["state"]), ("trunk", "OPEN"))
        self.assertIn(f"{claim.task} (#12): One.", pull["body"])
        self.assertEqual((self.branch("sprint/first"), self.branch("trunk")), (sprint, trunk))
        self.assertEqual(self.branch("sprint-close/first"), sprint)
        code, again, _ = self.close("exit 1")  # already tested, so the tests do not run
        self.assertEqual((code, again), (0, out))
        self.set_state(pull["number"], "MERGED")
        self.assertIn("was merged", self.close()[1])
        self.assertEqual(len(self.closing_pulls()), 1)
        self.assert_clean()

    def test_changes_on_the_default_branch_are_merged_and_tested(self):
        self.deliver()
        self.push("trunk", "fix", "fixed\n")
        sprint = self.branch("sprint/first")
        status = git(self.repo, "status", "--porcelain=v2", "--branch")
        code, _, err = self.close("git grep -q done work && git grep -q fixed fix")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.file("sprint-close/first", "work"), "done")
        self.assertEqual(self.file("sprint-close/first", "fix"), "fixed")
        self.assertEqual(self.branch("sprint/first"), sprint)
        self.assertEqual(git(self.repo, "status", "--porcelain=v2", "--branch"), status)
        self.assert_clean()

    def test_a_conflict_is_left_to_the_maintainer(self):
        self.deliver()
        self.push("trunk", "work", "something else\n")
        self.assert_refused(self.close(), "conflicts in work; merge trunk into sprint/first")
        self.assertEqual((self.branch("sprint-close/first"), self.closing_pulls()), ("", []))
        self.assert_clean()
        self.merge_trunk("work", "both\n")
        code, _, err = self.close()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.file("sprint-close/first", "work"), "both")

    def merge_trunk(self, path, content):
        """Stand for a pull request that merges the default branch and settles a conflict."""
        git(self.repo, "fetch", "--quiet", "origin", "trunk", "sprint/first")
        git(self.repo, "checkout", "--quiet", "--detach", self.branch("sprint/first"))
        # It stops at the conflict. The person's own configuration may allow only fast-forwards.
        subprocess.run(["git", "-C", self.repo, "merge", "--quiet", "--ff", self.branch("trunk")],
                       capture_output=True)
        (self.repo / path).write_text(content, newline="\n")
        git(self.repo, "add", path)
        git(self.repo, "commit", "--quiet", "-m", "Merge trunk")
        with mock.patch.dict(os.environ, {"MERGING": "1"}):
            git(self.repo, "push", "--quiet", "origin", "HEAD:refs/heads/sprint/first")

    def test_failing_tests_stop_it_until_they_are_fixed(self):
        self.deliver()
        self.assert_refused(self.close("git grep -q fixed work"), "tests failed with status 1")
        self.assertEqual((self.branch("sprint-close/first"), self.closing_pulls()), ("", []))
        self.assert_clean()
        self.merge("sprint/first", "work", "fixed\n")
        self.assertEqual(self.close("git grep -q fixed work")[0], 0)
        self.assertEqual(len(self.closing_pulls()), 1)

    def test_a_sprint_that_changes_during_its_tests_is_not_delivered(self):
        self.deliver()
        script = self.root / "late.py"
        script.write_text(LATE_COMMIT)
        self.assert_refused(self.close(f'"{sys.executable}" "{script}" "{self.remote}"'),
                            "changed while its tests ran")
        self.assertEqual(self.branch("sprint-close/first"), "")

    def test_a_failure_at_any_step_is_finished_by_running_it_again(self):
        self.deliver()
        # Failing after a step is failing before the next one.
        for owner, name, after in [(Queue, "write_config", False), (Queue, "push_branch", False),
                                   (PullRequests, "create", False), (PullRequests, "create", True)]:
            with self.subTest(name, after=after):
                with crash(owner, name, after), self.assertRaises(Crash):
                    self.close()
                self.assert_clean()
                self.push("trunk", f"{name}{after}", "x")  # the default branch moves too
                self.assertEqual(self.close()[0], 0)
                [pull] = self.closing_pulls()
                self.assertEqual(pull["state"], "OPEN")
                self.assertEqual(self.file("sprint-close/first", f"{name}{after}"), "x")
                self.assertEqual(self.file("sprint-close/first", "work"), "done")
                # Start again from an open sprint without a pull request.
                self.github(pulls=[pull for pull in self.github()["pulls"]
                                   if pull["headRefName"] != "sprint-close/first"])
                git(self.remote, "update-ref", "-d", "refs/heads/sprint-close/first")
                self.config('{"target": "sprint/first"}')

    def test_a_pull_request_closed_without_merging_can_be_opened_again(self):
        self.deliver()
        self.close()
        [pull] = self.closing_pulls()
        self.set_state(pull["number"], "CLOSED")
        self.assertEqual(self.close()[0], 0)
        self.assertEqual([pull["state"] for pull in self.closing_pulls()], ["CLOSED", "OPEN"])

    def test_the_next_sprint_waits_for_the_pull_request(self):
        self.deliver()
        with crash(Queue, "push_branch", False), self.assertRaises(Crash):
            self.close()
        self.assert_refused(self.open("second"), "has not been delivered")
        self.close()
        [pull] = self.closing_pulls()
        self.set_state(pull["number"], "MERGED")
        self.assertEqual(self.open("second")[0], 0)
        self.assertEqual(self.read_config(), {"target": "sprint/second"})

    def test_unclaimed_spare_tasks_carry_over_to_the_next_sprint(self):
        self.push("sprint/first", "TASKS.md",
                  "## Work\n\n- [ ] One.\n\n- [ ] Two.\n\n- [ ] Spare.\n")
        code, _, err = self.close()
        self.assertEqual(code, 0, err)
        [pull] = self.closing_pulls()
        self.assertIn("- [ ] Spare.", self.file("sprint-close/first", "TASKS.md"))
        self.set_state(pull["number"], "MERGED")
        git(self.remote, "update-ref", "refs/heads/trunk", self.branch("sprint-close/first"))
        self.assertIn("- [ ] Spare.", self.file("trunk", "TASKS.md"))
        code, _, err = self.open("second")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read_config(), {"target": "sprint/second"})
        code, out, err = self.workq("claim", "Spare.", "--worker", "eve")
        self.assertEqual(code, 0, err)
        claim = json.loads(out)
        self.assertEqual((claim["target"], claim["text"]), ("sprint/second", "Spare."))

    def test_a_rejected_sprint_does_not_block_the_next(self):
        self.deliver()
        self.close()
        self.set_state(self.closing_pulls()[0]["number"], "CLOSED")
        code, _, err = self.open("second")
        self.assertEqual(code, 0)
        self.assertIn("closed without merging", err)

    def test_a_sprint_that_did_nothing_closes_without_a_pull_request(self):
        code, out, _ = self.close("exit 1")
        self.assertEqual(code, 0)
        self.assertIn("nothing to deliver", out)
        self.assertEqual(self.github()["pulls"], [])
        self.assertEqual(self.open("second")[0], 0)

    def test_there_must_be_a_sprint_to_close(self):
        for config, part in [('{"target": null}', "no sprint is open"),
                             ('{"target": "trunk"}', "no sprint is open"),
                             ('{"target": "elsewhere"}', "not a sprint"),
                             ('{"target": "sprint/gone"}', "does not exist")]:
            with self.subTest(config):
                self.config(config)
                tip = self.tip()
                self.assert_refused(self.close(), part)
                self.assertEqual(self.tip(), tip)

    def test_other_settings_in_the_config_are_kept(self):
        hold = {"task": None, "heading": ["Work"], "text": "One.", "for": "alice",
                "expires_at": "2099-01-01T00:00:00Z"}
        self.config(json.dumps({"target": "sprint/first", "later": [1], "holds": [hold]}))
        self.assertEqual(self.close()[0], 0)
        self.assertEqual(self.read_config(),
                         {"target": None, "later": [1], "holds": [hold], "closing": "sprint/first"})

    def test_a_hold_does_not_hold_up_closing(self):
        hold = {"task": None, "heading": ["Work"], "text": "Two.", "for": "alice",
                "expires_at": "2099-01-01T00:00:00Z"}
        self.config(json.dumps({"target": "sprint/first", "holds": [hold]}))
        code, out, err = self.close()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("nothing to deliver", out)
        self.assertEqual(self.read_config()["holds"], [hold])



class EndTest(SprintTest):
    opened_already = True

    def end(self):
        return self.workq("sprint", "end")

    def deliver(self, text="One.", number=12):
        """Finish a task: its pull request is merged into the sprint."""
        claim = self.hold(text, target="sprint/first")
        self.queue.submit(claim.task, claim.attempt, number)
        self.pull(claim.branch, "MERGED", number)
        self.merge("sprint/first", "work", "done\n")
        return claim

    def closing_pulls(self):
        return [pull for pull in self.github()["pulls"]
                if pull["headRefName"] == "sprint-close/first"]

    def assert_clean(self):
        """No checkout is left behind in the clone."""
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def test_it_refuses_while_a_sprint_is_open(self):
        tip = self.tip()
        code, out, err = self.end()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("sprint/first is open", err)
        self.assertIn("workq sprint close", err)
        self.assertEqual(self.tip(), tip)

    def test_it_refuses_while_claims_are_unfinished(self):
        self.hold("Running.", target="sprint/first")
        self.assertEqual(self.close()[0], 3)
        before = self.tip()
        code, out, err = self.end()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("still has unfinished claims", err)
        self.assertIn("workq sprint close", err)
        self.assertEqual(self.tip(), before)

    def test_it_refuses_while_the_delivery_pull_request_is_open(self):
        self.deliver()
        self.assertEqual(self.close()[0], 0)
        before = self.tip()
        code, out, err = self.end()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("is not closed until PR", err)
        self.assertIn("merged or closed", err)
        self.assertEqual(self.tip(), before)

    def test_it_refuses_while_the_sprint_is_undelivered(self):
        self.deliver()
        with crash(Queue, "push_branch", False), self.assertRaises(Crash):
            self.close()
        self.assertEqual(self.read_config(), {"target": None, "closing": "sprint/first"})
        before = self.tip()
        code, out, err = self.end()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("has not been delivered", err)
        self.assertIn("workq sprint close", err)
        self.assertEqual(self.tip(), before)
        self.assert_clean()

    def test_it_restores_the_default_branch_and_runs_again_quietly(self):
        self.deliver()
        self.assertEqual(self.close()[0], 0)
        [pull] = self.closing_pulls()
        self.set_state(pull["number"], "MERGED")
        self.assertEqual(self.close()[0], 0)
        self.assertIn("workq sprint end", self.close()[1])

        code, out, err = self.workq("claim", "--worker", "eve")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("The maintainer opens the next one, or runs `workq sprint end`", err)

        code, out, err = self.end()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("new work goes to trunk", out)
        self.assertEqual(self.read_config(), {"target": "trunk"})
        tip = self.tip()
        code, out, err = self.end()
        self.assertEqual(code, 0)
        self.assertIn("already goes to trunk", err)
        self.assertIn("nothing was changed", err)
        self.assertEqual(self.tip(), tip)

        code, out, err = self.workq("sprint")
        self.assertEqual(code, 0, err)
        self.assertIn("new work goes to trunk", out)

        code, out, err = self.workq("claim", "--worker", "eve")
        self.assertEqual((code, err), (0, ""))
        claim = json.loads(out)
        self.assertEqual(claim["target"], "trunk")
        self.assertIn(claim["text"], ("One.", "Two."))

        code, _, err = self.open("second")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read_config(), {"target": "sprint/second"})

    def test_a_null_target_without_a_closing_sprint_can_be_ended(self):
        hold = {"task": None, "heading": ["Work"], "text": "One.", "for": "alice",
                "expires_at": "2099-01-01T00:00:00Z"}
        self.config(json.dumps({"target": None, "later": [1], "holds": [hold]}))
        code, out, err = self.end()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("new work goes to trunk", out)
        self.assertEqual(self.read_config(),
                         {"target": "trunk", "later": [1], "holds": [hold]})


class NoGapTest(SprintTest):
    """A new sprint while the last one's delivery pull request is open."""

    opened_already = True

    def prepare(self):
        super().prepare()
        self.merge("sprint/first", "code", "a\nb\nc\nd\ne\nf\ng\n")
        self.assertEqual(self.close()[0], 0)
        self.assertEqual(self.open("second")[0], 0)

    def delivery(self):
        return next(pull for pull in self.github()["pulls"]
                    if pull["headRefName"] == "sprint-close/first")

    def merge_delivery(self, squash=False):
        """Merge the delivery into the default branch, as GitHub would."""
        number = self.delivery()["number"]
        head = self.branch("sprint-close/first")
        if squash:
            commit = git(self.repo, "commit-tree", f"{head}^{{tree}}", "-p",
                         self.branch("trunk"), "-m", "Squashed")
        else:
            git(self.repo, "fetch", "--quiet", "origin")
            git(self.repo, "checkout", "--quiet", "--detach", "origin/trunk")
            git(self.repo, "merge", "--quiet", "--no-ff", "-m", "Merged", head)
            commit = git(self.repo, "rev-parse", "HEAD")
        self.delivery_commit = commit
        git(self.repo, "push", "--quiet", "origin", f"{commit}:refs/heads/trunk")
        self.set_state(number, "MERGED")

    def sync(self):
        return self.workq("sprint", "sync")

    def deliver(self, *args, result="SUCCESS"):
        def get(pulls, number):
            pr = next(p for p in self.github()["pulls"] if p["number"] == number)
            return PullRequestDetails(number, pr["state"].lower(), pr["baseRefName"],
                                      pr["headRefName"], False, ())

        def progress(pulls, number):
            pr = get(pulls, number)
            return (pr.state, pr.base, self.branch(pr.branch), "MERGEABLE",
                    [CheckResult("tests", result)])

        def merge(pulls, number, commit, *, merge_commit):
            self.assertTrue(merge_commit)
            self.assertEqual(commit, self.branch(get(pulls, number).branch))
            if number == self.delivery()["number"]:
                self.merge_delivery()
            else:
                self.merge_sync()

        with (mock.patch.object(PullRequests, "progress", progress),
              mock.patch.object(PullRequests, "merge_commit",
                                lambda pulls, number: self.delivery_commit),
              mock.patch.object(PullRequests, "get", get),
              mock.patch.object(PullRequests, "merge", merge),
              mock.patch.object(PullRequests, "allows_merge_commits", return_value=True),
              mock.patch("workq.check_wait.sleep")):
            return self.workq("sprint", "deliver", *args)

    def test_deliver_previews_then_merges_both_once(self):
        before = self.github()
        code, out, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertIn("into trunk", out)
        self.assertIn("into sprint/second", out)
        self.assertEqual(self.github(), before)
        for _ in range(2):
            code, _, err = self.deliver("--yes")
            self.assertEqual(code, 0, err)
        self.assertEqual(self.delivery()["state"], "MERGED")
        self.assertEqual([pr["state"] for pr in self.sync_pulls()], ["MERGED"])

    def test_deliver_stops_on_failed_checks(self):
        self.assert_refused(self.deliver("--yes", result="FAILURE"), "failed check")
        self.assertEqual(self.delivery()["state"], "OPEN")
        self.assertFalse(self.sync_pulls())

    def test_deliver_resumes_an_open_sync(self):
        self.merge_delivery()
        self.assert_refused(self.deliver("--yes", result="FAILURE"), "failed check")
        sync, = self.sync_pulls()
        self.assertEqual(sync["state"], "OPEN")
        code, out, err = self.deliver()
        self.assertEqual(code, 0, err)
        self.assertIn(f"PR {sync['number']}", out)
        code, _, err = self.deliver("--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual([pr["state"] for pr in self.sync_pulls()], ["MERGED"])

    def test_deliver_refuses_late_fix_before_merge(self):
        self.merge("trunk", "late", "more")
        self.assert_refused(self.deliver(), "sprint close")
        self.assert_refused(self.deliver("--yes"), "sprint close")
        self.assertEqual(self.delivery()["state"], "OPEN")
        self.assertFalse(self.sync_pulls())

    def test_deliver_rechecks_after_waiting(self):
        with mock.patch("workq.check_wait.wait",
                        side_effect=lambda *args: self.merge("trunk", "late", "more")):
            self.assert_refused(self.deliver("--yes"), "sprint close")
        self.assertEqual(self.delivery()["state"], "OPEN")

    def test_deliver_syncs_late_fix_on_retry(self):
        self.merge_delivery()
        self.merge("trunk", "late", "more")
        for _ in range(2):
            code, _, err = self.deliver("--yes")
            self.assertEqual(code, 0, err)
        self.assertEqual(self.file("sprint/second", "late"), "more")
        self.assertEqual([pr["state"] for pr in self.sync_pulls()], ["MERGED"])

    def test_deliver_refuses_different_files_on_retry(self):
        self.merge("trunk", "late", "more")
        self.merge_delivery()
        self.assert_refused(self.deliver("--yes"), "tested files")
        self.assertFalse(self.sync_pulls())

    def sync_pulls(self):
        return [pull for pull in self.github()["pulls"]
                if pull["headRefName"].startswith("sprint-sync/")]

    def merge_sync(self):
        """Merge the newest sync pull request into the sprint, with a merge commit."""
        pull = self.sync_pulls()[-1]
        git(self.repo, "fetch", "--quiet", "origin")
        git(self.repo, "checkout", "--quiet", "--detach", "origin/sprint/second")
        git(self.repo, "merge", "--quiet", "--no-ff", "-m", "Sync",
            f"origin/{pull['headRefName']}")
        with mock.patch.dict(os.environ, {"MERGING": "1"}):
            git(self.repo, "push", "--quiet", "origin", "HEAD:refs/heads/sprint/second")
        self.set_state(pull["number"], "MERGED")

    def listed(self):
        code, out, err = self.workq("sprint", "--json")
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_the_new_sprint_starts_at_the_head_of_the_delivery_and_takes_claims(self):
        head = self.branch("sprint-close/first")
        self.assertEqual(self.branch("sprint/second"), head)
        self.assertEqual(self.read_config(), {
            "target": "sprint/second", "after": {"sprint": "sprint/first", "head": head}})
        self.assertIn("- [ ] Two.", self.file("sprint/second", "TASKS.md"))
        code, out, err = self.workq("claim", "Two.", "--worker", "eve")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["target"], "sprint/second")
        self.assertEqual(self.open("second")[0], 0)  # again: nothing to do

    def test_the_list_shows_the_delivery_and_the_open_sprint(self):
        data = self.listed()
        self.assertEqual(data["open"]["branch"], "sprint/second")
        self.assertEqual([sprint["branch"] for sprint in data["delivering"]], ["sprint/first"])
        self.assertEqual((data["past"], data["advice"]), ([], []))
        code, out, _ = self.workq("sprint")
        self.assertIn("delivering: sprint/first", out)
        self.assertIn("open: sprint/second", out)
        self.assertIn("delivering", self.workq("sprint", "--table")[1])

    def test_it_waits_for_the_delivery_before_syncing_or_closing(self):
        for result in (self.sync(), self.close()):
            self.assert_refused(result, f"PR {self.delivery()['number']}")
        self.assertEqual(self.read_config()["target"], "sprint/second")
        self.assertEqual(self.sync_pulls(), [])

    def test_a_late_fix_comes_into_the_sprint_and_running_again_changes_nothing(self):
        self.merge_delivery()
        self.merge("trunk", "code", "a, fixed\nb\nc\nd\ne\nf\ng\n")
        self.merge("sprint/second", "code", "a\nb\nc\nd\ne\nf\ng, from the second\n")
        self.assertTrue(any("workq sprint sync" in line for line in self.listed()["advice"]))
        code, out, err = self.sync()
        self.assertEqual(code, 0, err)
        [pull] = self.sync_pulls()
        self.assertIn(f"PR {pull['number']}", out)
        self.assertEqual(pull["baseRefName"], "sprint/second")
        self.assertIn("merge commit", pull["body"])
        self.assertNotIn("conflicts", err)
        again = self.sync()
        self.assertEqual((again[0], again[1]), (0, out))
        self.assertEqual(len(self.sync_pulls()), 1)

        self.merge_sync()
        self.assertEqual(self.file("sprint/second", "code"),
                         "a, fixed\nb\nc\nd\ne\nf\ng, from the second")
        self.assertEqual(self.listed()["advice"], [])
        code, out, err = self.sync()
        self.assertEqual((code, out), (0, ""), err)
        self.assertEqual(len(self.sync_pulls()), 1)
        self.assertEqual(self.close()[0], 0)

    def test_after_a_squash_only_what_changed_since_conflicts(self):
        self.merge_delivery(squash=True)
        # The second sprint changed a line that the first had added: no conflict with itself.
        self.merge("sprint/second", "code", "a\nb\nc\nd\ne\nf\ng, from the second\n")
        self.merge("trunk", "code", "a, fixed\nb\nc\nd\ne\nf\ng\n")
        self.assert_refused(self.close(), "squash")
        code, _, err = self.sync()
        self.assertEqual(code, 0, err)
        self.assertIn("squashed", err)
        self.assertNotIn("conflicts", err)
        self.merge_sync()
        self.assertEqual(self.file("sprint/second", "code"),
                         "a, fixed\nb\nc\nd\ne\nf\ng, from the second")
        # A later fix needs nothing special.
        self.merge("trunk", "code", "a, fixed\nb\nc\nd, too\ne\nf\ng\n")
        code, _, err = self.sync()
        self.assertEqual(code, 0, err)
        self.assertNotIn("squashed", err)
        self.assertNotIn("conflicts", err)
        self.merge_sync()
        self.assertEqual(self.close()[0], 0)

    def test_a_fix_to_a_line_that_the_sprint_changed_is_reported_as_a_conflict(self):
        self.merge_delivery()
        self.merge("sprint/second", "code", "a, second\nb\nc\nd\ne\nf\ng\n")
        self.merge("trunk", "code", "a, fixed\nb\nc\nd\ne\nf\ng\n")
        code, _, err = self.sync()
        self.assertEqual(code, 0, err)
        self.assertIn("it conflicts in code", err)
        self.assertEqual(len(self.sync_pulls()), 1)
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def test_a_delivery_closed_without_merging_is_said_and_nothing_is_lost(self):
        head = self.branch("sprint-close/first")
        self.set_state(self.delivery()["number"], "CLOSED")
        [line] = self.listed()["advice"]
        self.assertIn("closed without merging", line)
        self.assertIn("sprint/second has that work", line)
        self.assertIn("to do: ", self.workq("sprint")[1])
        self.assertEqual(self.branch("sprint-close/first"), head)
        self.assertEqual(self.close()[0], 0)  # and it delivers both


class RejectedDeliveryTest(SprintTest):
    opened_already = True

    def test_without_a_next_sprint_the_list_says_what_to_do(self):
        self.merge("sprint/first", "work", "done\n")
        self.close()
        self.set_state(self.github()["pulls"][0]["number"], "CLOSED")
        code, out, err = self.workq("sprint")
        self.assertEqual(code, 0, err)
        self.assertIn("was closed without merging", out)
        self.assertIn("workq sprint close", out)

    def test_holds_and_paused_tasks_stay_when_the_next_opens_early(self):
        paused = self.hold("Two.", target="sprint/first")
        self.queue.pause(paused.task, paused.attempt, "Stuck.")
        config = {"target": "sprint/first", "holds": [{"text": "One."}]}
        self.config(json.dumps(config))
        self.merge("sprint/first", "work", "done\n")
        self.assertEqual(self.close()[0], 0)
        before = self.queue.load().claims[paused.task]
        code, _, err = self.open("second")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read_config()["holds"], config["holds"])
        self.assertEqual(self.queue.load().claims[paused.task], before)


class ListTest(SprintTest):
    opened_already = True

    def show(self, *options, code=0):
        """Return what `workq sprint` prints, as data with --json."""
        result, out, err = self.workq("sprint", *options)
        self.assertEqual(result, code, err)
        return json.loads(out) if "--json" in options else out

    def past(self, *options):
        return [sprint["branch"] for sprint in self.show("--json", *options)["past"]]

    def submitted(self, text, number, state):
        claim = self.hold(text, target="sprint/first")
        self.queue.submit(claim.task, claim.attempt, number)
        self.pull(claim.branch, state, number)
        return claim

    def boxes(self, *boxes):
        with mock.patch.dict(os.environ, {"MERGING": "1"}):
            self.tasks(*boxes, branch="sprint/first")

    def test_tasks_of_the_open_sprint_are_counted_by_state(self):
        done, merged = (self.submitted(text, number, "MERGED")
                        for text, number in (("Done.", 12), ("Also done.", 13)))
        earlier = self.hold("Earlier.")  # finished before the sprint, on the default branch
        self.queue.submit(earlier.task, earlier.attempt, 11)
        self.pull(earlier.branch, "MERGED", 11)
        self.hold("Running.", target="sprint/first")
        self.submitted("In review.", 14, "OPEN")
        paused = self.hold("Paused.", target="sprint/first")
        self.queue.pause(paused.task, paused.attempt, "Stuck.")
        self.boxes(f"- [x] Done. <!-- workq:{done.task} -->", "- [x] Also done.",
                   f"- [x] Earlier. <!-- workq:{earlier.task} -->", "- [x] By hand.",
                   "- [ ] Running.", "- [ ] In review.", "- [ ] Paused.", "- [ ] Free.",
                   "- [ ] Free too.", "- [ ] Free three.")
        out = self.show()
        self.assertIn("open: sprint/first, opened ", out)
        self.assertIn("3 available, 1 claimed, 1 awaiting review, 1 paused, 2 finished", out)
        self.assertNotIn("past", out)
        data = self.show("--json")
        self.assertEqual(data["open"]["tasks"], {
            "available": 3, "waiting": 0, "claimed": 1, "awaiting review": 1, "paused": 1,
            "blocked": 0, "finished": 2})
        self.assertEqual((data["target"], data["open"]["branch"], data["closing"], data["past"]),
                         ("sprint/first", "sprint/first", None, []))
        self.boxes("- [ ] Twin.", "- [ ] Twin.", "- [ ] (a) First. <!-- workq:wq-0000000f -->",
                   "- [ ] Next.\n  Needs: a")
        self.assertIn("1 available, 1 waiting, 0 claimed, 0 awaiting review, 0 paused, 2 blocked",
                      self.show())

    def test_a_closing_sprint_says_what_it_is_waiting_for(self):
        claim = self.hold("One.", target="sprint/first")
        self.assertEqual(self.close()[0], 3)
        out = self.show()
        self.assertIn("no sprint is open", out)
        self.assertIn("closing: sprint/first", out)
        self.assertIn(f"{claim.task}: claimed by bob until", out)
        closing = self.show("--json")["closing"]
        self.assertEqual(closing["waiting_for"]["claims"][0]["task"], claim.task)

        self.queue.submit(claim.task, claim.attempt, 12)
        self.pull(claim.branch, "OPEN", 12)
        self.assertIn(f"{claim.task}: PR 12 by bob is not merged", self.show())

        self.pull(claim.branch, "MERGED", 12)
        self.merge("sprint/first", "work", "done\n")
        self.assertIn("`workq sprint close` to be run again", self.show())
        self.assertEqual(self.show("--json")["closing"]["waiting_for"],
                         {"claims": [], "pull_request": None, "undelivered": True})

        self.assertEqual(self.close()[0], 0)
        number = self.github()["pulls"][-1]["number"]
        self.assertIn(f"waiting for PR {number} to be merged or closed", self.show())
        self.assertEqual(self.show("--json")["closing"]["waiting_for"]["pull_request"], number)

        for state, text in (("CLOSED", "closed without merging"), ("MERGED", "merged 2026-03-04")):
            with self.subTest(state):
                self.pull("sprint-close/first", state, number)
                out = self.show()
                self.assertNotIn("closing", out)
                self.assertRegex(out, rf"past:\n  sprint/first, .*: PR {number} {text}\n")
                self.assertEqual(self.past(), ["sprint/first"])

    def three_sprints(self):
        """Create the same history as opening/closing three sprints, without their Git work."""
        self.pull("sprint-close/first", "CLOSED", 20)
        self.pull("sprint-close/first", "MERGED", 21)
        versions = [
            '{"target": null, "closing": "sprint/first"}',
            '{"target": "sprint/second"}',
            '{"target": null, "closing": "sprint/second"}',
            '{"target": "sprint/third"}',
            '{"target": null, "closing": "sprint/third"}',
            '{"target": "sprint/fourth"}',
        ]
        for content in versions:
            self.config(content)
        for name in ("second", "third", "fourth"):
            git(self.remote, "update-ref", f"refs/heads/sprint/{name}", self.start)
        self.tasks("- [ ] One.", "- [ ] Two.", branch="sprint/fourth")

    def test_past_sprints_are_listed_in_either_order(self):
        self.three_sprints()  # within a second or so, so the dates do not tell their order
        latest_first = ["sprint/third", "sprint/second", "sprint/first"]
        self.assertEqual(self.past(), latest_first)
        self.assertEqual(self.past("--reverse"), latest_first[::-1])
        for options, expected in (((), latest_first), (("--reverse",), latest_first[::-1])):
            out = self.show(*options)
            self.assertTrue(out.startswith("open: sprint/fourth"))
            lines = out.split("past:\n")[1].splitlines()
            self.assertEqual([line.split(",")[0].strip() for line in lines], expected)
        self.assertIn("PR 20 closed without merging, PR 21 merged 2026-03-04", out)
        self.assertIn("no pull request", out)
        self.assertEqual(self.show("--json")["past"][-1]["pull_requests"], [
            {"number": 20, "state": "closed", "merged_at": "2026-03-04T05:06:07Z"},
            {"number": 21, "state": "merged", "merged_at": "2026-03-04T05:06:07Z"}])

    def test_the_table_has_every_sprint_and_what_the_list_says_besides(self):
        self.three_sprints()
        names = [f"sprint/{name}" for name in ("fourth", "third", "second", "first")]
        for options, expected in (((), names), (("--reverse",), names[:1] + names[:0:-1])):
            header, *rows, blank, counts = self.show("--table", *options).splitlines()
            self.assertEqual([row.split()[1] for row in rows], expected)
            self.assertEqual([row.split()[0] for row in rows], ["open", "past", "past", "past"])
            self.assertEqual(blank, "")
            self.assertRegex(counts, "^sprint/fourth: 2 available, .* 0 finished$")
        self.assertIn("PR 20 closed without merging, PR 21 merged 2026-03-04", rows[1])
        self.assertEqual(rows[1].index("PR 20"), header.index("PULL REQUESTS"))
        with mock.patch("workq.table.terminal_width", return_value=60):
            row = self.show("--table").splitlines()[4]
        self.assertTrue(len(row) == 60 and row.endswith("..."), row)

        claim = self.hold("One.", target="sprint/fourth")
        self.assertEqual(self.close()[0], 3)
        out = self.show("--table")
        self.assertTrue(out.startswith("no sprint is open\n"))
        self.assertRegex(out, r"\nclosing +sprint/fourth ")
        self.assertIn(f"{claim.task}: claimed by bob until", out)
        link_program(self.bin / "gh", f"#!{sys.executable} -IS\nimport sys\nsys.exit('offline')\n")
        out = self.show("--table", code=1)
        self.assertIn("pull request unknown", out)
        self.assertIn("what it is waiting for is unknown", out)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.workq("sprint", "--table", "--json")

    def test_the_table_says_where_new_work_goes_without_a_sprint(self):
        self.config('{"target": "trunk"}')
        first, blank, _, row = self.show("--table").splitlines()
        self.assertEqual((first, blank), (self.show().splitlines()[0], ""))
        self.assertRegex(row, "^past +sprint/first ")

    def test_unreadable_versions_of_the_config_are_passed_over(self):
        self.config("{")
        self.config("[]")
        self.config('{"target": "trunk"}')
        self.assertEqual(self.past(), ["sprint/first"])

    def test_it_changes_nothing(self):
        self.three_sprints()
        self.hold("One.", target="sprint/fourth")

        def state():
            return (git(self.remote, "for-each-ref"), self.github(),
                    git(self.repo, "for-each-ref", "refs/heads"),
                    git(self.repo, "status", "--porcelain=v2", "--branch"),
                    git(self.repo, "worktree", "list"))
        before = state()
        for options in ((), ("--json",), ("--table",), ("--reverse",)):
            self.show(*options)
        self.assertEqual(state(), before)

    def test_it_shows_what_it_can_without_github(self):
        self.three_sprints()
        self.hold("One.", target="sprint/fourth")
        link_program(self.bin / "gh", f"#!{sys.executable} -IS\nimport sys\nsys.exit('offline')\n")
        out = self.show(code=1)
        self.assertIn("1 claimed", out)
        self.assertIn("sprint/third", out)
        self.assertIn("pull request unknown", out)
        self.config('{"target": null, "closing": "sprint/fourth"}')
        self.assertIn("what it is waiting for is unknown", self.show(code=1))
        data = self.show("--json", code=1)
        self.assertIn("offline", data["github_error"])
        self.assertIsNone(data["closing"]["waiting_for"])

    def test_the_options_do_not_go_with_an_action(self):
        tip = self.tip()
        for option in ("--json", "--table", "--reverse"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.workq("sprint", option, "open", "second")
        self.assertEqual(self.tip(), tip)


class NoSprintTest(SprintTest):
    def test_it_says_so_if_there_has_never_been_one(self):
        for config in (None, '{"target": "trunk"}', '{"target": null}'):
            with self.subTest(config):
                if config:
                    self.config(config)
                code, out, err = self.workq("sprint")
                self.assertEqual((code, out, err), (0, "there has never been a sprint\n", ""))
                self.assertEqual(self.workq("sprint", "--table"), (code, out, err))
                data = json.loads(self.workq("sprint", "--json")[1])
                self.assertEqual((data["open"], data["closing"], data["past"]), (None, None, []))


if __name__ == "__main__":
    unittest.main()
