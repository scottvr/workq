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

- [x] (windows-split) Run the tests on Windows in four jobs side by side.
  Why: the Windows job takes about 13 minutes and the Linux ones about 1, so every pull request waits for it. Measured on GitHub's runners on 2027-01-01: starting Git takes about 19 ms on Windows and 0.8 ms on Linux, and about 110 starts a second is the most one Windows runner does. More processes on one runner or another drive do not help, and real-time virus scanning is off already. More runners should.
  Not part of this: making single tests faster, and the Linux jobs. Pushing a change to a workflow needs a login with the `workflow` scope, which `gh auth status` shows.
  Done when: <!-- workq:wq-f66a6225 -->
  - [x] `python3 -m tests.parallel` can run one of several parts of the tests, such as the second of four. Every test is in exactly one part, which part does not depend on the machine, and the parts take about equally long on Windows.
  - [x] Each part fails unless all its tests run and pass. Tests check that the parts together are all tests, with none twice, and that a part that does not exist is refused.
  - [x] Every pull request that ran the Windows job now runs the four, each with a name that starts with `Python 3.x on Windows`. One that fails does not cancel the others.
  - [x] The pull request's own checks are green, and its description says how long each of the four took. `AGENTS.md` says how to run one part.

## Watching

- [x] (watch-merged-revise) Stop `workq watch` from reporting change requests on finished pull requests.
  Why: a lead may merge a pull request without waiting for the answer to a change request. The request then stays open in the record, and every start of `workq watch` reports it again, as it does now for PR 198 of this repo.
  Done when: <!-- workq:wq-0bf17992 -->
  - [x] An unanswered change request is not reported once its pull request is merged or closed, with and without `--worker`, `--once` and `--json`. On an open pull request it is reported as before.
  - [x] If it cannot be seen whether the pull request is open, the request is reported, so that none is lost.
  - [x] Tests cover each point.

- [x] (visible-controls) Show control characters in text from the queue instead of sending them to the terminal.
  Why: the reasons of change requests, pauses, releases and holds are text that somebody else wrote. An escape sequence in one can clear the screen, change what earlier lines say or set the window's title. `workq review` shows such characters in a visible form already, with `_visible` in `workq/reviewing.py`.
  Not part of this: what `--json` prints, which escapes them already, and the text kept on `work-queue`.
  Done when: <!-- workq:wq-11f84e0e -->
  - [x] `workq watch`, `workq submit`, `workq status`, `workq show` and the messages of `workq claim` and `workq start` show control characters in such text in the same visible form as `workq review`, with one shared function. Line breaks and tabs stay as they are.
  - [x] The pull request names every other command that prints such text, and either covers it or says why not.
  - [x] Tests check each of the commands named above with an escape sequence in the text.

<!-- end of tasks -->
