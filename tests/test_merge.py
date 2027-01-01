"""`workq merge`, against a local bare repo and a stand-in for `gh`."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

from tests import test_check_wait, test_submitting
from tests.repos import commit_file, git, link_program

PASSING_CHECK = {
    "__typename": "CheckRun", "name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS",
    "startedAt": "2999-01-01T00:00:00Z", "completedAt": "2999-01-01T00:00:00Z",
}
OLD_CHECK = {
    "__typename": "CheckRun", "name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS",
    "startedAt": "1999-01-01T00:00:00Z", "completedAt": "1999-01-01T00:00:00Z",
}

MERGE_GH = f"""#!{sys.executable} -IS
import json, pathlib, subprocess, sys
here = pathlib.Path(__file__).parent
state_path = here / "gh.json"
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
pulls = json.loads(state_path.read_text())

def save():
    state_path.write_text(json.dumps(pulls))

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
    fields = opts["--json"].split(",")
    rows = [{{name: pull.get(name) for name in fields}}
            for pull in pulls if pull["headRefName"] == opts.get("--head")]
    print(json.dumps(rows))
elif args[:2] == ["pr", "create"]:
    opts = options(2)
    head = opts["--head"]
    if any(pull["headRefName"] == head and pull["state"] == "OPEN" for pull in pulls):
        sys.exit("a pull request for this branch already exists")
    subprocess.run(["git", "-C", opts["--repo"], "rev-parse", "--quiet", "--verify",
                    "refs/heads/" + head], check=True, stdout=subprocess.DEVNULL)
    number = max((pull["number"] for pull in pulls), default=0) + 1
    pulls.append({{"number": number, "state": "OPEN", "headRefName": head,
                  "baseRefName": opts["--base"], "title": opts["--title"],
                  "body": sys.stdin.read(), "isCrossRepository": False,
                  "comments": [], "statusCheckRollup": [], "headRefOid": ""}})
    save()
    print(f"https://example.invalid/o/r/pull/{{number}}")
elif args[:2] == ["pr", "view"]:
    number = int(args[2])
    fields = args[args.index("--json") + 1]
    pull = next((pull for pull in pulls if pull["number"] == number), None)
    if pull is None:
        sys.exit("Could not resolve to a PullRequest")
    if fields == "statusCheckRollup":
        print(json.dumps({{"statusCheckRollup": pull.get("statusCheckRollup", [])}}))
    else:
        data = {{}}
        for name in fields.split(","):
            if name not in pull:
                sys.exit("missing field " + name)
            data[name] = pull[name]
        print(json.dumps(data))
