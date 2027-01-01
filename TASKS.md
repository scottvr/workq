# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands

- [x] (raw-folder) Print the folder of `workq start` exactly as it is.
  Why: since 0.5.5, control and invisible characters are written out in what it prints. The folder on standard output is there for scripts, which then cannot find a folder that has such a character in its name.
  Done when: `cd "$(workq start --worker ID)"` works for such a folder, which a test shows, and the messages on standard error are still written out safely. <!-- workq:wq-9ad3a094 -->

- [x] (overview) Show on one screen how the project stands, with `workq overview`.
  Why: workq knows what waits for a lead, who works on what, how far the sprint is and what has just happened, but whoever wants to know has to run `status`, `who`, `sprint`, `propose` and `watch --once` and put it together.
  Not part of this: the pane in `contrib/claude-code`, colors, and a view that refreshes itself. New facts that workq does not have yet.
  Done when: <!-- workq:wq-bc1c9460 -->
  - [x] `workq overview` prints four short parts, in this order: what waits for a lead, who works on what and for how long, how far the open sprint is, and the latest events, the newest first. What waits for a lead is at least: results to review, with whether their checks have passed, a delivery that waits to be merged, paused tasks, and open proposals. It gives the command for the next step where there is one.
  - [x] It fits on a screen of 80 columns and 24 lines when little is going on. A long part is cut, and says how many more there are and which command lists them. An empty part says so in one line.
  - [x] It changes nothing and works for anybody who can read the repo. If GitHub cannot be reached, it shows what the queue knows and says what is missing. It reads the queue and GitHub's lists once, and does not run the other commands one after another.
  - [x] `--json` prints the same facts, uncut. `workq commands --json` lists it first among the looks that show how the queue stands. The README and `docs/LEAD.md` name it as the place to start looking.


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

- [x] (hand-over) Let a lead hand a submitted task to another worker, who continues the work.
  Why: on 2027-01-01 an operator was asleep with four small changes left on a good pull request. The only way was `workq reject`, which closes the pull request first and counts as a rejection. The new worker had to merge the old branch by hand, from steps in a comment, and heard of it in the chat, which a worker does not act on. See the notes in #243.
  Not part of this: when a task is offered without a lead doing it. That is `(offer-idle)`.
  Done when: <!-- workq:wq-5983e3be -->
  - [x] `workq handover PR --reason WHY`, with an optional `--for ID`, frees the task and holds it for that worker if one is named. It leaves the pull request open, puts the reason on it, and can be run again after a failure. It is a lead's command, like `workq reject`.
  - [x] The record names the attempt whose work is to be continued, and the next claim keeps that. `docs/CLAIMS.md` describes the field, and copies of workq that do not know it keep it.
  - [x] `workq start` merges the earlier attempt's branch into the new one, with its commits. If that conflicts, it says so and leaves the merge for the worker. The record it prints, `workq show` and the prompt of `workq worker` say which pull request is continued, give the whole text of any request for changes that is still open, and say that steps which are already checked were checked by somebody else.
  - [x] `workq submit` names the earlier pull request in the new one, and closes it only once the new one is open and recorded.
  - [x] `workq status` and `workq watch` say that the task was handed over, and by whom. `workq summary` and the random choice do not count it as a rejection of the first worker.

- [x] (offer-idle) Put a task on offer if a request for changes is not answered in time.
  Needs: hand-over
  Why: the lease and the deadline end when a task is submitted. After that, a pull request whose worker is gone can hold up a sprint for as long as nobody notices.
  Not part of this: which models are allowed to take over, because workq knows only what a worker says about itself. Who reviews in time.
  Done when: <!-- workq:wq-a63d2190 -->
  - [x] `takeover_after` in a `[takeover]` table of the repo's settings says after how many hours a request for changes that is not answered puts the task on offer. Without it, nothing is offered. The time runs from the request and starts again with each push to the pull request's branch. It never runs while the worker waits for a review.
  - [x] Nothing is taken from the first worker, who can still answer as long as nobody has taken the task over. Two who act at the same moment cannot both succeed, and the one who was too late is told.
  - [x] `workq claim TASK` takes such a task over, as after `workq handover`. Without a name, `workq claim` and `workq worker` choose one only if the operator's own file has `take_over = true` in `[worker]`, which is off by default.
  - [x] `workq status` and `workq watch` say when a task is on offer, and since when. `docs/CLAIMS.md`, `docs/BOOTSTRAP.md` and the quick start describe it, and say that it is a convention and not a wall.

- [x] (takeover-pin) Let a task say until when nobody else is to take it over.
  Needs: offer-idle
  Why: some work is best finished by whoever began it, but no such wish should hold up a project for ever.
  Done when: a line such as `Takeover: not before 2027-01-20` in a task keeps it from being offered until the start of that day, in UTC. A date is required, so that every pin ends. A line that cannot be read is reported by `workq publish` and `workq status`, and keeps the task from being offered until it is repaired. A lead can still hand the task over. `docs/CLAIMS.md` describes the line. <!-- workq:wq-206d2901 -->

## Dashboard

- [x] (dashboard) Turn the pane for Claude Code into a dashboard that an owner wants to keep open.
  Why: `/workq` shows the text of each command, one below the other. That is correct, but it does not show at a glance how the project stands. The lead does this task, because it has to be tried with an owner's login on a real queue.
  Not part of this: a web page, and anything in the pane that changes the queue, the repo or the settings.
  Done when: <!-- workq:wq-f5060c42 -->
  - [x] Every command that `workq commands --json` has a look for can print the same facts with `--json`. `hold`, `prices` and `propose` cannot do that yet. `workq commands --json` says for each look how to ask for its data.
  - [x] `/workq` opens on the facts of `workq overview`: what waits for the lead, with the command for the next step, who works on what and for how long, a bar for the progress of the sprint, and the latest events. Waiting, working, done and failed things can be told apart at a glance, and not by color alone.
  - [x] Each of the other looks has a view of its own that is made from its data, in the same style: `status`, `who`, `sprint`, `show`, `summary`, `propose`, `hold`, `worker --status`, `settings`, `check-setup`, `prices`, `ledger` and `commands`. A click leads from one to another.
  - [x] A look that the dashboard does not know is shown as a plain table or list, and one without data as text, so that a new command appears without a change here. Errors, a missing `workq` and a version that is too old are said in plain words.
  - [x] It stays quick and quiet: it looks only while it is on screen, at no command more than once a minute, keeps the last facts on screen while it looks, and says how old they are. It makes no model call.
  - [x] Its tests cover every view with data from a made-up project. It has been tried on this repo's queue with the owner's login, in a narrow and in a wide pane, and the owner has seen it before it is merged. Its README shows how to turn it on, and the README of workq names it.

<!-- end of tasks -->
