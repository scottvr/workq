"""Moving finished tasks to COMPLETED.md, against a local bare repo and a stand-in for `gh`."""
import itertools
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.repos import clone, git, init_bare
from tests.test_sprints import Crash, SprintTest, crash
from workq.claims import Queue
from workq.github import GitHubError, PullRequests
from workq.tasks import EditRefused, add_id, check_box, cut_task, parse_tasks

ID, OTHER = "wq-0000000a", "wq-0000000b"
TAG = f"<!-- workq:{ID} -->"


class CutTaskTest(unittest.TestCase):
    def cut(self, source, task_id=ID):
        task = next(task for task in parse_tasks(source) if task.id == task_id)
        return cut_task(source, task_id, task.heading, task.text)

    def test_only_the_item_and_the_blank_lines_it_leaves_are_removed(self):
        box = f"- [x] A {TAG}"
        cases = [  # before, after
            (f"# T\n\n{box}\n\n- [ ] B\n", "# T\n\n\n- [ ] B\n"),
            (f"- [ ] B\n\n\n{box}\n\n\n- [ ] C\n", "- [ ] B\n\n\n- [ ] C\n"),
            (f"- [ ] B\n\n{box}\n", "- [ ] B\n\n"),
            (f"- [ ] B\n\n{box}", "- [ ] B\n\n"),
            (f"- [ ] B\n\n\n{box}\n\n", "- [ ] B\n\n"),
            (f"- [ ] B\n{box}", "- [ ] B"),
            (f"{box}\n\n- [ ] B\n", "\n- [ ] B\n"),
            (f"\n{box}\n\n\n- [ ] B\n", "\n- [ ] B\n"),
            (f"{box}\n- [ ] B\n", "- [ ] B\n"),
            (f"- [ ] B\n{box}\n- [ ] C\n", "- [ ] B\n- [ ] C\n"),
            (f"- [ ] B\n{box}\n\nText.\n", "- [ ] B\n\nText.\n"),
            (f"Text.\n\n{box}\n- [ ] B\n", "Text.\n\n- [ ] B\n"),
            (f"## H\n\n{box}\n\n\n## I\n", "## H\n\n\n## I\n"),
            (f"{box}\n", ""),
        ]
        for before, after in cases:
            for newline in ("\n", "\r\n", "\r"):
                with self.subTest(before, newline=newline):
                    edited, item = self.cut(before.replace("\n", newline))
                    self.assertEqual(edited, after.replace("\n", newline))
                    self.assertEqual(item, [box])

    def test_the_whole_item_comes_out_without_its_indentation(self):
        source = ("- Outer.\n\n"
                  f"  - [x] First\n    wrapped.\n\n    Second.\n\n        code\n\n    {TAG}\n\n"
                  "  - [ ] Next.\n")
        edited, item = self.cut(source)
        self.assertEqual(edited, "- Outer.\n\n\n  - [ ] Next.\n")
        self.assertEqual(item, ["- [x] First", "  wrapped.", "", "  Second.", "", "      code", "",
                                f"  {TAG}"])

    def test_steps_come_out_with_their_task(self):
        steps = "\n  - [x] One\n    wrapped.\n\n  - [x] Two."
        edited, item = self.cut(f"- [ ] B\n\n- [x] A {TAG}{steps}\n\n- [ ] C\n")
        self.assertEqual(edited, "- [ ] B\n\n\n- [ ] C\n")
        self.assertEqual("\n".join(item), f"- [x] A {TAG}{steps}")

    def test_a_gap_never_grows_past_two_blank_lines(self):
        ids = [f"wq-0000000{digit}" for digit in "abcd"]
        source = "\n\n".join(["- [ ] First.", *(f"- [x] {task} <!-- workq:{task} -->"
                                                for task in ids), "- [ ] Last.\n"])
        for order in itertools.permutations(ids):
            edited = source
            for task in order:
                edited, _ = self.cut(edited, task)
                self.assertNotIn("\n\n\n\n", edited)
            self.assertEqual(edited, "- [ ] First.\n\n\n- [ ] Last.\n")

    def test_what_cannot_be_moved_whole_is_refused(self):
        for source in (f"- 1. [x] A {TAG}\n",
                       f"- [x] A {TAG}\n\n- [x] B {TAG}\n",
                       # The rule would become the underline of a heading.
                       f"Text\n- [x] A {TAG}\n---\n\n- [ ] B\n"):
            with self.subTest(source), self.assertRaises(EditRefused):
                self.cut(source)


