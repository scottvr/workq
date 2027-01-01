"""The last job of the test workflow, which a branch can require, stands for all the others."""
import os
import re
import subprocess
import textwrap
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "tests.yml"


class AllTestsJobTest(unittest.TestCase):
    def setUp(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        jobs = re.split(r"^  (\w+):\n", text[text.index("\njobs:\n"):], flags=re.M)
        self.jobs = dict(zip(jobs[1::2], jobs[2::2]))
        self.last = self.jobs["all_tests"]

    def test_it_waits_for_every_other_job_and_is_never_skipped(self):
        needs = re.search(r"needs: \[(.*)\]", self.last).group(1).split(", ")
        self.assertEqual(sorted(needs), sorted(set(self.jobs) - {"all_tests"}))
        self.assertIn("if: ${{ always() }}", self.last)
        for job in needs:
            used = "outputs.docs_only" if job == "changes" else "result"
            self.assertIn(f"needs.{job}.{used}", self.last)

    if os.name != "nt":  # the job runs on Linux, and `bash` on Windows might be another program
        def test_it_passes_only_if_what_had_to_run_has_passed(self):
            script = textwrap.dedent(self.last[self.last.index("run: |\n") + len("run: |\n"):])
            good, skipped = "success success success", "skipped skipped skipped"
            for docs_only, code, docs, passes in [
                    ("false", good, "skipped", True),
                    ("true", skipped, "success", True),
                    ("", good, "skipped", True),  # the changed files could not be read
                    ("false", "success success failure", "skipped", False),
                    ("false", "success cancelled success", "skipped", False),
                    ("false", skipped, "skipped", False),
                    ("", skipped, "skipped", False),
                    ("true", skipped, "failure", False),
                    ("true", skipped, "skipped", False),
                    ("true", skipped, "cancelled", False)]:
                with self.subTest(docs_only=docs_only, code=code, docs=docs):
                    done = subprocess.run(
                        ["bash", "-e", "-c", script], capture_output=True,
                        env={**os.environ, "DOCS_ONLY": docs_only, "CODE": code, "DOCS": docs})
                    self.assertEqual(done.returncode == 0, passes, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
