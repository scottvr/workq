"""Choosing and the claim commands, against a local bare repo and a stand-in for `gh`."""
import contextlib
import io
import json
import os
import secrets
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests.repos import clone, commit_file, copy_prepared, git, init_bare, link_program
from workq import choosing, cli
from workq.choosing import claim_task
from workq.claims import (DEFAULT_DEADLINE, DEFAULT_LEASE, MAINTAINER, Claim, ClaimsError,
                          LostRace, NotOwner, Queue)

BASE = "0123456789abcdef0123456789abcdef01234567"
LONG_AGO = datetime(2026, 1, 2, tzinfo=timezone.utc)

# Answers `gh pr list` from gh.json beside it, and logs its arguments. With no gh.json it is
# logged out.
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
assert options["--json"] == "number,headRefName", args
pulls = json.loads((here / "gh.json").read_text())
print(json.dumps([{{"number": number, "headRefName": branch}}
                  for number, branch, state in pulls if state == options["--state"]]))
"""


def prepare(root):
    """Make a remote with an empty queue, and a clone of it."""
    init_bare(root / "remote.git", "--initial-branch=trunk")
    commit_file(root / "remote.git", "work-queue", "README", "claims")
    clone(root / "remote.git", root / "alice")


class ChoosingTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.remote = self.root / "remote.git"
        self.repo = self.root / "alice"
        copy_prepared(prepare, self.root)
        self.queue = Queue(self.repo)

        self.bin = self.root / "bin"
        self.bin.mkdir()
        link_program(self.bin / "gh", FAKE_GH)
        self.pulls()
        path = mock.patch.dict(os.environ,
                               {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"})
        path.start()
        self.addCleanup(path.stop)

    def push(self, branch, path, content):
        """Put one file on a branch of the remote, or delete it if `content` is None.

        The clone does not have the commit until it fetches it.
        """
        return commit_file(self.remote, branch, path, content)

    def tasks(self, *boxes, branch="trunk"):
        return self.push(branch, "TASKS.md", "## Work\n\n" + "\n\n".join(boxes) + "\n")

    def config(self, content):
        self.push("work-queue", ".workq/config.json", content)

    def pulls(self, *pulls):
        """Set the pull requests on GitHub, each as (number, branch, state)."""
        (self.bin / "gh.json").write_text(json.dumps(pulls))

    def gh_calls(self):
        log = self.bin / "gh.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def hold(self, text, *, task=None, expired=False, target="trunk", worker="bob", base=BASE,
             now=None):
        """Write a new claim, by default as bob, whatever TASKS.md and the queue say."""
        now = (LONG_AGO if expired else now or datetime.now(timezone.utc)).replace(microsecond=0)
        task, attempt = task or f"wq-{secrets.token_hex(4)}", f"at-{secrets.token_hex(4)}"
        return self.write(Claim(
            task=task, state="claimed", heading=("Work",), text=text, base=base, worker=worker,
            attempt=attempt, branch=f"workq/{task}/{attempt}", expires_at=now + DEFAULT_LEASE,
            deadline=now + DEFAULT_DEADLINE, target=target))

    def write(self, claim, **changes):
        """Write a record with some fields changed, whatever the rules say."""
        claim = replace(claim, **changes)
        self.push("work-queue", f".workq/claims/{claim.task}.json", claim.to_json())
        return claim

    def tip(self):
        return git(self.remote, "rev-parse", "work-queue")

    def survey(self):
        return choosing.survey(self.queue, self.queue.load(), choosing.PullRequests(self.repo))

    def assert_survey(self, eligible, refused):
        """`refused` maps the text of each refused task to a part of its reason."""
        found = self.survey()
        self.assertEqual([task.text for task in found.eligible], eligible)
        reasons = {task.text: reason for task, reason in found.refused}
        self.assertEqual(reasons.keys(), refused.keys())
        for text, part in refused.items():
            self.assertIn(part, reasons[text])
        return found

    def workq(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with (contextlib.chdir(self.repo), contextlib.redirect_stdout(out),
              contextlib.redirect_stderr(err)):
            status = cli.main(args)
        return status, out.getvalue(), err.getvalue()


class SurveyTest(ChoosingTest):
    def test_the_state_of_a_record_decides(self):
        tagged = "wq-0000000a"
        self.tasks("- [x] Done.", "- [ ] New.", f"- [ ] Reworded. <!-- workq:{tagged} -->",
                   "- [ ] Released.", "- [ ] Submitted.", "- [ ] Paused.", "- [ ] Running.")
        self.hold("Before it was reworded.", task=tagged)
        claim = self.hold("Released.")
        self.write(claim, state="released", reason="Not now.")
        claim = self.hold("Submitted.")
        self.write(claim, state="submitted", pr=12)
        claim = self.hold("Paused.")
        self.write(claim, state="paused", reason="Out of budget.")
        self.hold("Running.")
        found = self.assert_survey(["New.", "Released."], {
            "Reworded.": "claimed by bob until", "Submitted.": "submitted as PR 12",
            "Paused.": "Out of budget.", "Running.": "claimed by bob until"})
        self.assertEqual(found.problems, [])
        self.assertEqual(self.gh_calls(), [])

    def test_an_open_pull_request_from_any_attempt_reserves_an_expired_claim(self):
        self.tasks("- [ ] Free.", "- [ ] Reserved.")
        free = self.hold("Free.", expired=True)
        reserved = self.hold("Reserved.", expired=True)
        self.pulls((1, free.branch, "closed"), (2, f"workq/{free.task}/at-00000001", "merged"),
                   (3, f"workq/{reserved.task}/at-00000002", "open"))
        self.assert_survey(["Free."], {"Reserved.": "PR 3 is open"})
        [call] = self.gh_calls()
        self.assertEqual(call[call.index("--repo") + 1], self.remote.as_posix())

    def test_an_expired_claim_is_left_alone_if_github_cannot_be_asked(self):
        self.tasks("- [ ] Expired.", "- [ ] New.")
        self.hold("Expired.", expired=True)
        (self.bin / "gh.json").unlink()
        self.assert_survey(["New."], {"Expired.": "gh auth login"})
        with mock.patch.object(choosing.PullRequests, "open_for",
                               side_effect=choosing.GitHubError("workq needs `gh`")):
            self.assert_survey(["New."], {"Expired.": "workq needs `gh`"})

    def test_ambiguous_boxes_are_refused_and_reported(self):
        self.tasks("- [ ] Twin.", "- [ ] Twin.", "- [ ] Fine.")
        found = self.survey()
        self.assertEqual([task.text for task in found.eligible], ["Fine."])
        self.assertEqual([task.line for task, _ in found.refused], [3, 5])
        self.assertEqual(len(found.problems), 2)

        self.tasks("- [ ] One. <!-- workq:wq-0000000a -->",
                   "- [ ] Two. <!-- workq:wq-0000000a -->", "- [ ] Fine.")
        self.assert_survey(["Fine."], {"One.": "several boxes", "Two.": "several boxes"})

    def test_an_untagged_box_cannot_share_the_record_of_a_tagged_one(self):
        self.tasks("- [ ] Same. <!-- workq:wq-0000000a -->", "- [ ] Same.")
        claim = self.hold("Same.", task="wq-0000000a")
        self.write(claim, state="released", reason="Not now.")
        found = self.survey()
        self.assertEqual([task.id for task in found.eligible], ["wq-0000000a"])
        self.assertIn("ID of another box", found.refused[0][1])

    def test_several_records_for_one_box_refuse_only_that_box(self):
        self.tasks("- [ ] Same.", "- [ ] Fine.")
        self.hold("Same.", task="wq-0000000a")
        self.hold("Same.", task="wq-0000000b")
        found = self.assert_survey(["Fine."], {"Same.": "several records match"})
        self.assertEqual(len(found.problems), 1)

    def test_a_record_without_a_box_holds_back_boxes_that_could_be_it(self):
        self.tasks("- [ ] Edited text.", "- [ ] Tagged. <!-- workq:wq-0000000a -->",
                   "- [ ] Known.")
        known = self.hold("Known.")
        self.write(known, state="released", reason="Not now.")
        lost = self.hold("Original text.")
        found = self.assert_survey(["Tagged.", "Known."], {"Edited text.": lost.task})
        self.assertIn(lost.task, found.problems[0])

        (self.bin / "gh.json").unlink()
        self.assert_survey(["Tagged.", "Known."], {"Edited text.": "gh auth login"})

        self.pulls((4, lost.branch, "merged"))
        self.assert_survey(["Edited text.", "Tagged.", "Known."], {})
        self.write(lost, state="submitted", pr=5)
        self.assert_survey(["Tagged.", "Known."], {"Edited text.": lost.task})
        self.pulls((5, lost.branch, "merged"))
        self.assert_survey(["Edited text.", "Tagged.", "Known."], {})

    def test_steps_are_not_offered(self):
        self.tasks("- [ ] One.\n  - [x] First.\n  - [ ] Second.", "- [ ] Two.")
        self.assert_survey(["One. - [ ] First. - [ ] Second.", "Two."], {})
        self.assertEqual(self.survey().problems, [])

    def test_a_reworded_step_is_a_change_to_its_task(self):
        self.tasks("- [ ] One.\n  - [x] First.")
        self.hold("One. - [ ] First.")
        self.assert_survey([], {"One. - [ ] First.": "claimed by bob"})
        self.tasks("- [ ] One.\n  - [ ] Reworded.")
        self.assert_survey([], {"One. - [ ] Reworded.": "it might be an edited task"})

    def test_steps_that_make_no_sense_refuse_only_their_task(self):
        for box, reason in (
            ("- [ ] One.\n  - [ ] In. <!-- workq:wq-0000000a -->", "line 4 has an ID"),
            ("- [ ] One.\n  - [ ] In.\n    - [ ] Deep.", "line 5 is nested in a step"),
            ("- [ ] One.\n      - [ ] In.", "line 4 looks like a box"),
        ):
            with self.subTest(box):
                self.tasks(box, "- [ ] Two.")
                found = self.survey()
                self.assertEqual([task.text for task in found.eligible], ["Two."])
                [(_, refusal)] = found.refused
                self.assertIn(reason, refusal)
                self.assertEqual(found.problems, [f"line 3: {refusal}"])

    def test_a_checked_box_with_an_unchecked_step_is_reported(self):
        self.tasks("- [x] One.\n  - [ ] In.", "- [x] Fine.\n  - [x] In.", "- [ ] Two.")
        self.assert_survey(["Two."], {})
        self.assertEqual(self.survey().problems,
                         ["line 3: its box is checked, but not its step on line 4"])

    def test_a_step_with_a_claim_record_of_its_own(self):
        self.tasks("- [ ] One.\n  - [ ] In.", "- [ ] Two.")
        claim = self.hold("In.")
        for state in ("claimed", "released"):
            self.write(claim, state=state)
            found = self.survey()
            self.assertEqual([task.text for task in found.eligible], ["Two."])
            self.assertEqual(found.problems, [
                f"line 3: its step on line 4 has a claim record of its own, {claim.task}"])

    def test_a_step_may_read_the_same_as_an_earlier_task(self):
        claim = self.write(self.hold("In."), state="submitted", pr=1)
        done = f"- [x] In. <!-- workq:{claim.task} -->"
        self.tasks("- [ ] One.\n  - [ ] In.", done)
        self.assert_survey(["One. - [ ] In."], {})
        self.tasks("- [ ] One.\n  - [ ] In.")
        self.push("trunk", "COMPLETED.md", f"## trunk\n\n### An entry\n\n{done}\n")
        self.assert_survey(["One. - [ ] In."], {})

    def test_a_record_that_cannot_be_read_stops_everything(self):
        self.tasks("- [ ] New.")
        self.push("work-queue", ".workq/claims/wq-0000000a.json", "{}")
        with self.assertRaises(ClaimsError):
            claim_task(self.repo, "alice")


class TargetTest(ChoosingTest):
    def test_without_a_config_file_the_target_is_the_default_branch(self):
        base = self.tasks("- [ ] On trunk.")
        self.tasks("- [ ] Elsewhere.", branch="sprint/first")
        _, claim = claim_task(self.repo, "alice")
        self.assertEqual((claim.target, claim.base, claim.text), ("trunk", base, "On trunk."))

    def test_tasks_and_base_come_from_the_configured_branch(self):
        self.tasks("- [ ] On trunk.")
        base = self.tasks("- [ ] In the sprint.", branch="sprint/first")
        self.config('{"target": "sprint/first"}')
        _, claim = claim_task(self.repo, "alice")
        self.assertEqual((claim.target, claim.base, claim.text),
                         ("sprint/first", base, "In the sprint."))

    def test_an_attempt_outlives_a_change_of_target(self):
        self.tasks("- [ ] In the sprint.", branch="sprint/first")
        self.tasks("- [ ] On trunk.")
        self.config('{"target": "sprint/first"}')
        _, claim = claim_task(self.repo, "alice")
        # Its box is still on its own target, so it does not count as lost.
        self.config('{"target": "trunk"}')
        self.assert_survey(["On trunk."], {})
        self.config('{"target": null}')
        for args in (["renew", claim.task, "--lease", "90"],
                     ["pause", claim.task, "--reason", "Stuck."]):
            status, out, _ = self.workq(*args, "--attempt", claim.attempt)
            self.assertEqual(status, 0)
            self.assertEqual(json.loads(out)["target"], "sprint/first")

    def test_a_null_target_offers_nothing(self):
        self.tasks("- [ ] On trunk.")
        self.config('{"target": null}')
        before = self.tip()
        status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("null", err)
        self.assertEqual(self.tip(), before)

    def test_a_config_that_cannot_be_followed_claims_nothing(self):
        self.tasks("- [ ] On trunk.")
        for content in ("{", "[]", "{}", '{"target": 1}', '{"target": "a:b"}',
                        '{"target": "missing"}'):
            with self.subTest(content):
                self.config(content)
                before = self.tip()
                status, out, err = self.workq("claim", "--worker", "alice")
                self.assertEqual((status, out), (1, ""))
                self.assertTrue(err.startswith("workq: "))
                self.assertEqual(self.tip(), before)


class ClaimCommandTest(ChoosingTest):
    def test_claim_prints_only_the_record_it_wrote(self):
        self.tasks("- [ ] Only.")
        status, out, err = self.workq("claim", "--worker", "alice", "--lease", "10",
                                      "--deadline", "20")
        self.assertEqual((status, err), (0, ""))
        record = json.loads(out)
        path = f"work-queue:.workq/claims/{record['task']}.json"
        self.assertEqual(git(self.remote, "show", path), out.strip())
        times = [datetime.fromisoformat(record[name]) for name in ("expires_at", "deadline")]
        self.assertEqual(times[1] - times[0], timedelta(minutes=10))

    def test_a_task_is_claimed_with_its_steps(self):
        self.tasks("- [ ] One.\n  - [x] First.\n  - [ ] Second.")
        code, out, _ = self.workq("claim", "--worker", "alice")
        self.assertEqual((code, json.loads(out)["text"]), (0, "One. - [ ] First. - [ ] Second."))
        self.assertEqual(self.workq("claim", "--worker", "bob")[0], 3)

    def test_the_choice_is_random_among_eligible_tasks_only(self):
        self.tasks("- [ ] One.", "- [ ] Two.", "- [x] Three.")
        with mock.patch.object(choosing.secrets, "choice", side_effect=lambda seq: seq[-1]) as pick:
            _, claim = claim_task(self.repo, "alice")
        self.assertEqual([task.text for task in pick.call_args.args[0]], ["One.", "Two."])
        self.assertEqual(claim.text, "Two.")

    def test_a_tagged_box_without_a_record_keeps_its_id(self):
        self.tasks("- [ ] Tagged. <!-- workq:wq-0000000a -->")
        _, claim = claim_task(self.repo, "alice")
        self.assertEqual((claim.task, claim.text), ("wq-0000000a", "Tagged."))

    def test_an_expired_claim_is_retaken_under_the_same_id(self):
        self.tasks("- [ ] Expired.")
        old = self.hold("Expired.", expired=True, target="sprint/old")
        _, claim = claim_task(self.repo, "alice")
        self.assertEqual((claim.task, claim.target), (old.task, "trunk"))
        self.assertNotEqual(claim.attempt, old.attempt)

    def race(self, *texts):
        """Claim as alice while bob takes each of `texts` just before one of her pushes."""
        self.tasks("- [ ] One.", "- [ ] Two.", "- [ ] Three.")
        rivals, publish, lost = list(texts), Queue._publish, []

        def interrupted(queue, snapshot, claim, message):
            if claim.worker == "alice" and rivals:
                self.hold(rivals.pop(0))
            return publish(queue, snapshot, claim, message)

        def choose(tasks):
            """Alice picks "Two." at first. If she has to pick again, she picks "Three."."""
            wanted = "Three." if lost else "Two."
            return next(task for task in tasks if task.text == wanted)

        with (mock.patch.object(Queue, "_publish", interrupted),
              mock.patch.object(choosing.secrets, "choice", side_effect=choose)):
            _, claim = claim_task(self.repo, "alice", on_lost_race=lost.append)
        self.assertEqual([type(error) for error in lost], [LostRace] * len(texts))
        return claim

    def test_after_a_lost_race_the_same_task_is_claimed_if_it_is_free(self):
        self.assertEqual(self.race("One.").text, "Two.")

    def test_after_a_lost_race_another_task_is_claimed_if_it_is_not(self):
        self.assertEqual(self.race("Two.").text, "Three.")

    def claim_racing(self, rival, *boxes):
        """Claim as alice while `rival` changes the queue just before alice's claim is pushed."""
        self.tasks(*(boxes or ("- [ ] Wanted task.", "- [ ] Other task.")))
        publish, pending = Queue._publish, [rival]

        def interrupted(queue, snapshot, claim, message):
            if pending and claim.worker == "alice":
                pending.pop()()
            return publish(queue, snapshot, claim, message)

        with (mock.patch.object(Queue, "_publish", interrupted),
              mock.patch.object(choosing.secrets, "choice", side_effect=lambda seq: seq[0])):
            return self.workq("claim", "--worker", "alice")

    def test_losing_the_wanted_task_names_it_and_chooses_another(self):
        status, out, err = self.claim_racing(lambda: self.hold("Wanted task."))
        self.assertEqual((status, json.loads(out)["text"]), (0, "Other task."))
        self.assertIn("lost a race for 'Wanted task.'; choosing another task", err)
        self.assertNotIn("trying again with the same task", err)
        self.assertNotIn("wq-", err)

    def test_losing_only_the_push_tries_the_same_task_again(self):
        status, out, err = self.claim_racing(lambda: self.hold("Other task."))
        self.assertEqual((status, json.loads(out)["text"]), (0, "Wanted task."))
        self.assertIn("lost a race for 'Wanted task.'; trying again with the same task", err)
        self.assertNotIn("choosing another task", err)
        self.assertNotIn("wq-", err)

    def test_a_lost_task_with_an_id_in_its_box_names_that_id(self):
        status, out, err = self.claim_racing(
            lambda: self.hold("Tagged task.", task="wq-0000000a"),
            "- [ ] Tagged task. <!-- workq:wq-0000000a -->", "- [ ] Other task.")
        self.assertEqual((status, json.loads(out)["text"]), (0, "Other task."))
        self.assertIn("lost a race for wq-0000000a 'Tagged task.'; choosing another task", err)

    def test_a_lost_task_with_an_id_only_in_its_record_names_that_id(self):
        old = self.hold("Wanted task.")
        self.write(old, state="released", reason="Not now.")
        status, out, err = self.claim_racing(
            lambda: self.hold("Wanted task.", task=old.task))
        self.assertEqual((status, json.loads(out)["text"]), (0, "Other task."))
        self.assertIn(f"lost a race for {old.task} 'Wanted task.'; choosing another task", err)

    def test_nothing_eligible_gives_a_reason_for_each_unchecked_box(self):
        self.tasks("- [x] Done.", "- [ ] Running.", "- [ ] Twin.", "- [ ] Twin.")
        self.hold("Running.")
        status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((status, out), (3, ""))
        for line in ("line 5, 'Running.': ", "line 7, 'Twin.': ", "line 9, 'Twin.': "):
            self.assertIn(line, err)
        self.assertNotIn("Done.", err)

        self.tasks("- [x] Done.")
        status, _, err = self.workq("claim", "--worker", "alice")
        self.assertEqual(status, 3)
        self.assertIn("no unchecked boxes", err)


