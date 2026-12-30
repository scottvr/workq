"""`workq status`, against a local bare repo and a stand-in for `gh`."""
import json
import os
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests import test_choosing
from tests.repos import git
from tests.test_choosing import LONG_AGO
from workq.github import PullRequests
from workq.status import read_status
from workq.table import display_width

START = datetime(2026, 1, 5, 12, tzinfo=timezone.utc)


def at(time):
    """Make Git commit at `time`."""
    return mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": time.isoformat()})


class StatusTest(test_choosing.ChoosingTest):
    def status(self, now=None):
        return read_status(self.queue, PullRequests(self.repo), now)

    def states(self, entries):
        return {entry.task.text: entry.state for entry in entries}

    def show(self):
        """Return what the command prints as text, after checking that it succeeds."""
        code, out, err = self.workq("status")
        self.assertEqual((code, err), (0, ""))
        return out

    def push_result(self, claim, time):
        git(self.repo, "checkout", "--quiet", "--orphan", claim.attempt)
        with at(time):
            git(self.repo, "commit", "--quiet", "--allow-empty", "-m", "Work")
        git(self.repo, "push", "--quiet", "origin", f"HEAD:refs/heads/{claim.branch}")


class TaskStateTest(StatusTest):
    def test_each_unchecked_task_has_its_state_and_reason(self):
        self.tasks("- [x] Done.", "- [ ] New.", "- [ ] Released.", "- [ ] Submitted.",
                   "- [ ] Paused.", "- [ ] Running.", "- [ ] Expired.")
        claim = self.hold("Released.")
        self.write(claim, state="released", reason="Not now.")
        submitted = self.hold("Submitted.")
        self.write(submitted, state="submitted", pr=12)
        self.pulls((12, submitted.branch, "open"))
        claim = self.hold("Paused.")
        self.write(claim, state="paused", reason="Out of budget.")
        self.hold("Running.")
        self.hold("Expired.", expired=True)
        status = self.status()
        self.assertEqual(self.states(status.tasks), {
            "New.": "available", "Released.": "available", "Submitted.": "awaiting review",
            "Paused.": "paused", "Running.": "claimed", "Expired.": "available"})
        reasons = {entry.task.text: entry.reason for entry in status.tasks}
        self.assertIsNone(reasons["New."])
        for text, part in {"Released.": "Not now.", "Submitted.": "PR 12",
                           "Paused.": "Out of budget.", "Running.": "claimed by bob",
                           "Expired.": "claim by bob has expired"}.items():
            self.assertIn(part, reasons[text])
        self.assertEqual((status.problems, status.elsewhere), ([], []))
        self.assertLessEqual(len(self.gh_calls()), 1)

    def test_finished_steps_are_counted_on_the_result_branch(self):
        box = "- [ ] {}\n  - [x] First.\n  - [{}] Second.\n  - [ ] Third."
        names = ("Running.", "Paused.", "Unpushed.", "Edited.", "Released.", "New.")
        self.tasks(*(box.format(name, " ") for name in names), "- [ ] Plain.")
        for name in names[:-1]:
            claim = self.hold(f"{name} - [ ] First. - [ ] Second. - [ ] Third.")
            if name == "Edited.":
                self.tasks("- [ ] Edited.", branch=claim.branch)
            elif name != "Unpushed.":
                self.tasks(box.format(name, "x"), branch=claim.branch)
            if name in ("Paused.", "Released."):
                self.write(claim, state=name[:-1].lower(), reason="Why.")
        _, *shown = self.show().split("\n\n")
        lines = [[line.strip() for line in entry.splitlines() if "steps:" in line]
                 for entry in shown]
        self.assertEqual(lines, [
            ["steps: 2 of 3 finished on the result branch"],
            ["steps: 2 of 3 finished on the result branch"],
            ["steps: 1 of 3 finished"],
            ["steps: unknown of 3 finished on the result branch"],
            ["steps: 1 of 3 finished"], ["steps: 1 of 3 finished"], []])
        self.assertTrue(shown[0].startswith("claimed: Running. (line 3, "), shown[0])
        data = json.loads(self.workq("status", "--json")[1])["tasks"]
        self.assertEqual([(task["steps_done"], task["steps"]) for task in data],
                         [(2, 3), (2, 3), (1, 3), (None, 3), (1, 3), (1, 3), (0, 0)])
        self.assertEqual([task["steps_on_branch"] for task in data],
                         [True, True, False, True, False, False, False])

    def test_an_expired_claim_with_an_open_pull_request_awaits_review(self):
        self.tasks("- [ ] Expired.")
        claim = self.hold("Expired.", expired=True)
        self.pulls((3, claim.branch, "open"))
        [entry] = self.status().tasks
        self.assertEqual(entry.state, "awaiting review")
        self.assertIn("PR 3 is open", entry.reason)

    def test_a_pull_request_that_was_never_recorded_is_shown(self):
        self.tasks("- [ ] Running.", "- [ ] Expired.", "- [ ] Recorded.", "- [ ] Not submitted.")
        running = self.hold("Running.")
        expired = self.hold("Expired.", expired=True)
        recorded = self.write(self.hold("Recorded."), state="submitted", pr=5)
        self.hold("Not submitted.")
        self.pulls((3, running.branch, "open"), (4, expired.branch, "open"),
                   (5, recorded.branch, "open"))
        status = self.status()
        self.assertEqual(self.states(status.tasks), {
            "Running.": "claimed", "Expired.": "awaiting review", "Recorded.": "awaiting review",
            "Not submitted.": "claimed"})
        self.assertEqual(status.problems, [])

        hint = "is open but not recorded: running `workq submit` again will record it"
        _, *shown = self.show().split("\n\n")
        self.assertEqual([hint in entry for entry in shown], [True, True, False, False])
        self.assertIn(f"PR 3 {hint}", shown[0])
        self.assertIn(f"PR 4 {hint}", shown[1])

        _, out, _ = self.workq("status", "--json")
        held = [task["claim"] for task in json.loads(out)["tasks"]]
        self.assertEqual([claim["unrecorded_pr"] for claim in held], [3, 4, None, None])
        self.assertEqual([claim["pr"] for claim in held], [None, None, 5, None])

    def test_a_busy_worker_can_be_told_from_a_stuck_one(self):
        self.tasks("- [ ] Busy.", "- [ ] Stuck.")
        claims = {}
        for text in ("Busy.", "Stuck."):
            with at(START):
                claims[text] = self.queue.claim(self.queue.load(), ["Work"], text,
                                                test_choosing.BASE, "bob", now=START)
        later = START + timedelta(minutes=50)
        for claim in claims.values():
            with at(later):
                self.queue.renew(claim.task, claim.attempt, now=later)
        self.push_result(claims["Busy."], START + timedelta(minutes=80))
        busy, stuck = self.status(START + timedelta(minutes=90)).tasks
        self.assertEqual(busy.renewed_at, later)
        self.assertEqual(stuck.renewed_at, later)
        self.assertEqual(busy.branch_changed_at, START + timedelta(minutes=80))
        self.assertIsNone(stuck.branch_changed_at)

        with mock.patch("workq.status.datetime", wraps=datetime) as clock:
            clock.now.return_value = START + timedelta(minutes=90)
            with mock.patch("workq.claims.datetime", wraps=datetime) as other:
                other.now.return_value = START + timedelta(minutes=90)
                out = self.show()
        for line in ("last renewed: 40m ago", "result branch last changed: 10m ago",
                     "result branch last changed: no work pushed", "lease: 20m left",
                     "deadline: 2h 30m left"):
            self.assertIn(line, out)

    def test_a_branch_pushed_without_work_does_not_look_busy(self):
        base = self.tasks("- [ ] Running.")
        claim = self.queue.claim(self.queue.load(), ["Work"], "Running.", base, "bob")
        git(self.remote, "update-ref", f"refs/heads/{claim.branch}", base)
        [entry] = self.status().tasks
        self.assertIsNone(entry.branch_changed_at)