class MergeTest(unittest.TestCase):
    """Git merges a moved box with a result that checks the box above it or the one below."""

    ABOVE = "- [ ] Above,\n  wrapped.\n\n  Its last paragraph."
    BELOW = "- [ ] Below,\n  wrapped."
    MOVED = [f"- [x] Moved {task}. <!-- workq:{task} -->" for task in (ID, OTHER, "wq-0000000c")]

    def finished(self, source, name):
        """Return `source` as a worker's pull request leaves it after doing the task `name`."""
        for task in parse_tasks(source):
            if task.text.startswith(name):
                source = check_box(source, "wq-0000000f", task.heading, task.text)
                source = add_id(source, "wq-0000000f", task.heading, task.text)
        return source

    def merge(self, cases):
        """Return {name: {neighbor: merged text, or None if it conflicts}}, for `cases` by name.

        Each case is a file of its own, so that all of them take two merges.
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            init_bare(root / "remote")
            clone(root / "remote", root / "clone")
            repo = root / "clone"

            def commit(edit, start):
                git(repo, "checkout", "--quiet", "--detach", start)
                for name, source in cases.items():
                    (repo / name).write_text(edit(source), encoding="utf-8", newline="\n")
                git(repo, "add", ".")
                git(repo, "commit", "--quiet", "-m", "Edit")
                return git(repo, "rev-parse", "HEAD")

            base = commit(lambda source: source, "HEAD")
            moved = commit(self.move, base)
            merged = {name: {} for name in cases}
            for neighbor in ("Above", "Below"):
                commit(lambda source: self.finished(source, neighbor), base)
                subprocess.run(["git", "-C", str(repo), "merge", "--quiet", "--no-ff", "-m", "Merge",
                                moved], capture_output=True)
                conflicts = git(repo, "diff", "--name-only", "--diff-filter=U").splitlines()
                for name in cases:
                    merged[name][neighbor] = (None if name in conflicts else
                                              (repo / name).read_text(encoding="utf-8"))
                git(repo, "reset", "--quiet", "--hard")
            return merged

    def move(self, source):
        for task in reversed(parse_tasks(source)):
            if task.checked:
                source, _ = cut_task(source, task.id, task.heading, task.text)
        return source

    def test_the_neighbors_of_moved_boxes_can_be_checked(self):
        one, *_ = self.MOVED
        cases = {
            "one": [self.ABOVE, one, self.BELOW],
            "several": [self.ABOVE, *self.MOVED, self.BELOW],
            "apart": [self.ABOVE, one, "- [ ] Between.", self.MOVED[1], self.BELOW],
            "last": [self.ABOVE, *self.MOVED],
            "first": [*self.MOVED, self.BELOW],
        }
        cases = {name: "\n\n".join(boxes) + "\n" for name, boxes in cases.items()}
        cases["wide below"] = f"{self.ABOVE}\n\n{one}\n\n\n{self.BELOW}\n"
        cases["no final newline"] = f"{self.ABOVE}\n\n{one}"
        for name, merged in self.merge(cases).items():
            for neighbor, text in merged.items():
                with self.subTest(name, neighbor=neighbor):
                    self.assertEqual(text, self.finished(self.move(cases[name]), neighbor))

    def test_two_blank_lines_above_a_moved_box_are_the_exception(self):
        """Git takes the lower of two blank lines for the one that went. docs/CLAIMS.md says so."""
        source = f"{self.ABOVE}\n\n\n{self.MOVED[0]}\n\n{self.BELOW}\n"
        merged = self.merge({"wide": source})["wide"]
        self.assertEqual(merged["Above"], self.finished(self.move(source), "Above"))
        self.assertIsNone(merged["Below"])


class MovingTest(SprintTest):
    def finish(self, task, text, number, target="trunk", merged=True):
        """Give a task a record and a pull request, as if a worker had delivered it."""
        claim = self.write(self.hold(text, task=task, target=target), state="submitted", pr=number)
        self.pull(claim.branch, "MERGED" if merged else "CLOSED", number)

    def raw(self, branch, path):
        return Queue(self.repo).read_branch(branch, path)[1]

    def pulls_from(self, prefix):
        return [pull for pull in self.github()["pulls"] if pull["headRefName"].startswith(prefix)]

    def write_tasks(self, branch, source):
        self.merge(branch, "TASKS.md", source)

    def land(self, pull):
        """Merge a pull request as GitHub's squash does: one new commit on the default branch."""
        tree = git(self.remote, "rev-parse", f"{pull['headRefName']}^{{tree}}")
        git(self.repo, "fetch", "--quiet", "origin")
        commit = git(self.repo, "commit-tree", tree, "-p", self.branch("trunk"), "-m", "Squashed")
        git(self.repo, "push", "--quiet", "origin", f"{commit}:refs/heads/trunk")
        self.set_state(pull["number"], "MERGED")


