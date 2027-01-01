"""`workq show`, against a local bare repo and a stand-in for `gh`."""
import json
import os
import sys
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import test_choosing
from tests.repos import git, link_program
from tests.test_choosing import BASE
from workq.claims import MAINTAINER
from workq.github import PullRequests
from workq.showing import list_finished, show_task
from workq.table import display_width

ID = "wq-0000000a"

# Answers `gh pr list` from gh.json beside it, with the fields asked for, and logs its arguments.
# With no gh.json it is logged out.
FAKE_GH = f"""#!{sys.executable} -IS
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "gh.log", "a") as log:
    log.write(json.dumps(args) + "\\n")
if not (here / "gh.json").exists():
    sys.exit("To get started with GitHub CLI, please run: gh auth login")
assert args[:2] == ["pr", "list"], args
options = dict(zip(args[2::2], args[3::2]))
pulls = [pull for pull in json.loads((here / "gh.json").read_text())
         if options["--state"] in ("all", pull["state"].lower())]
print(json.dumps([{{name: pull[name] for name in options["--json"].split(",")}}
                  for pull in pulls]))
"""


class ShowingTest(test_choosing.ChoosingTest):
    def setUp(self):
        super().setUp()
        link_program(self.bin / "gh", FAKE_GH)

    def pulls(self, *pulls):
        """Set the pull requests on GitHub, each as (number, branch, state), and the day in January
        2026 when it was merged if it was."""
        (self.bin / "gh.json").write_text(json.dumps([
            {"number": number, "headRefName": branch, "state": state.upper(),
             "mergedAt": f"2026-01-{day[0]:02}T12:00:00Z" if day else None,
             "isCrossRepository": False} for number, branch, state, *day in pulls]))

    def submit(self, text, pr, **options):
        claim = self.hold(text, **options)
        return self.write(claim, state="submitted", pr=pr)

    def listed(self):
        return list_finished(self.queue, PullRequests(self.repo)).tasks

    def show(self, task):
        return show_task(self.queue, PullRequests(self.repo), task)

    def facts(self):
        return [(task.id, task.pr, task.worker, task.merged_at and task.merged_at.day)
                for task in self.listed()]