class MaintainerTest(StatusTest):
    def submit(self, text, pr):
        return self.write(self.hold(text), state="submitted", pr=pr)

    def test_ambiguous_boxes_are_blocked_and_keep_showing_their_claim(self):
        self.tasks("- [ ] Twin.", "- [ ] Twin.", "- [ ] Fine.")
        self.hold("Twin.")
        status = self.status()
        self.assertEqual([entry.state for entry in status.tasks],
                         ["blocked", "blocked", "available"])
        self.assertEqual(status.tasks[0].claim.worker, "bob")
        self.assertIsNotNone(status.tasks[0].renewed_at)
        self.assertEqual(len(status.problems), 2)

    def test_a_record_without_a_box_is_reported_even_if_no_task_is_new(self):
        self.tasks("- [ ] Tagged. <!-- workq:wq-0000000a -->")
        lost = self.hold("Original text.")
        status = self.status()
        self.assertEqual(self.states(status.tasks), {"Tagged.": "available"})
        [problem] = status.problems
        self.assertIn(lost.task, problem)

        self.tasks("- [ ] Edited text.")
        status = self.status()
        self.assertEqual(self.states(status.tasks), {"Edited text.": "blocked"})
        self.assertEqual(status.problems, [problem])

        self.pulls((4, lost.branch, "merged"))
        self.assertEqual(self.status().problems, [])

    def test_results_that_nobody_will_finish_are_reported(self):
        self.tasks("- [ ] Closed.", "- [ ] Merged.", "- [ ] Open.")
        closed, merged, opened = (self.submit(text, number) for text, number in
                                  (("Closed.", 1), ("Merged.", 2), ("Open.", 3)))
        self.pulls((1, closed.branch, "closed"), (2, merged.branch, "merged"),
                   (3, opened.branch, "open"))
        first, second = self.status().problems
        self.assertIn("closed without merging", first)
        self.assertIn(closed.task, first)
        self.assertIn("box is unchecked", second)
        self.assertIn(merged.task, second)

    def test_an_open_pull_request_from_an_earlier_attempt_is_reported(self):
        self.tasks("- [ ] Task.")
        claim = self.hold("Task.")
        self.pulls((8, f"workq/{claim.task}/at-00000001", "open"), (9, claim.branch, "open"))
        status = self.status()
        self.assertEqual(self.states(status.tasks), {"Task.": "claimed"})
        [problem] = status.problems
        self.assertIn("PR 8", problem)
        # Submitting again would record only the pull request of the latest attempt.
        self.assertEqual(status.tasks[0].unrecorded_pr, 9)
        self.pulls((8, f"workq/{claim.task}/at-00000001", "open"))
        self.assertIsNone(self.status().tasks[0].unrecorded_pr)

    def test_without_github_the_rest_is_shown_and_the_command_fails(self):
        self.tasks("- [ ] New.", "- [ ] Submitted.", "- [ ] Expired.")
        self.submit("Submitted.", 1)
        self.hold("Expired.", expired=True)
        (self.bin / "gh.json").unlink()
        code, out, err = self.workq("status", "--json")
        self.assertEqual(code, 1)
        self.assertIn("gh auth login", err)
        data = json.loads(out)
        self.assertIn("gh auth login", data["github_error"])
        self.assertEqual(data["problems"], [])
        self.assertEqual([task["state"] for task in data["tasks"]],
                         ["available", "awaiting review", "claimed"])


