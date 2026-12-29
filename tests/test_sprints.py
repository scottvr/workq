"""Opening and closing sprints, against a local bare repo and a stand-in for `gh`."""
import contextlib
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
from tests.repos import copy_prepared, git, link_script
from workq.claims import MAINTAINER, Queue
from workq.github import GitHubError, PullRequests, Repo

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
        link_script(self.bin / "gh", FAKE_GH)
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

    def close(self, test="true"):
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
        cases = [({"admin": False}, "admin access"),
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
        code, out, _ = self.close("echo ran > ran; false")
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
        code, again, _ = self.close("false")  # already tested, so the tests do not run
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
        code, _, err = self.close("grep -q done work && grep -q fixed fix")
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
        (self.repo / path).write_text(content)
        git(self.repo, "add", path)
        git(self.repo, "commit", "--quiet", "-m", "Merge trunk")
        with mock.patch.dict(os.environ, {"MERGING": "1"}):
            git(self.repo, "push", "--quiet", "origin", "HEAD:refs/heads/sprint/first")

    def test_failing_tests_stop_it_until_they_are_fixed(self):
        self.deliver()
        self.assert_refused(self.close("grep -q fixed work"), "tests failed with status 1")
        self.assertEqual((self.branch("sprint-close/first"), self.closing_pulls()), ("", []))
        self.assert_clean()
        self.merge("sprint/first", "work", "fixed\n")
        self.assertEqual(self.close("grep -q fixed work")[0], 0)
        self.assertEqual(len(self.closing_pulls()), 1)

    def test_a_sprint_that_changes_during_its_tests_is_not_delivered(self):
        self.deliver()
        self.assert_refused(
            self.close(f"MERGING=1 git push --quiet '{self.remote}' "
                       "$(git commit-tree -p HEAD -m Late HEAD^{tree}):refs/heads/sprint/first"),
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
        self.assert_refused(self.open("second"), "is not closed until PR")
        self.set_state(pull["number"], "MERGED")
        self.assertEqual(self.open("second")[0], 0)
        self.assertEqual(self.read_config(), {"target": "sprint/second"})

    def test_a_rejected_sprint_does_not_block_the_next(self):
        self.deliver()
        self.close()
        self.set_state(self.closing_pulls()[0]["number"], "CLOSED")
        code, _, err = self.open("second")
        self.assertEqual(code, 0)
        self.assertIn("closed without merging", err)

    def test_a_sprint_that_did_nothing_closes_without_a_pull_request(self):
        code, out, _ = self.close("false")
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
        self.config('{"target": "sprint/first", "later": [1]}')
        self.assertEqual(self.close()[0], 0)
        self.assertEqual(self.read_config(),
                         {"target": None, "later": [1], "closing": "sprint/first"})


if __name__ == "__main__":
    unittest.main()
