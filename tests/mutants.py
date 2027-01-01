"""Check that focused tests notice small mistakes in the claim workflow.

Run with ``python3 -m tests.mutants [-j JOBS] [--file FILE ...]``. Each mutation gets a fresh
temporary copy of the repository; the checkout this command was started from is never edited.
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
    Mutation("workq/choosing.py", "claim.attempt in submitted and not claim.handed_over",
             "claim.attempt in submitted",
             ("tests.test_handing_over.HandingOverTest.test_it_is_not_a_rejection_of_the_first_worker",),
             "handing a task over is not a rejection"),
    Mutation("workq/who.py", 'return ("handed-over" if claim.handed_over else "rejected"), False',
             'return ("handed-over" if claim.handed_over else "rejected"), True',
             ("tests.test_who.ListTest.test_a_maintainer_is_not_taken_for_the_worker",),
             "a rejection is not something the worker did"),
    Mutation("workq/who.py", "own = own and claimed_by.get(claim.attempt, change.email) == change.email",
             "own = own",
             ("tests.test_who.ListTest.test_whoever_stopped_a_running_attempt_is_told_by_the_commit",),
             "a maintainer who pauses a running attempt is not its worker"),
    Mutation("workq/who.py", 'if "merged" in states:', "if False:",
             ("tests.test_who.HoldsTest.test_a_merged_result_is_no_longer_held_and_a_closed_one_says_so",),
             "nobody holds a task whose result was merged"),
    Mutation("workq/merging.py", "if merge_commit and not pulls.allows_merge_commits():",
             "if False:",
             ("tests.test_merge.MergeCommitTest.test_a_repo_without_merge_commits_is_refused",),
             "a merge commit is refused where the repo does not allow one"),
    Mutation("workq/check_wait.py", "if head != commit:", "if False:",
             ("tests.test_check_wait.WaitTest.test_a_changed_head_stops_it",),
             "waiting stops when the head changes"),
    Mutation("workq/check_wait.py", 'if mergeable == "CONFLICTING":', "if False:",
             ("tests.test_check_wait.WaitTest.test_a_conflict_stops_it",),
             "waiting stops when the branch conflicts"),
    Mutation("workq/check_wait.py", "            if failed:\n", "            if False:\n",
             ("tests.test_check_wait.WaitTest.test_a_failed_check_stops_it_while_others_still_run",),
             "waiting stops at a failed check"),
    Mutation("workq/check_wait.py", "not checks and monotonic() - began < UNREPORTED", "False",
             ("tests.test_check_wait.WaitTest.test_without_checks_it_gives_github_time_to_report_one",),
             "checks that are not reported yet are waited for"),
    Mutation("workq/check_wait.py", "elif not checks or names == done:", "else:",
             ("tests.test_check_wait.WaitTest.test_a_check_reported_after_the_others_is_waited_for",),
             "a check reported after the others is waited for"),
    Mutation("workq/publishing.py", "pulls.merge(number, commit)", "pulls.merge(number)",
             ("tests.test_publishing.PublishTest."
              "test_wait_merges_once_the_checks_are_done_or_leaves_the_pull_request_open",),
             "a publication waited for is merged only at the head that was checked"),
    Mutation("workq/github.py", 'method = "--merge" if merge_commit else "--squash"',
             'method = "--squash"',
             ("tests.test_merge.MergeCommitTest.test_merges_the_exact_commit_after_passing_checks",),
             "asking for a merge commit must never squash"),
    Mutation("workq/claims.py", 'if held.state == "paused" or held.state == "submitted" and not taken:',
             'if held.state in ("paused", "released") or held.state == "submitted" and not taken:',
             ("tests.test_claims.ClaimRulesTest.test_who_may_take_a_task_in_each_state",),
             "released records must be claimable"),
    Mutation("workq/claims.py", 'if held.state == "paused" or held.state == "submitted" and not taken:',
             'if held.state == "paused":',
             ("tests.test_taking_over.TakingOverTest.test_two_cannot_both_take_it",
              "tests.test_claims.ClaimRulesTest.test_who_may_take_a_task_in_each_state"),
             "a submitted task is only taken over when its request is unanswered"),
    Mutation("workq/choosing.py", "offer.claim.worker != worker", "offer.claim.worker",
             ("tests.test_taking_over.TakingOverTest."
              "test_without_a_name_only_a_worker_whose_operator_allows_it_takes_it",),
             "the first worker does not take over their own task"),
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
    Mutation("workq/choosing.py", "change_config=change, worker_version", "change_config=None, worker_version",
             ("tests.test_holds.HoldTest.test_a_hold_ends_when_the_task_is_claimed",),
             "claiming a held task removes its hold"),
    Mutation("workq/choosing.py", 'if claim.state == "submitted":\n        reason = f"{claim.task} is submitted as PR {claim.pr}"',
             'if claim.state == "paused":\n        reason = f"{claim.task} is submitted as PR {claim.pr}"',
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
    Mutation("workq/submitting.py", "if answers != revision.id:", "if answers is None:",
             ("tests.test_revising.RevisingTest."
              "test_an_older_id_does_not_answer_a_newer_request",),
             "an older ID must not answer a newer change request"),
    Mutation("workq/submitting.py", "if answers != revision.id:",
             "if answers not in (None, revision.id):",
             ("tests.test_revising.RevisingTest."
              "test_submit_shows_an_open_request_and_changes_nothing_unless_it_is_named",),
             "a submit that names no change request must not answer one"),
    Mutation("workq/claims.py", "if revision_id is not None and claim.revise.id != revision_id:",
             "if False:",
             ("tests.test_revising.RevisingTest.test_a_new_request_during_submit_is_left_pending",),
             "a change request that arrives during a submit stays open"),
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
    # Minimum versions.
    Mutation("workq/floors.py", '_numbers(release) >= _numbers(floor)',
             'release >= floor',
             ("tests.test_floors.ComparingTest."
              "test_versions_are_compared_as_numbers",),
             'versions are compared as numbers, not as text'),
    Mutation("workq/versioning.py", 'or claim.version_attempt != claim.attempt):',
             'or False):',
             ("tests.test_floors.ComparingTest."
              "test_only_a_version_of_this_attempt_counts",),
             'a version that another attempt reported does not count'),
    Mutation("workq/choosing.py", '        _apply_floors(found, worker_version)\n',
             '',
             ("tests.test_floors.ClaimingTest."
              "test_an_older_copy_passes_over_it_and_a_newer_one_takes_it",),
             'an older copy may not claim a task that asks for a newer one'),
    Mutation("workq/choosing.py", '[unmet.get(task.line), *unread]',
             '[unmet.get(task.line)]',
             ("tests.test_floors.ClaimingTest."
              "test_an_unreadable_line_stops_claims_of_that_task_only",),
             'a line that cannot be read stops claims of its task'),
    Mutation("workq/merging.py", '            note(f"warning: {warning}")',
             '            raise CannotMerge(warning)',
             ("tests.test_floors.MergeTest."
              "test_an_older_worker_gives_a_warning_and_the_merge_goes_through",),
             'an older worker gives a warning and does not stop a merge'),
    Mutation("workq/publishing.py", 'in floors.unreadable(task) + floors.misplaced(task)\n',
             'in []\n',
             ("tests.test_floors.PublishTest."
              "test_lines_that_do_not_work_are_named_and_a_good_one_is_published",),
             'a line that would not work is not published'),
    Mutation("workq/handing_over.py", "since = max(since, pinned[claim.task])", "pass",
             ("tests.test_takeover_pin.PinnedOfferTest.test_it_is_not_offered_before_the_date",),
             "a pinned task is not offered before its date"),
    # Publishing rules.
    Mutation("workq/templates.py", "if number and (tasklib._NEEDS.match(line) or tasklib._FLOOR.match(line)):",
             "if False:",
             ("tests.test_templates.TemplatePublishTest."
              "test_a_needs_line_is_not_what_follows_a_label",),
             "a Needs line does not fill in the label above it"),
    Mutation("workq/templates.py", "& set(template.box_hints):", "& set():",
             ("tests.test_templates.TemplatePublishTest."
              "test_the_hint_of_the_box_itself_may_not_stay",),
             "the hint of the box itself may not stay"),
    Mutation("workq/templates.py", "if _after_a_step(task, offset):\n            errors",
             "if False:\n            errors",
             ("tests.test_templates.TemplatePublishTest."
              "test_a_label_after_the_last_step_is_refused",),
             "a line after the steps is refused, because it becomes part of a step"),
    Mutation("workq/templates.py", "elif set(_comments(body)) & set(template.labels[name]):",
             "elif False:",
             ("tests.test_templates.TemplatePublishTest."
              "test_missing_empty_and_hinted_lines_are_named_for_every_box",),
             "a hint left in a task is refused"),
    Mutation("workq/templates.py", "if name not in found and not template.optional(name)]",
             "if False]",
             ("tests.test_templates.TemplatePublishTest."
              "test_missing_empty_and_hinted_lines_are_named_for_every_box",),
             "a required line may not be left out"),
    Mutation("workq/standing.py", "if len(lines) > LIMIT:", "if False:",
             ("tests.test_standing.StandingOrdersTest."
              "test_a_long_text_is_cut_and_says_where_the_rest_is",),
             "a long text of standing orders is cut"),
    Mutation("workq/standing.py", "lines = safe_body(text.expandtabs(4))", "lines = (text)",
             ("tests.test_standing.StandingOrdersTest."
              "test_they_are_printed_safely",),
             "standing orders are printed safely"),
    Mutation("workq/leads.py", "if not lead.includes(name):", "if False:",
             ("tests.test_leads.LeadTest."
              "test_somebody_else_is_refused_by_every_command_and_nothing_changes",),
             "somebody who is not a lead is refused"),
    Mutation("workq/leads.py", "if lead.errors:", "if False:",
             ("tests.test_leads.LeadTest."
              "test_a_wrong_list_refuses_even_a_lead_and_says_how_to_repair_it",),
             "a wrong list of leads refuses"),
    Mutation("workq/settings.py", "return login.casefold() in", "return login in",
             ("tests.test_leads.LeadTest."
              "test_a_lead_is_let_through_whatever_the_case",),
             "logins are compared without regard to case"),
    Mutation("workq/settings.py", 'server, files = self.operator_values.get("server", ""), [self.operator_file]',
             'server, files = self.values["server"], [self.operator_file]',
             ("tests.test_settings.SettingsTest."
              "test_a_chat_with_a_password_must_be_where_the_operators_file_says",),
             "a chat with a password needs the server in the operator's file"),
    Mutation("workq/settings.py", 'and self.values[key] != own[key]]',
             'and False]',
             ("tests.test_announcing.NewsTest."
              "test_a_repo_file_that_changes_after_the_yes_does_not_get_the_password",),
             "a changed repo file does not get the password"),
    Mutation("workq/settings.py", 'own = {**_PASSWORD_DEFAULTS, **self.operator_values}',
             'own = {**self.values, **self.operator_values}',
             ("tests.test_settings.SettingsTest."
              "test_a_chat_with_a_password_must_be_where_the_operators_file_says",),
             "a port or tls that the operator leaves out counts as TLS on its port"),
    Mutation("workq/settings.py", 'if not self.values["password_env"] or self.missing_yes():',
             'if self.missing_yes():',
             ("tests.test_announcing.NewsTest."
              "test_without_a_password_the_repos_address_still_overrules_the_operators",),
             "a chat without a password is not checked against the operator's address"),
    Mutation("workq/settings.py", 'elif key == "webhook_env" and not operator:',
             'elif False:',
             ("tests.test_discord.CommandTest."
              "test_webhook_env_in_the_repos_file_is_an_error",),
             "webhook_env in the repo's file says where it belongs"),
    Mutation("workq/settings.py", "_WEBHOOK.sub(_HIDDEN, text)", "text",
             ("tests.test_discord.CommandTest."
              "test_a_webhook_url_in_either_file_is_an_error_and_is_not_repeated",),
             "a webhook URL in a settings file is not repeated"),
    Mutation("workq/discord.py", '"allowed_mentions": {"parse": []},', "",
             ("tests.test_discord.PostTest.test_one_request_that_notifies_nobody",),
             "a message on Discord notifies nobody"),
    Mutation("workq/discord.py", "send_at = clock() + seconds", "send_at = clock() + announcing.GAP",
             ("tests.test_discord.AnnounceTest."
              "test_it_waits_as_long_as_it_is_told_and_leaves_nothing_out",),
             "the announcer waits as long as Discord says"),
    Mutation("workq/commands/watch.py", 'if target.password and not target.tls:',
             'if False:',
             ("tests.test_announcing.NewsTest."
              "test_a_password_goes_out_without_tls_only_if_the_operator_says_so_and_with_a_warning",),
             "a password without TLS gives a warning"),
    Mutation("workq/settings.py", "if len(channel) <= CHANNEL_LIMIT:", "if True:",
             ("tests.test_settings.SettingsTest."
              "test_a_name_of_more_than_64_characters_is_an_error_and_is_not_cut",),
             "a default channel name that is too long is an error"),
    Mutation("workq/settings.py", 'chat.speaks_irc() and chat.sources["channel"] == "default"]',
             "chat.speaks_irc()]",
             ("tests.test_settings.SettingsTest."
              "test_a_channel_in_the_settings_overrides_the_name_of_the_repo",),
             "a channel in the settings overrides the name of the repo"),
    Mutation("workq/settings.py", "_worker(display, {} if errors else values, errors)",
             "_worker(display, values, errors)",
             ("tests.test_worker_settings.ParsingTest."
              "test_a_wrong_value_is_an_error_and_leaves_no_command",),
             "a wrong [worker] leaves no command"),
    Mutation("workq/settings.py", "            if operator:\n                _parse_worker(",
             "            if True:\n                _parse_worker(",
             ("tests.test_worker_settings.WorkerSettingsTest."
              "test_a_table_in_the_repos_file_is_an_error_and_is_not_used",),
             "[worker] in a repo's file is an error"),
    Mutation("workq/settings.py", "if start < end else now >= start or now < end", "",
             ("tests.test_worker_settings.ParsingTest."
              "test_hours_include_their_start_and_not_their_end_also_across_midnight",),
             "hours can go across midnight"),
    Mutation("workq/publishing.py", "if merged_pull:", "if False:",
             ("tests.test_publishing.PublishTest."
              "test_merge_merges_the_pull_request_or_leaves_it_open_on_refusal",),
             "a merged publication is reported, not published a second time"),
    Mutation("workq/publishing.py", "if item.task.text in existing_by_text:", "if False:",
             ("tests.test_publishing.PublishTest."
              "test_a_retry_does_not_open_a_duplicate_after_the_target_moved",),
             "a task already on the target or in COMPLETED.md is refused"),
    Mutation("workq/publishing.py", "if item.task.text in seen_text:", "if False:",
             ("tests.test_publishing.PublishTest.test_duplicates_within_one_file_are_refused",),
             "the same task cannot be published twice in one file"),
    Mutation("workq/publishing.py", "if closed_pull and not open_pull:", "if False:",
             ("tests.test_publishing.PublishTest."
              "test_a_closed_pull_request_is_refused_instead_of_publishing_again",),
             "a closed publication pull request is not silently replaced"),
    Mutation("workq/publishing.py", "if open_pull and open_pull.base != target:", "if False:",
             ("tests.test_publishing.PublishTest."
              "test_an_open_pull_request_to_another_base_is_refused",),
             "an existing open publication PR must target the right branch"),
    Mutation("workq/publishing.py", "if target is None:", "if False:",
             ("tests.test_publishing.PublishTest.test_a_null_target_says_so_and_changes_nothing",),
             "a null target publishes nothing and says why"),

    # Sprint rules.
    Mutation("workq/sprints.py", "_check_delivery_base(queue, base, head)", "pass",
             ("tests.test_sprints.NoGapTest.test_deliver_rechecks_after_waiting",),
             "the delivery contains the default branch after waiting for checks"),
    Mutation("workq/sprints.py",
             'if claim.target == branch and claim.state in ("claimed", "submitted")',
             'if claim.target == branch and claim.state in ("claimed",)',
             ("tests.test_sprints.CloseTest."
              "test_it_waits_for_unfinished_claims_and_takes_no_new_ones",),
             "submitted claims wait for their review before a sprint closes"),
    Mutation("workq/sprints.py", "and not pulls.merged(claim)]", "and pulls.merged(claim)]",
             ("tests.test_sprints.CloseTest.test_it_opens_one_pull_request_and_merges_nothing",),
             "a merged result does not count as unfinished work"),
    Mutation("workq/sprints.py", 'if "open" in delivery:\n        waiting.pr = delivery["open"]',
             'if False:\n        waiting.pr = delivery["open"]',
             ("tests.test_sprints.EndTest.test_it_refuses_while_the_delivery_pull_request_is_open",),
             "an open delivery PR blocks ending sprint work"),
    Mutation("workq/sprints.py", "if left or waiting.pr and not waiting.unfinished:",
             "if left:",
             ("tests.test_sprints.NoGapTest."
              "test_the_new_sprint_starts_at_the_head_of_the_delivery_and_takes_claims",),
             "the next sprint may open while the delivery is open"),
    Mutation("workq/sprints.py", 'if state == "open":\n        raise SprintError(f"PR {number}, which delivers {after[\'sprint\']}, is still open',
             'if state == "never":\n        raise SprintError(f"PR {number}, which delivers {after[\'sprint\']}, is still open',
             ("tests.test_sprints.NoGapTest."
              "test_it_waits_for_the_delivery_before_syncing_or_closing",),
             "the next sprint does not close before the last delivery is settled"),
    Mutation("workq/sprints.py", "return _contains(repo, head, base)", "return False",
             ("tests.test_sprints.NoGapTest."
              "test_after_a_squash_only_what_changed_since_conflicts",),
             "a squashed delivery is made up for"),
    Mutation("workq/sprints.py", "if status:\n                raise SprintError(",
             "if not status:\n                raise SprintError(",
             ("tests.test_sprints.CloseTest."
              "test_changes_on_the_default_branch_are_merged_and_tested",),
             "passing tests let a sprint close, failing tests stop it"),
    Mutation("workq/sprints.py", "if merged.returncode:", "if False:",
             ("tests.test_sprints.CloseTest.test_a_conflict_is_left_to_the_maintainer",),
             "a merge conflict stops sprint delivery and names the files"),
    Mutation("workq/sprints.py", "if missing:", "if False:",
             ("tests.test_sprints.OpenTest.test_everything_is_checked_before_anything_changes",),
             "a missing ruleset protection stops opening a sprint"),

    # Review rules.
    Mutation("workq/reviewing.py",
             "        if code == 0:\n            info[\"merge\"] = Merge(True, [])\n        else:",
             "        if code == 0 or True:\n            info[\"merge\"] = Merge(True, [])\n        else:",
             ("tests.test_review.ReviewTest.test_a_conflict_is_reported",),
             "a conflicting pull request is never called clean"),
    Mutation("workq/reviewing.py",
             'checks = [{"name": check.name, "result": check.result, "url": check.url}',
             'checks = [{"name": check.name, "result": "SUCCESS", "url": check.url}',
             ("tests.test_review.ReviewTest.test_a_failed_check_is_reported",),
             "the report keeps a failed check's result instead of showing success"),
    Mutation("workq/reviewing.py", "return target_time > earliest", "return target_time < earliest",
             ("tests.test_review.ReviewTest.test_target_moved_since_the_checks_ran",),
             "a target commit newer than the checks is reported as moved"),
    Mutation("workq/reviewing.py",
             "if core is not None and core.fork:\n        return None",
             "if False:\n        return None",
             ("tests.test_review.ReviewTest.test_a_fork_fetches_its_pull_ref_and_is_not_matched_to_a_claim",),
             "a fork pull request is not matched to a task claim"),
    Mutation("workq/reviewing.py",
             "return Counter(_box_signature(box) for box in base) != Counter(\n        _box_signature(box) for box in head)",
             "return False",
             ("tests.test_review.ReviewTest.test_plain_warnings_for_sensitive_changes_and_other_boxes",),
             "changes to other boxes in TASKS.md are warned about"),
    Mutation("workq/reviewing.py", "info[\"merge\"] = Merge(False, _lines(conflicts))",
             "info[\"merge\"] = Merge(False, [])",
             ("tests.test_review.ReviewTest.test_a_conflict_is_reported",),
             "a merge conflict names the conflicting files"),

    # Watch rules.
    Mutation("workq/watching.py", "if key not in self.seen_tasks:", "if key in self.seen_tasks:",
             ("tests.test_watching.WatchTest.test_summary_then_a_published_task_and_json",),
             "a newly published task is reported"),
    Mutation("workq/watching.py", "if same_claim:\n        return None",
             "if same_claim:\n        return current.state",
             ("tests.test_watching.WatchTest.test_renewals_are_left_out",),
             "a renewed claim is not reported as a new change"),
    Mutation("workq/watching.py",
             "finished = bool(checks) and all(check.result.upper() not in _PENDING for check in checks)",
             "finished = bool(checks) and all(check.result.upper() in _PENDING for check in checks)",
             ("tests.test_watching.WatchTest.test_checks_finish_with_their_result",),
             "checks are reported when they finish, not while pending"),
    Mutation("workq/watching.py",
             "if item.time >= self.cutoff and _feedback_key(item) not in self.feedback_seen]",
             "if item.time <= self.cutoff and _feedback_key(item) not in self.feedback_seen]",
             ("tests.test_watching.WatchTest."
              "test_each_kind_of_feedback_is_reported_once_and_old_feedback_is_left_out",),
             "feedback older than the watch cutoff is left out"),
    Mutation("workq/watching.py", "self.feedback_seen.add(key)", "pass",
             ("tests.test_watching.WatchTest."
              "test_each_kind_of_feedback_is_reported_once_and_old_feedback_is_left_out",),
             "the same feedback is reported only once"),
    Mutation("workq/watching.py",
             'if (isinstance(new_closing, str) and new_closing.startswith("sprint/")\n                    and new_closing != old_closing):',
             'if (isinstance(new_closing, str) and new_closing.startswith("sprint/")\n                    and new_closing == old_closing):',
             ("tests.test_watching.WatchTest.test_sprint_opened_and_closed",),
             "a closed sprint is reported"),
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
    parser.add_argument("--file", action="append", default=[], metavar="FILE",
                        help="only run mistakes in this file; repeat to name more "
                             "(for example workq/sprints.py)")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    available = {mutation.file for mutation in MUTATIONS}
    short = {Path(file).name: file for file in available}
    chosen, unknown = set(), []
    for name in args.file:
        path = Path(name).as_posix()
        file = path if path in available else short.get(Path(name).name)
        if file is None:
            unknown.append(name)
        else:
            chosen.add(file)
    if unknown:
        parser.error("no mutations in " + ", ".join(unknown))
    mutations = [(number, mutation)
                 for number, mutation in enumerate(MUTATIONS, 1)
                 if not chosen or mutation.file in chosen]
    root = Path(__file__).resolve().parent.parent
    baseline_tests = sorted({test for _, mutation in mutations for test in mutation.tests})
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
                   for number, mutation in mutations]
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