class ListTest(ShowingTest):
    def test_finished_tasks_are_listed_latest_first(self):
        one, two = self.submit("One.", 1), self.submit("Two.", 2)
        self.hold("Running.")
        self.pulls((1, one.branch, "merged", 9), (2, two.branch, "merged", 8))
        self.tasks("- [ ] Running.", f"- [x] Two. <!-- workq:{two.task} -->",
                   f"- [x] One. <!-- workq:{one.task} -->", "- [x] By hand.")
        self.assertEqual(self.facts(), [(one.task, 1, "bob", 9), (two.task, 2, "bob", 8),
                                        (None, None, None, None)])
        self.assertEqual(len(self.gh_calls()), 1)
        code, out, err = self.workq("show")
        self.assertEqual((code, err), (0, ""))
        first, _, last = out.splitlines()
        for part in ("2026-01-09", "PR 1 ", one.task, "bob", "One."):
            self.assertIn(part, first)
        for part in ("no date", "PR unknown", "no ID", "worker unknown", "By hand."):
            self.assertIn(part, last)

    def test_finished_tasks_are_listed_in_either_order(self):
        claims = [self.submit(f"Task {number}.", number) for number in (1, 2, 3)]
        self.pulls(*((claim.pr, claim.branch, "merged", day)
                     for claim, day in zip(claims, (8, 9, 7))))
        self.tasks("- [x] By hand.", "- [x] Also by hand.",
                   *(f"- [x] {claim.text} <!-- workq:{claim.task} -->" for claim in claims))
        undated = ["By hand.", "Also by hand."]
        for options, dated in (((), ["Task 2.", "Task 1.", "Task 3."]),
                               (("--reverse",), ["Task 3.", "Task 1.", "Task 2."])):
            with self.subTest(options):
                code, out, err = self.workq("show", *options)
                self.assertEqual((code, err), (0, ""))
                self.assertEqual([line.split("  ")[-1] for line in out.splitlines()],
                                 dated + undated)
                data = json.loads(self.workq("show", "--json", *options)[1])
                self.assertEqual([task["text"] for task in data["tasks"]], dated + undated)

    def test_an_untagged_checked_box_is_found_by_its_record(self):
        claim = self.submit("One.", 1)
        self.pulls((1, claim.branch, "merged", 9))
        self.tasks("- [x] One.")
        self.assertEqual(self.facts(), [(claim.task, 1, "bob", 9)])

    def test_completed_tasks_are_listed_once(self):
        moved, both = self.submit("Moved.", 1), self.submit("Both.", 2)
        self.pulls((1, moved.branch, "merged", 8), (2, both.branch, "merged", 9))
        box = f"- [x] Both. <!-- workq:{both.task} -->"
        self.tasks(box)
        self.push("trunk", "COMPLETED.md", "# Completed tasks\n\n## trunk\n\n### An entry\n\n"
                  f"- [x] Moved. <!-- workq:{moved.task} -->\n\n### Another\n\n{box}\n")
        both_found, moved_found = self.listed()
        self.assertEqual((both_found.id, both_found.box.file), (both.task, "TASKS.md"))
        self.assertEqual((moved_found.id, moved_found.box.file), (moved.task, "COMPLETED.md"))
        self.assertEqual((moved_found.pr, moved_found.worker), (1, "bob"))
        # The headings above it in COMPLETED.md are not the ones it was under in TASKS.md.
        self.assertEqual(moved_found.heading, ["Work"])
        self.assertEqual(self.show(moved.task).to_data()["heading"], ["Work"])
        self.assertIn("section: Work\n", self.workq("show", moved.task)[1])

    def test_a_task_with_steps(self):
        claim = self.submit("One. - [ ] First. - [ ] Second. More.", 1)
        self.pulls((1, claim.branch, "merged", 9))
        self.tasks(f"- [x] One. <!-- workq:{claim.task} -->\n  - [x] First.\n  - [x] Second.\n\n"
                   "  More.")
        self.assertEqual(self.facts(), [(claim.task, 1, "bob", 9)])
        self.assertTrue(self.workq("show")[1].endswith("  One.\n"))
        self.assertIn("\n\nOne. More.\n\nsteps:\n  [x] First.\n  [x] Second.\n\nattempts:",
                      self.workq("show", claim.task)[1])
        self.assertEqual(self.show(claim.task).to_data()["steps"],
                         [{"text": "First.", "checked": True},
                          {"text": "Second.", "checked": True}])

    def test_a_removed_box_counts_only_if_its_result_was_merged(self):
        merged, closed = self.submit("Merged.", 1), self.submit("Closed.", 2)
        self.pulls((1, merged.branch, "merged", 9), (2, closed.branch, "closed"))
        self.tasks("- [ ] Other.")
        [found] = self.listed()
        self.assertEqual((found.id, found.text, found.heading, found.box),
                         (merged.task, "Merged.", ["Work"], None))

    def test_an_unchecked_box_is_not_finished_even_if_its_result_was_merged(self):
        claim = self.submit("One.", 1)
        self.pulls((1, claim.branch, "merged", 9))
        self.tasks("- [ ] One.")
        self.assertEqual(self.listed(), [])
        self.assertIn("no finished tasks", self.workq("show")[1])

    def test_tasks_finished_in_a_sprint_are_listed(self):
        claim = self.submit("One.", 1, target="sprint/first")
        self.pulls((1, claim.branch, "merged", 9))
        self.tasks("- [ ] One.")
        self.tasks(f"- [x] One. <!-- workq:{claim.task} -->", branch="sprint/first")
        for config in ({"target": "sprint/first"}, {"target": None, "closing": "sprint/first"}):
            with self.subTest(config):
                self.config(json.dumps(config))
                [found] = self.listed()
                self.assertEqual((found.id, found.box.branch), (claim.task, "sprint/first"))
                self.assertEqual(self.show(claim.task).state, "finished")

    def test_the_worker_is_the_one_whose_result_was_merged(self):
        """An earlier attempt's pull request can be merged after the task was taken over."""
        self.tasks("- [ ] One.")
        first = self.hold("One.", expired=True)
        self.queue.claim(self.queue.load(), ["Work"], "One.", BASE, "carol", take_expired=True)
        self.tasks(f"- [x] One. <!-- workq:{first.task} -->")
        self.pulls((1, first.branch, "merged", 9))
        self.assertEqual(self.facts(), [(first.task, 1, "bob", 9)])

    def test_without_github_the_rest_is_shown(self):
        claim = self.submit("One.", 1)
        self.tasks(f"- [x] One. <!-- workq:{claim.task} -->")
        (self.bin / "gh.json").unlink()
        code, out, err = self.workq("show", "--json")
        self.assertEqual(code, 1)
        self.assertIn("gh auth login", err)
        data = json.loads(out)
        self.assertIn("gh auth login", data["github_error"])
        [task] = data["tasks"]
        self.assertEqual((task["pr"], task["worker"], task["merged_at"]), (1, "bob", None))
        code, out, _ = self.workq("show")
        self.assertEqual(code, 1)
        for part in ("no date", "PR 1", "bob", "One."):
            self.assertIn(part, out)
        code, out, _ = self.workq("show", claim.task)
        self.assertEqual(code, 1)
        self.assertIn("PR 1, no date   , bob", out)
        code, out, _ = self.workq("show", claim.task, "--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual((data["pr"], data["worker"], data["merged_at"]), (1, "bob", None))

    def test_completed_facts_are_used_when_github_fails(self):
        claim = self.submit("One.", 1)
        self.tasks("- [ ] Other.")
        self.push("trunk", "COMPLETED.md",
                  "# Completed tasks\n\n## trunk\n\n"
                  f"### {claim.task}: PR 7, 2026-01-09, alice,ops\n\n"
                  f"Section: Work\n\n- [x] One. <!-- workq:{claim.task} -->\n")
        (self.bin / "gh.json").unlink()
        code, out, err = self.workq("show")
        self.assertEqual(code, 1)
        self.assertIn("pull requests were not all checked", err)
        for part in ("PR 7", "2026-01-09", "alice,ops", "One."):
            self.assertIn(part, out)
        code, out, err = self.workq("show", "--json")
        self.assertEqual(code, 1)
        self.assertIn("gh auth login", json.loads(out)["github_error"])
        [task] = json.loads(out)["tasks"]
        self.assertEqual((task["pr"], task["worker"], task["merged_at"]),
                         (7, "alice,ops", "2026-01-09T00:00:00Z"))
        code, out, _ = self.workq("show", claim.task)
        self.assertEqual(code, 1)
        self.assertIn("PR 7, 2026-01-09, alice,ops", out)
        code, out, _ = self.workq("show", claim.task, "--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual((data["pr"], data["worker"], data["merged_at"]),
                         (7, "alice,ops", "2026-01-09T00:00:00Z"))

    def test_github_facts_win_when_github_answers(self):
        claim = self.submit("One.", 1)
        self.pulls((1, claim.branch, "merged", 9))
        self.tasks("- [ ] Other.")
        self.push("trunk", "COMPLETED.md",
                  "# Completed tasks\n\n## trunk\n\n"
                  f"### {claim.task}: PR 7, 2026-01-01, alice\n\n"
                  f"Section: Work\n\n- [x] One. <!-- workq:{claim.task} -->\n")
        [task] = self.listed()
        self.assertEqual((task.pr, task.worker, task.merged_at.day), (1, "bob", 9))
        done = self.show(claim.task).finished
        self.assertEqual((done.pr, done.worker, done.merged_at.day), (1, "bob", 9))


class ShowTest(ShowingTest):
    def test_a_change_to_a_submitted_record_keeps_the_time_it_was_submitted(self):
        @contextmanager
        def at(hour):
            """Set the clock for the commits of these tests and for those of the queue."""
            now = datetime(2026, 1, 5, hour, tzinfo=timezone.utc)
            with (mock.patch("time.time", return_value=now.timestamp()),
                  mock.patch.dict(os.environ, GIT_COMMITTER_DATE=now.isoformat())):
                yield

        self.tasks("- [ ] One.")
        with at(9):
            claim = self.hold("One.")
        with at(10):
            self.queue.renew(claim.task, claim.attempt,
                             now=datetime.now(timezone.utc) + timedelta(minutes=5))
        [attempt] = self.show(claim.task).attempts
        self.assertEqual((attempt.claimed_at.hour, attempt.changed_at.hour), (9, 10))
        with at(11):
            claim = self.queue.submit(claim.task, claim.attempt, 1)
        with at(12):
            self.write(claim, worker_version="0.0.1+unknown", version_attempt=claim.attempt)
        [attempt] = self.show(claim.task).attempts
        self.assertEqual((attempt.claimed_at.hour, attempt.changed_at.hour), (9, 11))
        self.assertEqual(attempt.claim.worker_version, "0.0.1+unknown")
        with at(13):
            self.queue.release(claim.task, MAINTAINER, "Not this way.")
        [attempt] = self.show(claim.task).attempts
        self.assertEqual(attempt.changed_at.hour, 13)

    def test_every_attempt_is_shown(self):
        self.tasks("- [ ] One.")
        first = self.hold("One.", expired=True)
        second = self.queue.claim(self.queue.load(), ["Work"], "One.", BASE, "carol",
                                  take_expired=True)
        self.queue.submit(second.task, second.attempt, 5)
        self.queue.release(second.task, MAINTAINER, "Not this way.")
        third = self.submit("One.", 6, task=first.task)
        self.pulls((5, second.branch, "closed"), (6, third.branch, "merged", 9))
        self.tasks(f"- [x] One. <!-- workq:{first.task} -->")
        details = self.show(first.task)
        self.assertEqual((details.state, details.finished.pr, details.finished.worker),
                         ("finished", 6, "bob"))
        self.assertEqual(
            [(attempt.id, attempt.claim.worker, attempt.claim.state, attempt.replaced,
              attempt.claim.reason, attempt.pull and attempt.pull.state)
             for attempt in details.attempts],
            [(first.attempt, "bob", "claimed", True, None, None),
             (second.attempt, "carol", "released", False, "Not this way.", "closed"),
             (third.attempt, "bob", "submitted", False, None, "merged")])
        code, out, err = self.workq("show", first.task)
        self.assertEqual((code, err), (0, ""))
        for part in ("PR 6, 2026-01-09, bob", "box: TASKS.md line 3 on trunk", "section: Work",
                     "replaced by another attempt", "reason: Not this way.", "PR 5: closed",
                     "PR 6: merged 2026-01-09"):
            self.assertIn(part, out)

    def test_attempts_are_shown_in_either_order(self):
        """One known only from its pull request has no date, so it stays at the end."""
        self.tasks("- [ ] One.")
        first = self.hold("One.", expired=True)
        second = self.queue.claim(self.queue.load(), ["Work"], "One.", BASE, "carol",
                                  take_expired=True)
        self.pulls((4, f"workq/{first.task}/at-unrecorded", "closed"))
        for options, dated in (((), [first.attempt, second.attempt]),
                               (("--reverse",), [second.attempt, first.attempt])):
            with self.subTest(options):
                code, out, err = self.workq("show", first.task, *options)
                self.assertEqual((code, err), (0, ""))
                self.assertEqual([line.split()[0] for line in out.splitlines()
                                  if line.startswith("  at-")],
                                 dated + ["at-unrecorded"])
                data = json.loads(self.workq("show", first.task, "--json", *options)[1])
                self.assertEqual([attempt["attempt"] for attempt in data["attempts"]],
                                 dated + ["at-unrecorded"])

    def test_an_unfinished_task_has_the_state_that_status_gives_it(self):
        self.tasks("- [ ] Running.", f"- [ ] Free. <!-- workq:{ID} -->", "- [ ] Paused.")
        running, paused = self.hold("Running."), self.hold("Paused.")
        self.queue.pause(paused.task, paused.attempt, "Out of budget.")
        self.assertEqual(self.show(ID).state, "available")
        self.assertIn("no attempts", self.workq("show", ID)[1])
        details = self.show(running.task)
        self.assertEqual((details.state, details.finished), ("claimed", None))
        self.assertIn("lease ends", self.workq("show", running.task)[1])
        details = self.show(paused.task)
        self.assertEqual(details.state, "paused")
        self.assertIn("Out of budget.", details.reason)

    def test_the_whole_text_is_shown(self):
        text = "Long. " + "word " * 60 + "end."
        self.tasks(f"- [ ] {text}\n\n  Second paragraph. <!-- workq:{ID} -->")
        self.assertIn(f"\n{text} Second paragraph.\n", self.workq("show", ID)[1])

    def test_a_task_without_a_box_is_shown_from_its_record(self):
        merged, running = self.submit("Merged.", 1), self.hold("Running.")
        free = self.hold("Free.")
        self.queue.release(free.task, free.attempt, "Not now.")
        self.pulls((1, merged.branch, "merged", 9))
        self.tasks("- [ ] Other.")
        details = self.show(merged.task)
        self.assertEqual((details.state, details.text, details.box), ("finished", "Merged.", None))
        self.assertIn("box: none", self.workq("show", merged.task)[1])
        details = self.show(running.task)
        self.assertEqual(details.state, "claimed")
        self.assertIn("no box matches", details.reason)
        details = self.show(free.task)
        self.assertEqual(details.state, "released")
        self.assertIn("Not now.", details.reason)

    def test_a_deleted_record_and_one_that_was_broken_leave_the_rest_of_the_history(self):
        self.tasks("- [ ] Other.")
        claim = self.submit("One.", 1)
        path = f".workq/claims/{claim.task}.json"
        self.push("work-queue", path, "{broken")
        self.push("work-queue", path, None)
        self.pulls((1, claim.branch, "merged", 9))
        details = self.show(claim.task)
        self.assertEqual((details.state, details.text, details.unreadable), ("finished", "One.", 1))
        self.assertEqual(details.finished.worker, "bob")
        self.assertEqual([attempt.id for attempt in details.attempts], [claim.attempt])

    def test_a_box_on_a_branch_that_offers_no_work(self):
        self.tasks(f"- [ ] Later. <!-- workq:{ID} -->")
        self.config('{"target": null}')
        self.assertEqual(self.show(ID).state, "not offered")

    def test_the_table_is_whole_in_a_pipe_and_cut_in_a_terminal(self):
        self.tasks("- [ ] Unmerged.")
        self.assertEqual(self.workq("show", "--table"), (0, "no finished tasks\n", ""))
        long = "Read the \u6f22\u5b57 format. " + "Then write it. " * 20 + "End."
        texts = {1: "One. - [ ] A step.", 2: long, 3: "Unmerged."}
        claims = {number: self.submit(text, number) for number, text in texts.items()}
        self.pulls((1, claims[1].branch, "merged", 8), (2, claims[2].branch, "merged", 9))
        self.tasks("- [x] One.\n  - [x] A step.", f"- [x] {long}", "- [x] By hand.")
        code, out, err = self.workq("show", "--table")
        self.assertEqual((code, err), (0, ""))
        header, second, first, by_hand = out.splitlines()
        self.assertEqual(header.split(), ["MERGED", "PR", "ID", "WORKER", "TASK"])
        self.assertEqual(second.split(maxsplit=4),
                         ["2026-01-09", "2", claims[2].task, "bob", long])
        self.assertEqual(first.split(maxsplit=4),
                         ["2026-01-08", "1", claims[1].task, "bob", "One."])
        self.assertEqual(by_hand.split(maxsplit=4), ["-", "-", "-", "-", "By hand."])
        self.assertEqual({line.index(text) for line, text in (
            (header, "TASK"), (second, "Read"), (first, "One."), (by_hand, "By hand."))},
            {header.index("TASK")})
        with mock.patch("workq.table.terminal_width", return_value=60):
            out = self.workq("show", "--table", "--reverse")[1]
        header, *rows = out.splitlines()
        self.assertEqual([row.split()[1] for row in rows], ["1", "2", "-"])
        self.assertTrue(rows[1].endswith("..."))
        self.assertLessEqual(display_width(rows[1]), 60)

    def test_the_table_goes_with_neither_an_id_nor_json(self):
        for args in ((ID, "--table"), ("--table", "--json")):
            with self.subTest(args), self.assertRaises(SystemExit) as refusal:
                self.workq("show", *args)
            self.assertEqual(refusal.exception.code, 2)
        self.assertEqual(self.gh_calls(), [])

    def test_an_unknown_id_and_a_malformed_one_are_refused(self):
        self.tasks("- [ ] One.")
        code, out, err = self.workq("show", ID)
        self.assertEqual((code, out), (1, ""))
        self.assertIn(f"nothing is known of {ID}", err)
        with self.assertRaises(SystemExit):
            self.workq("show", "PR 5")

    def test_json_has_the_same_facts_and_nothing_changes(self):
        claim = self.submit("One.", 1)
        self.pulls((1, claim.branch, "merged", 9))
        self.tasks(f"- [x] One. <!-- workq:{claim.task} -->", "- [ ] Two.")
        two = self.hold("Two.")
        before = (git(self.remote, "for-each-ref"), git(self.repo, "for-each-ref", "refs/heads"),
                  git(self.repo, "status", "--porcelain", "--branch"))
        data = json.loads(self.workq("show", claim.task, "--json")[1])
        self.assertEqual((data["task"], data["state"], data["pr"], data["worker"],
                          data["merged_at"], data["heading"], data["text"]),
                         (claim.task, "finished", 1, "bob", "2026-01-09T12:00:00Z", ["Work"],
                          "One."))
        [attempt] = data["attempts"]
        self.assertEqual((attempt["attempt"], attempt["state"], attempt["target"]),
                         (claim.attempt, "submitted", "trunk"))
        self.assertEqual(attempt["pull_request"],
                         {"number": 1, "state": "merged", "merged_at": "2026-01-09T12:00:00Z"})
        self.assertEqual(json.loads(self.workq("show", two.task, "--json")[1])["state"], "claimed")
        [task] = json.loads(self.workq("show", "--json")[1])["tasks"]
        self.assertEqual((task["task"], task["box"]["line"]), (claim.task, 3))
        self.assertEqual(before, (git(self.remote, "for-each-ref"),
                                  git(self.repo, "for-each-ref", "refs/heads"),
                                  git(self.repo, "status", "--porcelain", "--branch")))
        self.assertTrue(all(call[:2] == ["pr", "list"] for call in self.gh_calls()))


if __name__ == "__main__":
    unittest.main()