elif args[:2] == ["pr", "merge"]:
    number = int(args[2])
    opts = options(2)
    pull = next((pull for pull in pulls if pull["number"] == number), None)
    if pull is None:
        sys.exit("Could not resolve to a PullRequest")
    if ("--squash" in args) == ("--merge" in args):
        sys.exit("expected exactly one of --squash and --merge")
    if opts.get("--match-head-commit") != pull.get("headRefOid"):
        sys.exit("Head branch was modified. Review and try the merge again.")
    if pull["state"] != "OPEN":
        sys.exit("Pull request is not open")
    if "--merge" in args:
        def run(*command):
            subprocess.run(["git", *command], check=True, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        work = str(here / "merge-clone")
        run("clone", "--quiet", "--branch", pull["baseRefName"], opts["--repo"], work)
        run("-C", work, "-c", "user.name=gh", "-c", "user.email=gh@example.invalid",
            "-c", "commit.gpgsign=false", "merge", "--quiet", "--no-ff", "--no-edit",
            pull["headRefOid"])
        run("-C", work, "push", "--quiet", "origin", pull["baseRefName"])
    pull["state"] = "MERGED"
    save()
elif args[:2] == ["repo", "view"]:
    print(json.dumps({{"mergeCommitAllowed": not (here / "no-merge-commits").exists()}}))
else:
    sys.exit("unexpected: " + repr(args))
"""


class MergeTest(test_submitting.SubmittingTest):
    OPTIONS = ()  # given to every `workq merge`
    METHOD = "--squash"  # what `gh pr merge` must then be told

    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", MERGE_GH)

    def save_pulls(self, pulls):
        (self.bin / "gh.json").write_text(json.dumps(pulls))

    def ready(self, *, checks=None, target="trunk", before_submit=None):
        """Make a submitted pull request ready to merge, with passing checks by default."""
        self.claim = self.start(target=target)
        if before_submit is not None:
            before_submit()
        code, out, err = self.submit()
        self.assertEqual(code, 0, err)
        return self.finish_pull(checks)

    def finish_pull(self, checks=None):
        pulls = self.on_github()
        pull = pulls[0]
        pull["headRefOid"] = git(self.remote, "rev-parse", self.claim.branch)
        pull["comments"] = []
        pull["isCrossRepository"] = False
        pull["statusCheckRollup"] = list(
            [PASSING_CHECK] if checks is None else checks)
        self.save_pulls(pulls)
        return pull

    def push_head(self, pull):
        git(self.repo, "push", "--quiet", "origin", f"HEAD:{self.claim.branch}")
        pull["headRefOid"] = git(self.remote, "rev-parse", self.claim.branch)
        self.save_pulls([pull])
        return pull["headRefOid"]

    def merge(self, number, commit, *options):
        return self.workq("merge", str(number), "--commit", commit, *self.OPTIONS, *options)

    def assert_refused(self, number, commit, part, *options):
        before = self.on_github()
        code, out, err = self.merge(number, commit, *options)
        self.assertEqual((code, out), (1, ""))
        self.assertIn(part, err)
        self.assertEqual(self.on_github(), before)
        self.assertFalse(any(call[:2] == ["pr", "merge"] for call in self.gh_calls()))
        return err

    def test_merges_the_exact_commit_after_passing_checks(self):
        pull = self.ready()
        commit = pull["headRefOid"]
        code, out, err = self.merge(1, commit)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Merged PR 1 into trunk", out)
        self.assertEqual(self.on_github()[0]["state"], "MERGED")
        merge_call = next(call for call in self.gh_calls() if call[:2] == ["pr", "merge"])
        self.assertIn(self.METHOD, merge_call)
        self.assertEqual(merge_call[merge_call.index("--match-head-commit") + 1], commit)

    def test_a_wrong_commit_is_refused(self):
        pull = self.ready()
        self.assert_refused(1, "0" * 40, "head is")
        self.assertEqual(self.on_github()[0]["state"], "OPEN")

    def test_a_failed_check_is_refused(self):
        self.ready(checks=[{**PASSING_CHECK, "conclusion": "FAILURE"}])
        self.assert_refused(1, self.on_github()[0]["headRefOid"], "failed check")

    def test_a_pending_check_is_refused(self):
        self.ready(checks=[{**PASSING_CHECK, "status": "IN_PROGRESS", "conclusion": None}])
        self.assert_refused(1, self.on_github()[0]["headRefOid"], "pending check")

    def waiting(self, then):
        """A pull request with a running check. `then` changes it while `merge --wait` sleeps."""
        pull = self.ready(checks=[{**PASSING_CHECK, "status": "IN_PROGRESS", "conclusion": None}])
        pull["mergeable"] = "MERGEABLE"
        self.save_pulls([pull])

        def change():
            if self.on_github()[0]["state"] == "OPEN":
                self.save_pulls([{**pull, **then}])
        return pull, test_check_wait.Clock(change)

    def test_wait_merges_once_the_checks_are_done(self):
        pull, clock = self.waiting({"statusCheckRollup": [PASSING_CHECK]})
        with clock.running():
            code, out, err = self.merge(1, pull["headRefOid"], "--wait")
        self.assertEqual(code, 0, err)
        self.assertIn("waiting for PR 1: tests is IN_PROGRESS", err)
        self.assertIn("Merged PR 1 into trunk", out)
        self.assertEqual(self.on_github()[0]["state"], "MERGED")

    def test_wait_stops_at_a_failed_check(self):
        pull, clock = self.waiting(
            {"statusCheckRollup": [{**PASSING_CHECK, "conclusion": "FAILURE"}]})
        with clock.running():
            code, out, err = self.merge(1, pull["headRefOid"], "--wait")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("failed check", err)
        self.assertEqual(self.on_github()[0]["state"], "OPEN")

    def test_wait_ends_after_the_timeout(self):
        pull, clock = self.waiting({})
        with clock.running():
            code, _, err = self.merge(1, pull["headRefOid"], "--wait", "--timeout", "2")
        self.assertEqual(code, 1)
        self.assertIn("after 2 minute(s)", err)
        self.assertEqual(clock.now, 120)
        self.assertEqual(self.on_github()[0]["state"], "OPEN")

    def test_wait_does_not_wait_for_a_pull_request_without_a_claim(self):
        self.ready()
        with test_check_wait.Clock().running():
            self.assert_refused(99, self.on_github()[0]["headRefOid"], "no claim record", "--wait")

    def test_a_timeout_needs_wait(self):
        self.ready()
        self.assert_refused(1, self.on_github()[0]["headRefOid"], "--timeout needs --wait",
                            "--timeout", "2")

    def test_skipped_checks_count_as_passed(self):
        self.ready(checks=[{**PASSING_CHECK, "conclusion": "SKIPPED"}])
        code, _, err = self.merge(1, self.on_github()[0]["headRefOid"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.on_github()[0]["state"], "MERGED")

    def test_a_repo_without_checks_is_told_so_not_refused(self):
        self.ready(checks=[])
        code, out, err = self.merge(1, self.on_github()[0]["headRefOid"])
        self.assertEqual(code, 0)
        self.assertIn("no checks", err)
        self.assertEqual(self.on_github()[0]["state"], "MERGED")

    def test_a_conflict_with_the_target_is_refused(self):
        self.ready()
        self.push("trunk", "parser.py", "other\n")
        err = self.assert_refused(1, self.on_github()[0]["headRefOid"], "conflicts with trunk")
        self.assertIn("parser.py", err)

    def test_no_claim_record_names_the_pull_request(self):
        self.ready()
        self.assert_refused(99, self.on_github()[0]["headRefOid"], "no claim record names PR 99")

    def test_changes_to_another_task_are_refused(self):
        def change_other():
            path = self.repo / "TASKS.md"
            path.write_text(path.read_text().replace(
                "- [ ] Another task.", "- [ ] Changed another task."), newline="\n")
            git(self.repo, "add", "TASKS.md")
            git(self.repo, "commit", "--quiet", "-m", "Change another task")
        self.ready(before_submit=change_other)
        self.assert_refused(1, self.on_github()[0]["headRefOid"], "TASKS.md changes")

    def test_changes_to_the_own_task_text_are_refused(self):
        pull = self.ready()
        path = self.repo / "TASKS.md"
        path.write_text(path.read_text().replace(
            test_submitting.TEXT, test_submitting.TEXT + " Extra."), newline="\n")
        git(self.repo, "add", "TASKS.md")
        git(self.repo, "commit", "--quiet", "-m", "Change the task text")
        git(self.repo, "push", "--quiet", "origin", f"HEAD:{self.claim.branch}")
        pull["headRefOid"] = git(self.remote, "rev-parse", self.claim.branch)
        self.save_pulls([pull])
        self.assert_refused(1, pull["headRefOid"], "TASKS.md changes")

    def test_target_moved_since_checks_needs_a_passing_test(self):
        self.ready(checks=[OLD_CHECK])
        commit = self.on_github()[0]["headRefOid"]
        self.assert_refused(1, commit, "moved since the checks ran")
        code, _, err = self.merge(1, commit, "--test", "git grep -q work parser.py")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.on_github()[0]["state"], "MERGED")

    def test_a_failing_test_is_refused(self):
        self.ready(checks=[OLD_CHECK])
        self.assert_refused(1, self.on_github()[0]["headRefOid"], "test command failed",
                            "--test", "exit 1")

    def test_target_moving_during_the_test_is_refused(self):
        self.ready(checks=[OLD_CHECK])
        before = self.on_github()[0]["headRefOid"]
        alt = self.push("alt-target", "late.txt", "late\n")
        script = self.root / "move_target.py"
        script.write_text(
            "import subprocess, sys\n"
            "subprocess.run(['git', '-C', sys.argv[1], 'update-ref', "
            "'refs/heads/trunk', sys.argv[2]], check=True)\n",
            newline="\n")
        command = f'"{sys.executable}" "{script}" "{self.remote}" "{alt}"'
        self.assert_refused(1, before, "target trunk moved during the run", "--test", command)

    def test_head_moving_during_the_test_is_refused(self):
        self.ready(checks=[OLD_CHECK])
        commit = self.on_github()[0]["headRefOid"]
        alt = self.push("alt-head", "late.txt", "late\n")
        script = self.root / "move_head.py"
        script.write_text(
            "import subprocess, sys\n"
            "subprocess.run(['git', '-C', sys.argv[1], 'update-ref', sys.argv[2], sys.argv[3]], "
            "check=True)\n",
            newline="\n")
        command = (f'"{sys.executable}" "{script}" "{self.remote}" '
                   f'"refs/heads/{self.claim.branch}" "{alt}"')
        self.assert_refused(1, commit, "head moved during the run", "--test", command)


    def test_a_pull_request_branch_must_match_the_claim(self):
        pull = self.ready()
        self.save_pulls([{**pull, "headRefName": "another-branch"}])
        self.assert_refused(1, pull["headRefOid"], "not the claim's branch")

    def test_a_pull_request_target_must_match_the_claim(self):
        pull = self.ready()
        self.save_pulls([{**pull, "baseRefName": "another-target"}])
        self.assert_refused(1, pull["headRefOid"], "not the claim's target")

    def test_a_fork_pull_request_is_refused(self):
        pull = self.ready()
        self.save_pulls([{**pull, "isCrossRepository": True}])
        self.assert_refused(1, pull["headRefOid"], "from a fork")

    def test_unknown_target_movement_needs_a_test(self):
        pull = self.ready(checks=[{
            "__typename": "CheckRun", "name": "tests", "status": "COMPLETED",
            "conclusion": "SUCCESS",
        }])
        commit = pull["headRefOid"]
        self.assert_refused(1, commit, "cannot tell whether target")
        code, _, err = self.merge(1, commit, "--test", "git grep -q work parser.py")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.on_github()[0]["state"], "MERGED")

    def test_an_unchecked_task_box_is_refused(self):
        pull = self.ready()
        path = self.repo / "TASKS.md"
        old = f"- [x] {test_submitting.TEXT} <!-- workq:{self.claim.task} -->"
        new = f"- [ ] {test_submitting.TEXT} <!-- workq:{self.claim.task} -->"
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), newline="\n")
        git(self.repo, "add", "TASKS.md")
        git(self.repo, "commit", "--quiet", "-m", "Leave the box open")
        commit = self.push_head(pull)
        err = self.assert_refused(1, commit, "unchecked")
        self.assertIn("line 3", err)

    def test_an_unchecked_step_is_refused(self):
        self.claim = self.start(
            text="Parse files. - [ ] Read it.",
            box="- [ ] Parse files. <!-- workq:wq-0000000a -->\n  - [ ] Read it.")
        path = self.repo / "TASKS.md"
        path.write_text(path.read_text().replace("- [ ] Read it.", "- [x] Read it."),
                        newline="\n")
        git(self.repo, "add", "TASKS.md")
        git(self.repo, "commit", "--quiet", "-m", "Check the step")
        code, _, err = self.submit()
        self.assertEqual(code, 0, err)
        pull = self.finish_pull()
        path.write_text(path.read_text().replace("- [x] Read it.", "- [ ] Read it."),
                        newline="\n")
        git(self.repo, "add", "TASKS.md")
        git(self.repo, "commit", "--quiet", "-m", "Leave the step open")
        commit = self.push_head(pull)
        err = self.assert_refused(1, commit, "unchecked")
        self.assertIn("line 4", err)
        self.assertIn("Read it.", err)

    def test_help_says_that_test_runs_the_pull_request(self):
        result = subprocess.run(
            [sys.executable, "-m", "workq", "merge", "--help"],
            cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        help_text = " ".join(result.stdout.split())
        self.assertIn("runs the pull request's code on this machine", help_text)


class MergeCommitTest(MergeTest):
    """Every test above again with --merge-commit, so that each refusal still applies with it."""

    OPTIONS = ("--merge-commit",)
    METHOD = "--merge"

    def test_a_repo_without_merge_commits_is_refused(self):
        pull = self.ready()
        (self.bin / "no-merge-commits").touch()
        self.assert_refused(1, pull["headRefOid"], "does not allow merge commits")

    def test_a_task_merged_this_way_counts_as_finished(self):
        pull = self.ready()
        code, _, err = self.merge(1, pull["headRefOid"])
        self.assertEqual((code, err), (0, ""))
        parents = git(self.remote, "rev-list", "--parents", "-n", "1", "trunk").split()
        self.assertIn(pull["headRefOid"], parents[2:])
        code, out, err = self.workq("status")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn(self.claim.task, out)
        code, out, err = self.workq("show")
        self.assertEqual(code, 0, err)
        self.assertIn(self.claim.task, out)


if __name__ == "__main__":
    unittest.main()
