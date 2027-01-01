# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands


## Project


## Settings


## Leading


## Documentation

## Chat


## Worker


## Checks


## Watching

## Documents

## Taking over


## Dashboard

- [x] (dashboard-home) Make the dashboard for Claude Code a part of workq that is installed with it.
  Why: it began as an extra in `contrib/` and is now one of the main ways to see how a project stands. Whoever installed workq without a clone does not have it, and installing or updating it takes several commands.
  Not part of this: what the views show and how they look, and dashboards for other programs.
  Done when: <!-- workq:wq-a9c4297f -->
  - [x] Its files are in `workq/dashboard/` and come with an installed workq, `contrib/` is gone, and the README and the tests name the new place. workq itself still needs only Python, `git` and `gh`.
  - [x] `workq dashboard` shows whether the dashboard is installed in Claude Code and whether it is the version that came with this workq, and changes nothing. Without Claude Code it says so.
  - [x] `workq dashboard install` installs it or brings it up to date with one command, says what it will run before it does, and can be run again after a failure. `workq dashboard remove` takes it out again.
  - [x] The plugin and its marketplace no longer have `contrib` in their names. `install` replaces a `workq-pane@workq-contrib` that is already there, so that nobody has two.
  - [x] It works from a clone, from `uv tool install` and from `pip install`, on macOS, Linux and Windows. The tests use a stand-in for `claude`, and the pull request says on which systems the real one was tried.
  - [x] `docs/HUMANS.md` or `docs/LEAD.md` says how to turn it on.

- [x] (archetypes) Describe the views of the dashboard instead of programming each one.
  Needs: dashboard-home
  Why: the designs in the dashboard's `hooks/views.tsx` are about 300 lines of code for five kinds of layout. A description is less to maintain, and trying another look for a view then takes one word.
  Not part of this: settings with which users change the layout, and `overview`, which stays a design of its own.
  Done when: <!-- workq:wq-c70b4890 -->
  - [x] There are five archetypes: board (things grouped by state), cards (a title with a line of details), bars (one value compared), checklist (a mark, a name, a detail) and table.
  - [x] Each look except `overview` is a short description: its archetype, and which field is the title, the state, the value and the details. The designs look as good as before, or the pull request says what was given up.
  - [x] The switch in the pane goes through the archetypes that fit the look, besides plain.
  - [x] `tests/fields.ts` is made from the descriptions where that is possible.

## Releases

- [x] (wait-merge) Let `workq merge` and `workq publish` wait for the checks.
  Why: a pending check is refused, so a lead writes a loop around the command, and each loop has its own mistakes.
  Done when: `workq merge PR --commit SHA --wait` waits until every check is done and then goes on as without it, and stops at once if a check fails, the head changes or the branch conflicts. `workq publish FILE --wait` merges its own pull request in the same way. Both say what they wait for, and end after a time that can be set. <!-- workq:wq-a11ed208 -->

- [x] (sprint-deliver) Finish a closed sprint with one command.
  Needs: wait-merge
  Why: after `workq sprint close`, a lead merges the pull request by hand, checks that the default branch has what was tested, runs `workq sprint sync` and merges that too. Each step can be forgotten.
  Done when: `workq sprint deliver` shows what it will merge and into which branch, and without `--yes` does no more. With `--yes` it waits for the checks, merges with a merge commit, checks that the default branch has exactly the tested files, and brings it back into the open sprint. It can be run again after a failure. Only leads can run it. `docs/LEAD.md` describes it. <!-- workq:wq-cc4b42f0 -->

- [x] (release-script) Release workq with one command.
  Needs: sprint-deliver
  Why: only the lead's private scripts know all the steps.
  Not part of this: releases of other projects, which have their own ways.
  Done when: <!-- workq:wq-72eef9d1 -->
  - [x] `python3 scripts/release.py VERSION` shows where the release stands and the next step, and changes nothing.
  - [x] With `--prepare` it makes the pull request with the changelog and the version. With `--publish`, after the sprint is delivered, it tags the tested commit and makes the GitHub release with the entry of the changelog, with links that work there.
  - [x] It refuses if the tests did not pass on that very commit, and can be run again after a failure.
  - [x] `CONTRIBUTING.md` lists the steps of a release, so that another lead can do one.

<!-- end of tasks -->