class OtherTargetTest(StatusTest):
    def setUp(self):
        super().setUp()
        boxes = ("- [ ] Running.", "- [ ] Submitted.", "- [x] Finished.")
        self.tasks(*boxes, branch="sprint/old")
        self.running = self.hold("Running.", target="sprint/old")
        pulls = []
        for text, number, state in (("Submitted.", 5, "open"), ("Finished.", 6, "merged")):
            claim = self.write(self.hold(text, target="sprint/old"), state="submitted", pr=number)
            pulls.append((number, claim.branch, state))
        self.pulls(*pulls)
        self.tasks("- [ ] On trunk.")

    def test_unfinished_claims_on_another_target_are_listed(self):
        status = self.status()
        self.assertEqual(self.states(status.tasks), {"On trunk.": "available"})
        self.assertEqual(self.states(status.elsewhere),
                         {"Running.": "claimed", "Submitted.": "awaiting review"})
        self.assertEqual(status.problems, [])
        out = self.show()
        self.assertIn("unfinished on other targets:", out)
        self.assertIn("target: sprint/old", out)
        self.assertIn(f"worker: bob ({self.running.attempt})", out)

    def test_a_null_target_still_shows_what_is_unfinished(self):
        self.config('{"target": null}')
        status = self.status()
        self.assertEqual((status.target, status.tasks), (None, []))
        self.assertEqual(self.states(status.elsewhere),
                         {"Running.": "claimed", "Submitted.": "awaiting review"})
        self.assertIn("no work is offered", self.show())

    def test_a_result_merged_without_checking_its_box_there_is_reported(self):
        claim = self.queue.load().find(["Work"], "Submitted.")
        self.pulls((5, claim.branch, "merged"))
        [problem] = self.status().problems
        self.assertIn("box is unchecked", problem)

    def test_a_result_merged_into_another_target_is_not_a_problem(self):
        self.tasks("- [ ] Submitted.")
        claim = self.queue.load().find(["Work"], "Submitted.")
        self.pulls((5, claim.branch, "merged"))
        status = self.status()
        self.assertEqual(status.problems, [])
        self.assertIn("merged into sprint/old", status.tasks[0].reason)


