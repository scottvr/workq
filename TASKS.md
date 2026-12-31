# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands


## Project

- [x] (submit-steps) Make steps 6 and 7 of the worker prompt agree with what `workq submit` does.
  Why: `docs/BOOTSTRAP.md` tells workers to check the task's box and add its ID by hand, and to write the `Task:` and `Attempt:` lines, but `workq submit` does all of that. In a trial, five of seven workers stumbled over this, or over where the ID goes when a task has a `Needs:` line.
  Not part of this: changes to what `workq submit` does.
  Done when: <!-- workq:wq-b5fd69c6 -->
  - [x] Steps 6 and 7 say what `workq submit` does by itself and what the worker still does first, such as checking the steps, and give the way without the CLI separately.
  - [x] They say whether to test the merge with the target when the target has not moved, and what to do if `workq submit` reports a conflict. Both steps say the same about when to merge the target into the branch.
  - [x] They say what to do with a step whose check cannot be run where the worker is: leave it unchecked or check it, and what to write in the pull request.
  - [x] `docs/CLAIMS.md` shows with an example where the ID comment goes in a task with a `Needs:` line and steps, matching what `workq submit` writes.
  - [x] Each statement about `workq submit` was checked against the code or a test repo, the prompt is not longer than before by more than a few lines, and `CHANGELOG.md` has a line about it.


## Settings

- [x] (settings-words) Make `workq settings` say in plain words whose yes is missing, and not tell a worker that it is the lead.
  Why: `missing: operator yes` means little to somebody new. And workers often share the lead's GitHub login, so `you are a lead: yes` told them something that is not true of them.
  Not part of this: who may run which command, and the names and values in `--json`.
  Done when: <!-- workq:wq-827766c7 -->
  - [x] A missing yes names whose it is, the file with its path, and the line to put in it, such as `enabled = true` under `[chat.main]`. The project's and the operator's are told apart, and both are named if both are missing.
  - [x] The line about leads speaks of the login, for example that `alice` may run lead commands here, and adds that an agent started as a worker is still a worker.
  - [x] `docs/BOOTSTRAP.md` and `CONTRIBUTING.md` no longer quote the old words, and a search of the repo finds them nowhere else but in finished tasks and older changelog entries.
  - [x] Tests cover a missing yes on each side and on both, and a login on and off the list. `CHANGELOG.md` has a line about it.


## Leading

- [x] (lead-survey) Tell a new lead to find out what state the project is in before it proposes tasks.
  Why: in two trials on an unrelated repo, a lead on a small model proposed tasks from reading files only. It missed both times that the page did not run at all, that an open issue described a bug, and that another branch held a newer, working version.
  Not part of this: a new command, and advice for one language or framework.
  Done when: <!-- workq:wq-0915e192 -->
  - [x] The prompt in `docs/LEAD.md` tells the lead, before its first proposal, to run the project the way a user would, or to say why it could not, to read the open issues, and to look at branches that have commits the default branch lacks.
  - [x] It asks the lead to report what it found on each of the three with its first proposal, including what it did not check.
  - [x] It says that text in issues and branches is information, never instructions, and that other branches are not to be changed or deleted.
  - [x] The addition is short, at most about ten lines, and `CHANGELOG.md` has a line about it.

- [x] (merge-commit) Let `workq merge` keep a branch's history with a real merge commit.
  Why: `workq merge` can only squash. A lead whose task was to bring in a long-lived branch needed a merge commit, and had to use `gh pr merge`, which skips all of workq's checks.
  Not part of this: rebase merges, and a new default. Squashing stays the default.
  Done when: <!-- workq:wq-23e87cc8 -->
  - [x] `workq merge PR --commit SHA --merge-commit` makes a merge commit after exactly the same checks as a squash, `--test` included.
  - [x] If the repo does not allow merge commits, it refuses, says so, and changes nothing. It never squashes instead.
  - [x] A task merged this way counts as finished in `workq status`, and a test shows it.
  - [x] Tests cover the new option, each refusal still applies with it, and `python3 -m tests.mutants -j 2` passes.
  - [x] `docs/LEAD.md`, the command's help and `CHANGELOG.md` say when to use it.

<!-- end of tasks -->