LONG = (f"- [x] Long one,\n  wrapped.\n\n  Another paragraph.\n\n  - a bullet\n\n  ```\n  # code\n"
        f"  ```\n\n  The end. {TAG}")
LONG_TEXT = "Long one, wrapped. Another paragraph. - a bullet ``` # code ``` The end."


class TidyTest(MovingTest):
    def tidy(self):
        return self.workq("tidy")

    def test_finished_tasks_move_and_all_else_stays(self):
        self.push("trunk", "TASKS.md", f"# Tasks\n\nHello.\n\n## Work\n\n{LONG}\n\n- [ ] Two.\n\n"
                                       "- [x] No ID.\n\n"
                                       f"- [x] No record. <!-- workq:{OTHER} -->\n\n"
                                       "- [x] Rejected. <!-- workq:wq-0000000c -->\n")
        self.finish(ID, LONG_TEXT, 12)
        self.finish("wq-0000000c", "Rejected.", 13, merged=False)
        trunk = self.branch("trunk")
        code, out, err = self.tidy()
        self.assertEqual(code, 0, err)
        for part in ("it has no ID", f"{OTHER} has no claim record",
                     "wq-0000000c has no merged pull request"):
            self.assertIn(part, err)
        [pull] = self.pulls_from("workq-tidy/")
        self.assertIn(f"PR {pull['number']}", out)
        self.assertEqual((pull["baseRefName"], self.branch("trunk")), ("trunk", trunk))
        self.assertEqual(self.raw(pull["headRefName"], "TASKS.md"),
                         "# Tasks\n\nHello.\n\n## Work\n\n\n- [ ] Two.\n\n- [x] No ID.\n\n"
                         f"- [x] No record. <!-- workq:{OTHER} -->\n\n"
                         "- [x] Rejected. <!-- workq:wq-0000000c -->\n")
        completed = self.raw(pull["headRefName"], "COMPLETED.md")
        self.assertTrue(completed.endswith(
            f"\n\n## trunk\n\n### {ID}: PR 12, 2026-03-04, bob\n\nSection: Work\n\n{LONG}\n"),
            completed)
        [task] = parse_tasks(completed)
        self.assertEqual((task.id, task.text, task.checked), (ID, LONG_TEXT, True))
        self.assertEqual(task.heading, ["trunk", f"{ID}: PR 12, 2026-03-04, bob"])

    def test_results_in_review_beside_moved_boxes_still_merge(self):
        self.tasks("- [ ] Zero.", f"- [x] One. {TAG}", f"- [x] Two. <!-- workq:{OTHER} -->",
                   "- [ ] Three.")
        self.finish(ID, "One.", 12)
        self.finish(OTHER, "Two.", 13)
        source = self.raw("trunk", "TASKS.md")
        code, out, err = self.tidy()
        self.assertEqual(code, 0, err)
        self.assertNotIn("conflict", out)
        [pull] = self.pulls_from("workq-tidy/")
        git(self.repo, "fetch", "--quiet", "origin")
        git(self.repo, "checkout", "--quiet", "--detach", "origin/trunk")
        (self.repo / "TASKS.md").write_text(source.replace("[ ]", "[x]"), encoding="utf-8",
                                             newline="\n")
        git(self.repo, "commit", "--quiet", "-am", "Do both neighbors")
        git(self.repo, "merge", "--quiet", "--no-ff", "-m", "Merge",
            f"origin/{pull['headRefName']}")
        self.assertEqual((self.repo / "TASKS.md").read_text(encoding="utf-8"),
                         "## Work\n\n- [x] Zero.\n\n\n- [x] Three.\n")

    def test_running_it_twice(self):
        self.tasks(f"- [x] One. {TAG}", "- [ ] Two.")
        self.finish(ID, "One.", 12)
        self.assertEqual(self.tidy()[0], 0)
        code, out, _ = self.tidy()
        self.assertEqual(code, 0)
        self.assertIn("already moves", out)
        [pull] = self.pulls_from("workq-tidy/")
        self.land(pull)
        trunk = self.branch("trunk")
        code, out, _ = self.tidy()
        self.assertEqual((code, out), (0, "no finished tasks to move\n"))
        self.assertEqual((len(self.pulls_from("workq-tidy/")), self.branch("trunk")), (1, trunk))

        # A later task joins the group that ends the file.
        self.push("trunk", "TASKS.md", f"## Work\n\n- [x] Two. <!-- workq:{OTHER} -->\n")
        self.finish(OTHER, "Two.", 14)
        self.assertEqual(self.tidy()[0], 0)
        completed = self.raw(self.pulls_from("workq-tidy/")[1]["headRefName"], "COMPLETED.md")
        self.assertEqual([task.id for task in parse_tasks(completed)], [ID, OTHER])
        self.assertEqual(completed.count("## trunk\n"), 1)
        self.assertEqual(completed.count("# Completed tasks"), 1)

    def test_a_task_moved_before_is_not_moved_twice(self):
        self.tasks(f"- [x] One. {TAG}")
        self.push("trunk", "COMPLETED.md", f"## trunk\n\n### x\n\n- [x] One. {TAG}\n")
        self.finish(ID, "One.", 12)
        code, out, err = self.tidy()
        self.assertEqual((code, out), (0, "no finished tasks to move\n"))
        self.assertIn(f"already has {ID}", err)

    def test_a_task_moves_with_its_steps_as_one_entry(self):
        box = f"- [x] Out. {TAG}\n  - [x] In.\n  - [x] Last."
        self.tasks(box, "- [ ] Two.")
        self.finish(ID, "Out. - [ ] In. - [ ] Last.", 12)
        self.assertEqual(self.tidy()[0], 0)
        [pull] = self.pulls_from("workq-tidy/")
        self.assertEqual(self.raw(pull["headRefName"], "TASKS.md"), "## Work\n\n\n- [ ] Two.\n")
        completed = self.raw(pull["headRefName"], "COMPLETED.md")
        self.assertTrue(completed.endswith(f"\n\nSection: Work\n\n{box}\n"), completed)
        [task] = parse_tasks(completed)
        self.assertEqual([step.text for step in task.steps], ["In.", "Last."])
        self.assertIn(f"- {ID}: Out.\n", pull["body"])

    def test_tidy_keeps_the_end_of_tasks_line(self):
        self.push("trunk", "TASKS.md",
                  f"## Work\n\n- [x] One. {TAG}\n\n- [ ] Two.\n\n<!-- end of tasks -->\n")
        self.finish(ID, "One.", 12)
        self.assertEqual(self.tidy()[0], 0)
        [pull] = self.pulls_from("workq-tidy/")
        self.assertEqual(self.raw(pull["headRefName"], "TASKS.md"),
                         "## Work\n\n\n- [ ] Two.\n\n<!-- end of tasks -->\n")

    def test_a_task_with_an_unchecked_step_stays(self):
        self.tasks(f"- [x] Out. {TAG}\n  - [ ] In.")
        self.finish(ID, "Out. - [ ] In.", 12)
        code, out, err = self.tidy()
        self.assertEqual((code, out), (0, "no finished tasks to move\n"))
        self.assertIn("it has an unchecked step", err)

    def test_line_endings_are_kept(self):
        self.push("trunk", ".gitattributes", "* -text\n")
        source = f"## Work\r\n\r\n- [x] One. {TAG}\r\n\r\n- [ ] Two."
        git(self.repo, "config", "core.autocrlf", "false")
        self.push("trunk", "TASKS.md", source)
        self.finish(ID, "One.", 12)
        self.assertEqual(self.tidy()[0], 0)
        [pull] = self.pulls_from("workq-tidy/")
        self.assertEqual(self.raw(pull["headRefName"], "TASKS.md"),
                         "## Work\r\n\r\n\r\n- [ ] Two.")
        completed = self.raw(pull["headRefName"], "COMPLETED.md")
        self.assertEqual(completed.count("\n"), completed.count("\r\n"))

    def test_a_worker_id_that_would_break_the_file_stops_it(self):
        self.tasks(f"- [x] One. {TAG}")
        claim = self.write(self.hold("One.", task=ID, worker="# #", target=None),
                           state="submitted", pr=12)
        self.pull(claim.branch, "MERGED", 12)
        self.assert_refused(self.tidy(), "would not read the same")
        self.assertEqual(self.pulls_from("workq-tidy/"), [])

    def test_a_failure_at_any_step_is_finished_by_running_it_again(self):
        self.tasks(f"- [x] One. {TAG}")
        self.finish(ID, "One.", 12)
        for owner, name, after in [(Queue, "push_branch", False), (PullRequests, "create", False),
                                   (PullRequests, "create", True)]:
            with self.subTest(name, after=after):
                with crash(owner, name, after), self.assertRaises(Crash):
                    self.tidy()
                self.assertEqual(self.tidy()[0], 0)
                [pull] = self.pulls_from("workq-tidy/")
                self.assertEqual(git(self.remote, "rev-parse", f"{pull['headRefName']}~1"),
                                 self.branch("trunk"))
                self.github(pulls=[other for other in self.github()["pulls"] if other != pull])
                git(self.remote, "update-ref", "-d", f"refs/heads/{pull['headRefName']}")

    def test_github_failing_is_not_taken_for_an_unmerged_pull_request(self):
        self.tasks(f"- [x] One. {TAG}")
        self.finish(ID, "One.", 12)
        with mock.patch.object(PullRequests, "merge_of", side_effect=GitHubError("offline")):
            self.assert_refused(self.tidy(), "offline")

    def test_it_leaves_an_open_sprint_to_sprint_close(self):
        self.tasks(f"- [x] One. {TAG}")
        self.finish(ID, "One.", 12)
        self.open()
        self.assert_refused(self.tidy(), "sprint/first is open")
        self.push("sprint/second", "work", "x")
        self.config('{"target": null, "closing": "sprint/second"}')
        self.assert_refused(self.tidy(), "has not been delivered")
        self.config('{"target": null}')
        self.assertEqual(self.tidy()[0], 0)

    def test_the_queue_still_works_after_boxes_have_moved(self):
        self.tasks(f"- [x] One. {TAG}", "- [ ] Two.")
        self.finish(ID, "One.", 12)
        self.tidy()
        self.land(self.pulls_from("workq-tidy/")[0])
        # Even if GitHub can no longer list the merge, the file says the task is finished.
        self.github(pulls=[])
        status = json.loads(self.workq("status", "--json")[1])
        self.assertEqual([task["text"] for task in status["tasks"]], ["Two."])
        self.assertEqual((status["problems"], status["other_targets"]), ([], []))
        code, out, err = self.workq("claim", "--worker", "eve")
        self.assertEqual(code, 0, err)
        claim = json.loads(out)
        self.assertEqual(claim["text"], "Two.")
        for args in (("renew", claim["task"], "--attempt", claim["attempt"]),
                     ("release", claim["task"], "--attempt", claim["attempt"], "--reason", "x")):
            self.assertEqual(self.workq(*args)[0], 0)
        # A new box that says the same as a finished one still finds its record.
        self.push("trunk", "TASKS.md", "## Work\n\n- [ ] One.\n")
        self.assertEqual(self.workq("claim", "--worker", "eve")[0], 3)