class TableTest(StatusTest):
    def table(self, width=None, code=0):
        with mock.patch("workq.table.terminal_width", return_value=width):
            result, out, _ = self.workq("status", "--table")
        self.assertEqual(result, code)
        return out

    def rows(self, out):
        """Return the header and the rows of the table, which is between blank lines."""
        return out.split("\n\n")[1].splitlines()

    def test_each_task_has_one_row(self):
        long = "Read the \u6f22\u5b57 format. " + "Then write it. " * 20 + "End."
        self.tasks("- [ ] New.", "- [ ] Running.", "- [ ] In review.", f"- [ ] {long}",
                   "- [ ] Released.")
        running, review = self.hold("Running."), self.hold("In review.", worker="\u6f22\u5b57")
        self.write(self.hold("Released."), state="released", reason="Try again.")
        self.push_result(running, datetime.now(timezone.utc) - timedelta(minutes=10, seconds=5))
        git(self.repo, "push", "--quiet", "origin", f"HEAD:refs/heads/{review.branch}")
        self.write(review, state="submitted", pr=5)
        self.pulls((5, review.branch, "open"))
        out = self.table()
        header, *rows = self.rows(out)
        self.assertTrue(out.startswith("target: trunk at "))
        self.assertEqual(header.split(), ["STATE", "ID", "WORKER", "PUSHED", "PR", "TASK"])
        cells = [[cell.strip() for cell in row.split("  ") if cell.strip()] for row in rows]
        self.assertEqual(cells[:4], [
            ["available", "line 3", "-", "-", "-", "New."],
            ["claimed", running.task, "bob not reported", "10m ago", "-", "Running."],
            ["awaiting review", review.task, "\u6f22\u5b57 not reported", "10m ago", "5", "In review."],
            ["available", "line 9", "-", "-", "-", long]])
        self.assertEqual(display_width(rows[2][:rows[2].index("In review.")]),
                         header.index("TASK"))
        self.assertIn("notes:\n", out)
        self.assertIn("released: Try again.", out)
        self.assertNotIn("is submitted as", out)

        rows = self.rows(self.table(width=90))[1:]
        self.assertTrue(rows[3].endswith("..."))
        self.assertTrue(all(display_width(row) <= 90 for row in rows))

    def test_what_has_no_column_is_said_below(self):
        self.tasks("- [ ] Twin.", "- [ ] Twin.", "- [ ] Paused.", "- [ ] Unrecorded.")
        paused = self.write(self.hold("Paused."), state="paused", reason="Out of budget.")
        unrecorded = self.hold("Unrecorded.")
        lost = self.hold("Gone.")
        self.pulls((3, unrecorded.branch, "open"))
        out = self.table(width=60)
        self.assertIn(f"\n  {paused.task} is paused: Out of budget.\n", out)
        self.assertIn(f"\n  {unrecorded.task}: PR 3 is open but not recorded: running "
                      "`workq submit` again will record it\n", out)
        self.assertEqual(out.count("\n  line 3: several untagged boxes"), 1)
        self.assertIn(lost.task, out.split("for the maintainer to settle:")[1])

    def test_holds_are_said_once_below(self):
        self.tasks("- [ ] Held.", "- [ ] Free.")
        self.assertEqual(self.workq("hold", "Held.", "--for", "alice")[0], 0)
        out = self.table()
        self.assertEqual(len(self.rows(out)), 3)
        self.assertEqual(out.count("held for alice until"), 1)
        self.assertIn("\nholds:\n  Held.: held for alice until", out)
        self.assertEqual(out.split("holds:")[1], self.show().split("holds:")[1])

    def test_other_targets_have_a_column(self):
        self.tasks("- [ ] Old.", branch="sprint/old")
        self.hold("Old.", target="sprint/old")
        self.tasks("- [ ] New.")
        self.assertEqual([row.split()[0] for row in self.rows(self.table())],
                         ["TARGET", "trunk", "sprint/old"])
        self.config('{"target": null}')
        out = self.table()
        self.assertIn("no work is offered", out)
        self.assertEqual(len(self.rows(out)), 2)

    def test_an_empty_list_has_no_header(self):
        self.tasks("- [x] Done.")
        self.assertEqual(self.table(), self.show())

    def test_without_github_the_rest_is_shown_and_the_command_fails(self):
        self.tasks("- [ ] New.", "- [ ] Expired.")
        self.hold("Expired.", expired=True)
        (self.bin / "gh.json").unlink()
        code, out, err = self.workq("status", "--table")
        self.assertEqual((code, len(self.rows(out))), (1, 3))
        self.assertIn("gh auth login", err)

    def test_it_does_not_go_with_json(self):
        with self.assertRaises(SystemExit):
            self.workq("status", "--table", "--json")


