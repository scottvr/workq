"""Check that focused tests notice small mistakes in the claim workflow.

Run with ``python3 -m tests.mutants [-j JOBS]``. Each mutation gets a fresh temporary copy of
the repository; the checkout this command was started from is never edited.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Mutation:
    file: str
    before: str
    after: str
    tests: tuple[str, ...]
    why: str


MUTATIONS = (
    Mutation("workq/claims.py", 'if held.state in ("submitted", "paused"):',
             'if held.state in ("submitted", "paused", "released"):',
             ("tests.test_claims.ClaimRulesTest.test_who_may_take_a_task_in_each_state",),
             "released records must be claimable"),
    Mutation("workq/claims.py", 'if held.state == "claimed" and not held.expired(now):',
             'if held.state == "claimed" and held.expired(now):',
             ("tests.test_claims.ClaimRulesTest.test_who_may_take_a_task_in_each_state",),
             "an unexpired claim must not be taken over"),
    Mutation("workq/claims.py", 'if held.state == "claimed" and not take_expired:',
             'if held.state == "claimed" and take_expired:',
             ("tests.test_claims.ClaimRulesTest.test_who_may_take_a_task_in_each_state",),
             "expired claims require the caller to check for a PR"),
    Mutation("workq/claims.py", "expires_at=now + min(lease, deadline)",
             "expires_at=now + max(lease, deadline)",
             ("tests.test_claims.DeadlineRulesTest.test_the_lengths_are_parameters",),
             "a lease cannot extend past the deadline"),
    Mutation("workq/claims.py", "if now >= claim.deadline:", "if now > claim.deadline:",
             ("tests.test_claims.DeadlineRulesTest.test_a_stuck_worker_that_keeps_renewing_loses_the_task",),
             "renewal is refused at the deadline"),
    Mutation("workq/claims.py", 'if attempt is not MAINTAINER:', "if False:",
             ("tests.test_claims.ClaimRulesTest.test_a_worker_whose_expired_claim_was_retaken_can_change_nothing",),
             "only the current attempt may change a claim"),
    Mutation("workq/claims.py", "if type(pr) is not int or pr < 1:\n        raise ValueError(f\"not a pull request number: {pr!r}\")\n    claim = snapshot.held(task, attempt)",
             "if type(pr) is not int or pr < 0:\n        raise ValueError(f\"not a pull request number: {pr!r}\")\n    claim = snapshot.held(task, attempt)",
             ("tests.test_claims.ClaimRulesTest.test_a_pull_request_number_must_be_positive",),
             "pull request numbers must be positive integers"),
    Mutation("workq/choosing.py", "if not claim.expired(now):", "if claim.expired(now):",
             ("tests.test_choosing.SurveyTest.test_the_state_of_a_record_decides",),
             "an active lease must reserve its task"),
    Mutation("workq/choosing.py", "if hold is None or hold.allows(worker):",
             "if hold is None:",
             ("tests.test_holds.HoldTest.test_hold_reservation_beats_random_choice",),
             "the named worker must be allowed through a hold"),
    Mutation("workq/choosing.py", "chosen = secrets.choice(reserved or found.eligible)",
             "chosen = secrets.choice(found.eligible)",
             ("tests.test_holds.HoldTest.test_hold_reservation_beats_random_choice",),
             "a reserved task goes first to its held worker"),
    Mutation("workq/choosing.py", "if len(matches) > 1:\n                    places = ",
             "if len(matches) > 2:\n                    places = ",
             ("tests.test_choosing.ChosenTaskTest.test_two_boxes_with_the_same_whole_text_are_still_refused",),
             "ambiguous names must not choose one box"),
    Mutation("workq/choosing.py", "else:\n                if not found.eligible:\n                    return found, None\n                reserved =",
             "else:\n                if found.eligible:\n                    return found, None\n                reserved =",
             ("tests.test_choosing.ClaimCommandTest.test_nothing_eligible_gives_a_reason_for_each_unchecked_box",),
             "an empty eligible list must not be randomly selected from"),
    Mutation("workq/choosing.py", "change_config=change)", "change_config=None)",
             ("tests.test_holds.HoldTest.test_a_hold_ends_when_the_task_is_claimed",),
             "claiming a held task removes its hold"),
    Mutation("workq/choosing.py", 'if claim.state == "submitted":\n        return f"{claim.task} is submitted as PR {claim.pr}"',
             'if claim.state == "paused":\n        return f"{claim.task} is submitted as PR {claim.pr}"',
             ("tests.test_choosing.SurveyTest.test_the_state_of_a_record_decides",),
             "submitted tasks cannot be claimed"),
    Mutation("workq/holds.py", 'return worker == self.worker or worker.startswith(self.worker + "-")',
             'return worker == self.worker or worker.startswith(self.worker)',
             ("tests.test_holds.HoldTest.test_a_hold_matches_names_with_a_dash_and_nothing_else",),
             "worker IDs need a dash boundary after the held name"),
    Mutation("workq/holds.py", "return list(task.heading) == list(self.heading) and task.text == self.text",
             "return list(task.heading) == list(self.heading) and task.text != self.text",
             ("tests.test_holds.HoldTest.test_a_hold_reserves_a_task_for_the_worker_and_its_sub_ids",),
             "a hold matches the task text it recorded"),
    Mutation("workq/holds.py", "return [hold for hold in parse_holds(config) if hold.expires_at > now]",
             "return [hold for hold in parse_holds(config) if hold.expires_at < now]",
             ("tests.test_holds.HoldTest.test_a_hold_ends_when_its_time_is_up",),
             "unexpired holds remain active"),
    Mutation("workq/holds.py", "if holds:\n        updated[FIELD]", "if not holds:\n        updated[FIELD]",
             ("tests.test_holds.HoldTest.test_a_hold_reserves_a_task_for_the_worker_and_its_sub_ids",),
             "a nonempty hold list is written to config"),
    Mutation("workq/holds.py", "if existing is not None:", "if False:",
             ("tests.test_holds.HoldTest.test_holding_claimed_finished_or_already_held_is_refused",),
             "a task cannot receive a second active hold"),
    Mutation("workq/holds.py", "if claim is not None and claim.state != \"released\":",
             "if claim is not None and claim.state == \"released\":",
             ("tests.test_holds.HoldTest.test_holding_claimed_finished_or_already_held_is_refused",),
             "claimed, submitted, and paused tasks cannot be held"),
    Mutation("workq/submitting.py", 'claim.state == "submitted"', 'claim.state != "submitted"',
             ("tests.test_submitting.RunAgainTest.test_again_after_it_succeeded",),
             "a recorded submission is idempotent"),
    Mutation("workq/submitting.py", "if pull and pull.base != target:", "if pull and pull.base == target:",
             ("tests.test_submitting.RefusalTest.test_a_pull_request_into_another_branch",),
             "an existing PR must target the claimed branch"),
    Mutation("workq/submitting.py", 'if pull and pull.state == "merged":',
             'if pull and pull.state == "closed":',
             ("tests.test_submitting.RunAgainTest.test_a_pull_request_merged_before_it_was_recorded",),
             "a merged PR can finish recording without a second PR"),
    Mutation("workq/submitting.py", "if not pull:\n        conflicts = checkout.conflicts_with",
             "if pull:\n        conflicts = checkout.conflicts_with",
             ("tests.test_submitting.ConflictTest.test_a_conflict_names_the_files_and_changes_nothing",),
             "a new PR is checked for conflicts before submission"),
    Mutation("workq/submitting.py", "if branch != claim.branch:", "if branch == claim.branch:",
             ("tests.test_submitting.RefusalTest.test_a_checkout_that_does_not_hold_the_result",),
             "submission runs only on the attempt branch"),
    Mutation("workq/submitting.py", "if self._run(\"merge-base\", \"--is-ancestor\", claim.base, \"HEAD\").returncode:",
             "if not self._run(\"merge-base\", \"--is-ancestor\", claim.base, \"HEAD\").returncode:",
             ("tests.test_submitting.RefusalTest.test_a_result_branch_with_other_commits_is_not_overwritten",),
             "the attempt must descend from its recorded base"),
    Mutation("workq/claims.py", 'self._run("push", "--quiet", self.remote, f"{commit}:refs/heads/{self.branch}")',
             'self._run("push", "--quiet", "--force", self.remote, f"{commit}:refs/heads/{self.branch}")',
             ("tests.test_claims.GitRaceTest.test_two_claims_of_one_task_from_one_tip_have_one_winner",),
             "a claim push must not overwrite another worker's queue update"),
    Mutation("workq/claims.py", 'if tip != snapshot.tip:\n                raise LostRace(f"the queue changed before {changed} could be updated")\n            if _collision_refusal',
             'if tip != snapshot.tip:\n                return\n            if _collision_refusal',
             ("tests.test_claims.GitRaceTest.test_two_claims_of_one_task_from_one_tip_have_one_winner",),
             "a changed queue must report a lost race, not success"),
    Mutation("workq/submitting.py", "queue.load().held(task, attempt)  # the push may have taken a while",
             "pass  # mutation: skip checking that the attempt still owns the task",
             ("tests.test_submitting.RefusalTest.test_a_task_reassigned_while_the_result_was_pushed",),
             "submission rechecks ownership after pushing the result branch"),
    Mutation("workq/choosing.py", "deadline=deadline, take_expired=True, now=now,",
             "deadline=deadline, take_expired=False, now=now,",
             ("tests.test_choosing.ClaimCommandTest.test_an_expired_claim_is_retaken_under_the_same_id",),
             "the caller may take an expired claim after checking for an open PR"),
)


def _run_tests(copy, tests, timeout):
    env = {**os.environ, "PYTHONPATH": str(copy)}
    command = [sys.executable, "-m", "unittest", *tests]
    try:
        result = subprocess.run(command, cwd=copy, env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=timeout)
    except subprocess.TimeoutExpired as error:
        output = error.stdout or ""
        if isinstance(output, bytes):
            output = output.decode(errors="replace")
        return None, output + "\nfocused tests timed out"
    return result.returncode, result.stdout


def _run_one(number, mutation, source_root, timeout):
    original = source_root / mutation.file
    source = original.read_text(encoding="utf-8")
    count = source.count(mutation.before)
    heading = f"{number:02d}. {mutation.file}: {mutation.why}"
    details = f"    replaces {mutation.before!r}\n    tests: {', '.join(mutation.tests)}"
    if count != 1:
        return number, "OUT OF DATE", heading + "\n" + details + f"\n    matches: {count}"

    with tempfile.TemporaryDirectory(prefix="workq-mutant-") as directory:
        copy = Path(directory) / "repo"
        shutil.copytree(source_root, copy,
                        ignore=shutil.ignore_patterns(".git", ".workers", "__pycache__", ".venv"))
        path = copy / mutation.file
        baseline_status, baseline_output = _run_tests(copy, mutation.tests, timeout)
        if baseline_status != 0:
            return number, "ERROR", heading + "\n" + details + (
                "\n    focused test failed before mutation:\n" + baseline_output.strip())
        path.write_text(source.replace(mutation.before, mutation.after, 1), encoding="utf-8",
                        newline="\n")
        status, output = _run_tests(copy, mutation.tests, timeout)
        if status is None:
            return number, "ERROR", heading + "\n" + details + "\n    " + output.strip()

    output = output.strip()
    caught = status != 0
    report = heading + "\n" + details + f"\n    result: {'CAUGHT' if caught else 'NOT CAUGHT'}"
    if not caught and output:
        report += "\n" + "\n".join("    " + line for line in output.splitlines())
    return number, "CAUGHT" if caught else "NOT CAUGHT", report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-j", "--jobs", type=int, default=1,
                        help="how many mutations to test at a time (default: %(default)s)")
    parser.add_argument("--timeout", type=int, default=180,
                        help="seconds allowed for each focused test run")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    root = Path(__file__).resolve().parent.parent
    baseline_tests = sorted({test for mutation in MUTATIONS for test in mutation.tests})
    with tempfile.TemporaryDirectory(prefix="workq-mutants-baseline-") as directory:
        baseline = Path(directory) / "repo"
        shutil.copytree(root, baseline,
                        ignore=shutil.ignore_patterns(".git", ".workers", "__pycache__", ".venv"))
        status, output = _run_tests(baseline, baseline_tests, args.timeout)
    if status != 0:
        print("ERROR: focused tests failed on an unchanged copy; no mutations were run")
        print(output)
        return 2
    print(f"Baseline passed: {len(baseline_tests)} focused test cases on an unchanged copy.")
    outcomes = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(_run_one, number, mutation, root, args.timeout)
                   for number, mutation in enumerate(MUTATIONS, 1)]
        for future in as_completed(futures):
            outcomes.append(future.result())
    outcomes.sort()
    for _, _, report in outcomes:
        print(report)
    counts = {state: sum(outcome[1] == state for outcome in outcomes)
              for state in ("CAUGHT", "NOT CAUGHT", "OUT OF DATE", "ERROR")}
    print("\n" + ", ".join(f"{name.lower().replace('_', ' ')}: {count}"
                         for name, count in counts.items()))
    return 1 if counts["NOT CAUGHT"] or counts["OUT OF DATE"] or counts["ERROR"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