class ChosenTaskTest(ChoosingTest):
    def test_a_task_can_be_named_by_id_name_or_start_of_text(self):
        self.tasks("- [ ] First. <!-- workq:wq-0000000a -->", "- [ ] (reader) Read.",
                   "- [ ] (writer) Write.", "- [ ] Alpha task.", "- [ ] Beta task.")
        cases = (
            ("alice", "wq-0000000a", "wq-0000000a", "First."),
            ("bob", "reader", None, "(reader) Read."),
            ("carol", "(writer)", None, "(writer) Write."),
            ("dave", "Alpha", None, "Alpha task."),
        )
        for worker, query, task_id, text in cases:
            with self.subTest(query):
                status, out, err = self.workq("claim", query, "--worker", worker)
                self.assertEqual((status, err), (0, ""))
                claim = json.loads(out)
                self.assertEqual(claim["text"], text)
                self.assertEqual(claim["worker"], worker)
                if task_id is not None:
                    self.assertEqual(claim["task"], task_id)
        self.assertEqual(len(self.queue.load().claims), len(cases))

    def test_an_exact_name_wins_over_a_text_that_starts_with_it(self):
        self.tasks("- [ ] reader notes.", "- [ ] (reader) Read.")
        status, out, err = self.workq("claim", "reader", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"], "(reader) Read.")

    def test_an_exact_id_wins_over_a_text_that_starts_with_it(self):
        self.tasks("- [ ] wq-0000000a starts this text.",
                   "- [ ] Tagged. <!-- workq:wq-0000000a -->")
        status, out, err = self.workq("claim", "wq-0000000a", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        record = json.loads(out)
        self.assertEqual((record["task"], record["text"]), ("wq-0000000a", "Tagged."))

    def test_an_exact_whole_text_wins_over_a_longer_text(self):
        self.tasks("- [ ] Add tests for widgets.", "- [ ] Add tests")
        status, out, err = self.workq("claim", "Add tests", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"], "Add tests")

    def test_two_boxes_with_the_same_whole_text_are_still_refused(self):
        self.tasks("- [ ] Add tests", "- [ ] Add tests")
        before = self.tip()
        status, out, err = self.workq("claim", "Add tests", "--worker", "alice")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("several unchecked tasks match 'Add tests'", err)
        self.assertEqual(self.tip(), before)

    def test_a_worker_holding_a_text_that_starts_with_the_name_is_refused(self):
        self.tasks("- [ ] reader notes.", "- [ ] (reader) Read.")
        old = self.hold("reader notes.", worker="alice",
                        now=datetime.now(timezone.utc) - timedelta(minutes=5))
        before = self.tip()
        status, out, err = self.workq("claim", "reader", "--worker", "alice")
        self.assertEqual((status, out), (3, ""))
        self.assertIn(f"you already hold {old.task}", err)
        self.assertEqual(self.tip(), before)

    def test_a_worker_holding_one_of_two_same_text_boxes_is_still_refused(self):
        self.tasks("- [ ] Add tests", "- [ ] Add tests")
        self.hold("Add tests", worker="alice")
        before = self.tip()
        status, out, err = self.workq("claim", "Add tests", "--worker", "alice")
        self.assertEqual((status, out), (3, ""))
        self.assertEqual(self.tip(), before)

    def test_a_worker_holding_the_exact_task_gets_it_back_despite_a_prefix(self):
        self.tasks("- [ ] reader notes.", "- [ ] (reader) Read.")
        old = self.hold("(reader) Read.", worker="alice")
        status, out, err = self.workq("claim", "reader", "--worker", "alice")
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)["task"], old.task)
        self.assertIn(f"you already hold {old.task}", err)

    def test_a_task_can_be_named_by_an_id_only_in_its_record(self):
        self.tasks("- [ ] Recorded.", "- [ ] Other.")
        old = self.hold("Recorded.")
        self.write(old, state="released", reason="Not now.")
        status, out, err = self.workq("claim", old.task, "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual((json.loads(out)["task"], json.loads(out)["text"]),
                         (old.task, "Recorded."))

    def test_no_match_claims_nothing(self):
        self.tasks("- [x] Done.", "- [ ] Only.")
        before = self.tip()
        for query in ("missing", "Done"):
            with self.subTest(query):
                status, out, err = self.workq("claim", query, "--worker", "alice")
                self.assertEqual((status, out), (3, ""))
                self.assertIn(f"no unchecked task matches {query!r}", err)
                self.assertEqual(self.tip(), before)

    def test_several_matches_claim_nothing(self):
        self.tasks("- [ ] Twin.", "- [ ] Twin.", "- [ ] Alpha one.", "- [ ] Alpha two.")
        before = self.tip()
        for query in ("Twin", "Alpha"):
            with self.subTest(query):
                status, out, err = self.workq("claim", query, "--worker", "alice")
                self.assertEqual((status, out), (3, ""))
                self.assertIn(f"several unchecked tasks match {query!r}", err)
                self.assertEqual(self.tip(), before)

    def test_a_task_that_cannot_be_claimed_gives_its_reason(self):
        self.tasks("- [ ] Submitted.", "- [ ] Other.")
        self.write(self.hold("Submitted."), state="submitted", pr=12)
        before = self.tip()
        status, out, err = self.workq("claim", "Submitted", "--worker", "alice")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("Submitted.", err)
        self.assertIn("submitted as PR 12", err)
        self.assertEqual(self.tip(), before)

    def race_named(self, rival, query, *boxes):
        """Claim `query` as alice while `rival` changes the queue just before her push."""
        self.tasks(*(boxes or ("- [ ] Wanted task.", "- [ ] Other task.")))
        publish, pending = Queue._publish, [rival]

        def interrupted(queue, snapshot, claim, message):
            if pending and claim.worker == "alice":
                pending.pop()()
            return publish(queue, snapshot, claim, message)

        with mock.patch.object(Queue, "_publish", interrupted):
            return self.workq("claim", query, "--worker", "alice")

    def test_after_a_lost_race_it_retries_the_named_task_if_still_free(self):
        status, out, err = self.race_named(lambda: self.hold("Other task."), "Wanted task.")
        self.assertEqual((status, json.loads(out)["text"]), (0, "Wanted task."))
        self.assertIn("lost a race for 'Wanted task.'; trying again with the same task", err)
        claims = self.queue.load().claims.values()
        self.assertEqual(sum(claim.worker == "alice" for claim in claims), 1)

    def test_after_a_lost_race_it_does_not_choose_another_for_a_named_task(self):
        status, out, err = self.race_named(lambda: self.hold("Wanted task."), "Wanted task.")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("lost a race for 'Wanted task.'; not trying again", err)
        self.assertIn("claimed by bob", err)
        claims = list(self.queue.load().claims.values())
        self.assertFalse(any(claim.worker == "alice" for claim in claims))
        self.assertEqual(sum(claim.worker == "bob" for claim in claims), 1)

    def test_a_worker_that_already_holds_the_named_task_gets_it_back(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        status, out, _ = self.workq("claim", "One.", "--worker", "alice")
        self.assertEqual(status, 0)
        first = json.loads(out)
        status, out, err = self.workq("claim", "One.", "--worker", "alice")
        self.assertEqual(status, 0)
        second = json.loads(out)
        self.assertEqual((second["task"], second["attempt"]),
                         (first["task"], first["attempt"]))
        self.assertIn(f"you already hold {first['task']}", err)
        self.assertEqual(len(self.queue.load().claims), 1)

    def test_a_worker_that_holds_another_task_is_refused_without_changes(self):
        self.tasks("- [ ] One.", "- [ ] Two.")
        old = self.hold("One.", worker="alice",
                        now=datetime.now(timezone.utc) - timedelta(minutes=30))
        before = self.tip()
        status, out, err = self.workq("claim", "Two.", "--worker", "alice")
        self.assertEqual((status, out), (3, ""))
        self.assertIn(f"you already hold {old.task}", err)
        self.assertEqual(self.tip(), before)
        self.assertEqual(self.queue.load().claims[old.task], old)


class FailedTaskTest(ChoosingTest):
    def paused_by(self, worker, text="Stuck."):
        claim = self.hold(text, worker=worker)
        self.queue.pause(claim.task, claim.attempt, "Could not finish.")
        self.queue.release(claim.task, MAINTAINER, "Try it again.")
        return claim

    def rejected_by(self, worker, text="Rejected.", *, pause=False):
        claim = self.hold(text, worker=worker)
        self.queue.submit(claim.task, claim.attempt, 7)
        self.queue.reject(claim.task, claim.attempt, 7, "Not right.", pause=pause)
        if pause:
            self.queue.release(claim.task, MAINTAINER, "Try it again.")
        return claim

    def test_a_random_claim_skips_a_task_this_worker_paused(self):
        self.tasks("- [ ] Stuck.")
        old = self.paused_by("alice")
        before = self.tip()
        status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("line 3, 'Stuck.': alice paused this task on an earlier attempt", err)
        self.assertEqual(self.tip(), before)

        # Naming it still works.
        status, out, err = self.workq("claim", "Stuck.", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        claim = json.loads(out)
        self.assertEqual(claim["text"], "Stuck.")
        self.assertNotEqual(claim["attempt"], old.attempt)

    def test_a_paused_task_does_not_enter_the_random_choice_for_its_worker(self):
        self.tasks("- [ ] Stuck.", "- [ ] Fresh.")
        self.paused_by("alice")
        with mock.patch.object(choosing.secrets, "choice", side_effect=lambda seq: seq[-1]) as pick:
            status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual([task.text for task in pick.call_args.args[0]], ["Fresh."])
        self.assertEqual(json.loads(out)["text"], "Fresh.")

    def test_a_random_claim_skips_a_task_this_worker_was_rejected_on(self):
        self.tasks("- [ ] Rejected.")
        old = self.rejected_by("alice")
        before = self.tip()
        status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("line 3, 'Rejected.': alice was rejected on an earlier attempt at this task",
                      err)
        self.assertEqual(self.tip(), before)

        # Naming it still works.
        status, out, err = self.workq("claim", "Rejected.", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        claim = json.loads(out)
        self.assertEqual(claim["text"], "Rejected.")
        self.assertNotEqual(claim["attempt"], old.attempt)

    def test_a_rejected_paused_task_is_skipped_as_rejected(self):
        self.tasks("- [ ] Rejected pause.")
        self.rejected_by("alice", "Rejected pause.", pause=True)
        status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((status, out), (3, ""))
        self.assertIn("alice was rejected on an earlier attempt at this task", err)

    def test_an_attempt_that_only_expired_does_not_count(self):
        self.tasks("- [ ] Expired.")
        old = self.hold("Expired.", worker="alice", expired=True)
        taken = self.queue.claim(self.queue.load(), old.heading, old.text, BASE, "bob",
                                 take_expired=True, target="trunk")
        self.queue.release(taken.task, MAINTAINER, "Free again.")
        status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual((status, err), (0, ""))
        claim = json.loads(out)
        self.assertEqual((claim["task"], claim["text"]), (old.task, "Expired."))
        self.assertNotEqual(claim["attempt"], taken.attempt)

    def test_other_workers_can_take_the_skipped_tasks(self):
        self.tasks("- [ ] Paused.", "- [ ] Rejected.")
        self.paused_by("alice", "Paused.")
        self.rejected_by("alice", "Rejected.")
        with mock.patch.object(choosing.secrets, "choice", side_effect=lambda seq: seq[0]):
            status, out, err = self.workq("claim", "--worker", "bob")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"], "Paused.")
        with mock.patch.object(choosing.secrets, "choice", side_effect=lambda seq: seq[0]):
            status, out, err = self.workq("claim", "--worker", "carol")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["text"], "Rejected.")


class OneClaimPerWorkerTest(ChoosingTest):
    def setUp(self):
        super().setUp()
        self.tasks("- [ ] One.", "- [ ] Two.")

    def ago(self, **kwargs):
        return datetime.now(timezone.utc) - timedelta(**kwargs)

    def assert_held(self, old, *, renewed):
        """Claim as alice, and check that she gets `old` back and nothing else changes."""
        before, others = self.tip(), self.queue.load().claims
        status, out, err = self.workq("claim", "--worker", "alice")
        self.assertEqual(status, 0)
        self.assertIn(f"you already hold {old.task}", err)
        self.assertIn("was renewed" if renewed else "cannot be renewed", err)
        claims = self.queue.load().claims
        self.assertEqual(out, claims[old.task].to_json())
        self.assertEqual(claims.keys(), others.keys())
        new = claims[old.task]
        self.assertEqual(new, replace(old, expires_at=new.expires_at,
                                      worker_version=new.worker_version,
                                      version_attempt=new.version_attempt))
        if renewed:
            self.assertIsNotNone(new.worker_version)
        else:
            self.assertIsNone(new.worker_version)
        if renewed:
            self.assertGreater(new.expires_at, old.expires_at)
        else:
            self.assertEqual(self.tip(), before)
        self.assertEqual(self.gh_calls(), [])

    def crash_after_claiming(self, now=None):
        """Claim as alice, but die after the push and before hearing what was claimed."""
        publish = Queue._publish

        def crash(*args):
            publish(*args)
            raise KeyboardInterrupt

        with mock.patch.object(Queue, "_publish", crash), self.assertRaises(KeyboardInterrupt):
            claim_task(self.repo, "alice", now=now)
        [claim] = self.queue.load().claims.values()
        return claim

    def test_a_crash_just_after_the_claim_was_pushed(self):
        self.assert_held(self.crash_after_claiming(self.ago(minutes=5)), renewed=True)

    def test_an_expired_claim_that_nobody_retook(self):
        self.assert_held(self.crash_after_claiming(self.ago(minutes=90)), renewed=True)

    def test_a_claim_past_its_deadline_is_returned_but_not_renewed(self):
        old = self.crash_after_claiming(LONG_AGO)
        self.assert_held(old, renewed=False)
        self.queue.release(old.task, old.attempt, "Out of time.")
        _, claim = claim_task(self.repo, "alice")
        self.assertNotEqual(claim.attempt, old.attempt)

    def test_a_claim_that_another_worker_has_retaken_is_not_held(self):
        old = self.crash_after_claiming(LONG_AGO)
        taken = self.queue.claim(self.queue.load(), old.heading, old.text, BASE, "bob",
                                 take_expired=True, target="trunk")
        found, claim = claim_task(self.repo, "alice")
        self.assertIsNotNone(found)
        self.assertNotEqual(claim.task, old.task)
        self.assertEqual(self.queue.load().claims[old.task], taken)

    def test_a_claim_retaken_while_it_is_being_renewed_is_not_held(self):
        self.tasks("- [ ] For renew.", "- [ ] For _publish.", "- [ ] Three.", "- [ ] Four.")
        # Before the renewal checks who holds the task, and between that check and its push.
        for method, error, other in (("renew", NotOwner, "Four."),
                                     ("_publish", LostRace, "Three.")):
            with self.subTest(method):
                worker = f"alice-{method}"
                old = self.hold(f"For {method}.", worker=worker, now=self.ago(minutes=90))
                original, rivals, lost = getattr(Queue, method), ["bob"], []

                def interrupted(queue, *args, **kwargs):
                    if rivals:
                        rival = rivals.pop()
                        self.queue.claim(self.queue.load(), old.heading, old.text, BASE, rival,
                                         take_expired=True, target="trunk")
                    return original(queue, *args, **kwargs)

                with (mock.patch.object(Queue, method, interrupted),
                      mock.patch.object(choosing.secrets, "choice",
                                        side_effect=lambda seq: seq[-1])):
                    _, claim = claim_task(self.repo, worker, on_lost_race=lost.append)
                self.assertEqual([type(each) for each in lost], [error])
                self.assertEqual(claim.text, other)
                self.assertEqual(self.queue.load().claims[old.task].worker, "bob")

    def test_a_held_claim_is_found_when_the_target_offers_no_work(self):
        old = self.crash_after_claiming(self.ago(minutes=5))
        for content in ('{"target": null}', '{"target": "missing"}'):
            with self.subTest(content):
                self.config(content)
                self.assert_held(old, renewed=True)
                old = self.queue.load().claims[old.task]
                old = self.write(old, expires_at=old.expires_at - timedelta(minutes=5))

    def test_of_several_claims_one_that_can_be_renewed_comes_first(self):
        for task, now in (("wq-0000000a", LONG_AGO), ("wq-0000000b", None)):
            self.hold(task, task=task, worker="alice", now=now)
        _, claim = claim_task(self.repo, "alice")
        self.assertEqual(claim.task, "wq-0000000b")

    def test_finished_records_are_not_held(self):
        self.tasks("- [ ] One.", "- [ ] Two.", "- [ ] Three.")
        self.write(self.hold("One.", worker="alice"), state="submitted", pr=7)
        self.write(self.hold("Two.", worker="alice"), state="paused", reason="Stuck.")
        _, claim = claim_task(self.repo, "alice")
        self.assertEqual(claim.text, "Three.")


class HolderCommandTest(ChoosingTest):
    def setUp(self):
        super().setUp()
        self.claim = self.hold("Task.")

    def record(self):
        return self.queue.load().claims[self.claim.task]

    def test_a_worker_that_does_not_hold_the_task_is_refused(self):
        before = self.tip()
        for args in (["renew"], ["pause", "--reason", "x"], ["release", "--reason", "x"]):
            status, out, err = self.workq(args[0], self.claim.task, "--attempt", "at-00000000",
                                          *args[1:])
            self.assertEqual((status, out), (1, ""))
            self.assertIn("belongs to", err)
        self.assertEqual(self.tip(), before)

    def test_the_maintainer_can_pause_and_release_a_task_in_any_state(self):
        self.write(self.claim, state="submitted", pr=7)
        for command, state in (("pause", "paused"), ("release", "released")):
            status, out, _ = self.workq(command, self.claim.task, "--maintainer",
                                        "--reason", "Closed PR 7.")
            self.assertEqual(status, 0)
            self.assertEqual((self.record().state, self.record().reason), (state, "Closed PR 7."))
            self.assertEqual(out, self.record().to_json())

    def test_who_and_why_must_be_given(self):
        for args in (["--reason", "x"], ["--maintainer"], ["--maintainer", "--reason", " "],
                     ["--maintainer", "--attempt", "at-00000000", "--reason", "x"]):
            with self.subTest(args), self.assertRaises(SystemExit):
                self.workq("release", self.claim.task, *args)

    def interrupt(self, change):
        """Run `change` just before the next push to the queue."""
        publish, pending = Queue._publish, [change]

        def interrupted(queue, *args):
            if pending:
                pending.pop()()
            return publish(queue, *args)
        return mock.patch.object(Queue, "_publish", interrupted)

    def test_a_change_that_loses_a_race_to_another_task_is_made_again(self):
        with self.interrupt(lambda: self.hold("Another.")):
            status, _, _ = self.workq("renew", self.claim.task, "--attempt", self.claim.attempt,
                                      "--lease", "120")
        self.assertEqual(status, 0)
        self.assertGreater(self.record().expires_at, self.claim.expires_at)
        with self.interrupt(lambda: self.hold("A third.")):
            status, _, _ = self.workq("release", self.claim.task, "--maintainer", "--reason", "x")
        self.assertEqual((status, self.record().state), (0, "released"))

    def test_the_maintainer_looks_again_if_the_task_itself_changed(self):
        with self.interrupt(
                lambda: self.queue.submit(self.claim.task, self.claim.attempt, 7)):
            status, _, err = self.workq("release", self.claim.task, "--maintainer",
                                        "--reason", "x")
        self.assertEqual((status, self.record().state), (1, "submitted"))
        self.assertIn("just changed", err)


if __name__ == "__main__":
    unittest.main()