class CommandTest(StatusTest):
    def test_json_has_every_fact(self):
        base = self.tasks("- [ ] Running.")
        claim = self.hold("Running.")
        pushed = START + timedelta(minutes=3)
        self.push_result(claim, pushed)
        code, out, err = self.workq("status", "--json")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual((data["target"], data["base"], data["other_targets"], data["problems"],
                          data["github_error"]), ("trunk", base, [], [], None))
        [task] = data["tasks"]
        self.assertEqual((task["state"], task["task"], task["heading"], task["text"], task["line"]),
                         ("claimed", claim.task, ["Work"], "Running.", 3))
        record, held = json.loads(claim.to_json()), task["claim"]
        for name in ("worker", "attempt", "branch", "target", "pr", "expires_at", "deadline"):
            self.assertEqual(held[name], record[name])
        self.assertEqual(held["branch_changed_at"], "2026-01-05T12:03:00Z")
        self.assertIsNotNone(held["renewed_at"])

    def test_it_changes_nothing(self):
        self.tasks("- [ ] Running.", "- [ ] Expired.", "- [ ] New.")
        self.push_result(self.hold("Running."), LONG_AGO)
        self.hold("Expired.", expired=True)

        def everything():
            return (git(self.remote, "for-each-ref"), git(self.repo, "for-each-ref", "refs/heads"),
                    git(self.repo, "for-each-ref", "refs/remotes"),
                    git(self.repo, "rev-parse", "HEAD"), git(self.repo, "status", "--porcelain"))
        before = everything()
        self.show()
        self.workq("status", "--json")
        self.workq("status", "--table")
        self.assertEqual(everything(), before)
        self.assertTrue(all(call[:2] == ["pr", "list"] for call in self.gh_calls()))

    def test_no_unchecked_tasks(self):
        self.tasks("- [x] Done.")
        self.assertIn("no unchecked tasks", self.show())
        self.assertEqual(self.gh_calls(), [])

    def test_a_record_that_cannot_be_read_is_named(self):
        self.tasks("- [ ] New.")
        self.push("work-queue", ".workq/claims/wq-0000000a.json", "{}")
        code, out, err = self.workq("status")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("wq-0000000a.json", err)