class SprintCloseTest(MovingTest):
    opened_already = True

    def setUp(self):
        super().setUp()
        self.write_tasks("sprint/first", f"## Work\n\n- [x] One. {TAG}\n\n- [ ] Two.\n\n"
                                         "- [ ] Three.\n")
        self.finish(ID, "One.", 12, "sprint/first")

    def side(self, path):
        return self.raw("sprint-close/first", path)

    def test_the_sprints_pull_request_moves_them(self):
        code, _, err = self.close(f"git grep -q {ID} COMPLETED.md && "
                                  f"(git grep -q {ID} TASKS.md && exit 1 || exit 0)")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.side("TASKS.md"), "## Work\n\n\n- [ ] Two.\n\n- [ ] Three.\n")
        [task] = parse_tasks(self.side("COMPLETED.md"))
        self.assertEqual((task.id, task.heading[0]), (ID, "sprint/first"))
        self.assertIn(ID, self.raw("sprint/first", "TASKS.md"))
        side = self.branch("sprint-close/first")
        self.assertEqual(self.close("exit 1")[0], 0)  # nothing new, so the tests do not run
        self.assertEqual(self.branch("sprint-close/first"), side)
        self.assertEqual(len(self.pulls_from("sprint-close/")), 1)

        self.land(self.pulls_from("sprint-close/")[0])
        status = json.loads(self.workq("status", "--json")[1])
        self.assertEqual((status["problems"], status["other_targets"]), ([], []))
        self.assertEqual(self.open("second")[0], 0)
        self.assertEqual(json.loads(self.workq("claim", "--worker", "eve")[1])["target"],
                         "sprint/second")

    def test_a_box_beside_a_moved_one_can_still_change(self):
        self.close()
        first = self.branch("sprint-close/first")
        for number, (text, task) in enumerate([("Two.", OTHER), ("Three.", "wq-0000000c")], 13):
            source = self.raw("sprint/first", "TASKS.md")
            self.write_tasks("sprint/first", source.replace(
                f"- [ ] {text}", f"- [x] {text} <!-- workq:{task} -->"))
            self.finish(task, text, number, "sprint/first")
            code, _, err = self.close()
            self.assertEqual(code, 0, err)
        self.assertEqual(self.side("TASKS.md"), "## Work\n\n")
        self.assertEqual([task.text for task in parse_tasks(self.side("COMPLETED.md"))],
                         ["One.", "Two.", "Three."])
        self.assertEqual(len(self.pulls_from("sprint-close/")), 1)
        for commit in (first, self.branch("sprint/first")):  # it only ever moved forward
            git(self.remote, "merge-base", "--is-ancestor", commit, "sprint-close/first")

    def test_a_commit_added_to_the_pull_request_is_kept(self):
        self.close()
        self.push("sprint-close/first", "extra", "by hand")
        self.push("trunk", "fix", "fixed")
        self.assertEqual(self.close()[0], 0)
        self.assertEqual((self.side("extra"), self.side("fix")), ("by hand", "fixed"))
        self.assertEqual(len(parse_tasks(self.side("COMPLETED.md"))), 1)

    def test_a_box_without_an_id_stays_and_is_reported(self):
        self.write_tasks("sprint/first", "## Work\n\n- [x] By hand.\n")
        code, _, err = self.close()
        self.assertEqual(code, 0)
        self.assertIn("line 3 of TASKS.md is checked but stays there: it has no ID", err)
        self.assertEqual(self.branch("sprint-close/first"), self.branch("sprint/first"))


if __name__ == "__main__":
    unittest.main()
