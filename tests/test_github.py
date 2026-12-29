import json
import subprocess
import tempfile
import unittest
from unittest import mock

from workq import github
from workq.github import GitHubError, PullRequests


class GitHubTest(unittest.TestCase):
    def pulls(self, outcome):
        """PullRequests whose `gh` gives `outcome`: its output, or an exception."""
        def run(command, **kwargs):
            if command[0] == "git":
                return subprocess.CompletedProcess(command, 0, "https://example.invalid/o/r\n", "")
            if isinstance(outcome, Exception):
                raise outcome
            return subprocess.CompletedProcess(command, 0, outcome, "")
        patch = mock.patch.object(github.subprocess, "run", side_effect=run)
        patch.start()
        self.addCleanup(patch.stop)
        return PullRequests("anywhere")

    def test_a_missing_gh_is_named(self):
        with self.assertRaisesRegex(GitHubError, "workq needs `gh`"):
            self.pulls(FileNotFoundError()).open_for("wq-0000000a")

    def test_output_that_makes_no_sense_is_not_taken_for_no_pull_requests(self):
        for output in ("", "{}x", '[{"number": 1}]'):
            with self.subTest(output), self.assertRaises(GitHubError):
                self.pulls(output).open_for("wq-0000000a")

    def test_a_list_that_may_be_cut_short_is_not_trusted(self):
        full = [{"number": number, "headRefName": "x"} for number in range(1000)]
        with self.assertRaisesRegex(GitHubError, "too many open"):
            self.pulls(json.dumps(full)).open_for("wq-0000000a")

    def test_results_leave_out_forks_and_refuse_a_list_cut_short_or_misread(self):
        pull = {"number": 1, "headRefName": "x", "state": "MERGED", "isCrossRepository": False,
                "mergedAt": "2026-01-09T12:00:00Z"}
        [result] = self.pulls(json.dumps([pull, {**pull, "isCrossRepository": True}])).results()
        self.assertEqual((result.state, result.merged_at.isoformat()),
                         ("merged", "2026-01-09T12:00:00+00:00"))
        for pulls in ([pull] * 1000, [{**pull, "mergedAt": "today"}], [{"number": 1}]):
            with self.subTest(pulls[0]), self.assertRaises(GitHubError):
                self.pulls(json.dumps(pulls)).results()

    def test_a_clone_without_the_remote_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(["git", "init", "--quiet", directory], check=True)
            with self.assertRaisesRegex(GitHubError, "git -C"):
                PullRequests(directory).open_for("wq-0000000a")


if __name__ == "__main__":
    unittest.main()
