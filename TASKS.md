# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands

- [x] (json-plain) Write out control and invisible characters in `--json` output too.
  Why: the text output does it since 0.5.5. `--json` escapes the characters below 32, but prints others as they are, such as U+009B, which some terminals take for the start of an escape sequence, and U+202E, which reverses the text after it.
  Not part of this: the records on `work-queue`, and letters of any language, which stay readable.
  Done when: every `--json` output writes such characters as JSON escapes, such as `\u202e`, in one shared function that all commands use. A program that reads the JSON gets exactly the same text as before, and a test shows that. <!-- workq:wq-d24e65d4 -->

- [x] (plain-ideas) Let `workq propose` take an idea in plain words.
  Why: it refuses a file without checkboxes, so somebody who only wants to say what they miss has to write a finished task, or open the issue by hand. On 2027-01-01 an operator's agent kept adding boxes to its proposals although the operator asked it not to, and the operator rewrote one by hand.
  Not part of this: turning an idea into tasks. The lead does that.
  Done when: <!-- workq:wq-9493fb9c -->
  - [x] A file without any box is proposed as an idea: its first line becomes the issue's title and the text stays as written. Running the command again reuses the issue, as it does now. An empty file is an error. A file with boxes is checked and proposed as before.
  - [x] `workq propose` lists ideas beside the other proposals and says which is which. With `--show N` the text of an idea is printed safely, and `workq publish` refuses it with a message that says it has no task yet.
  - [x] `workq propose --help` and CONTRIBUTING.md say that an idea in plain words is enough.


## Project


## Settings


## Leading


## Documentation

## Chat


## Worker

- [x] (look-every) Let an operator say how often a waiting `workq worker` looks for work.
  Why: it looks every 5 minutes, and that cannot be changed. On 2027-01-01 a worker claimed a task about 5 minutes after the one it needed was merged, which is about as long as many tasks take. From proposal #229.
  Not part of this: webhooks or other ways to wake a worker, and how often a worker looks at its claim while the agent runs.
  Done when: <!-- workq:wq-2e0338da -->
  - [x] `look_every` in `[worker]` of the operator's own settings file says how many minutes lie between two looks for work, as a whole number from 1. It is 5 if it is not set, and nothing changes for anyone who does not set it. Any other value is an error that names the key, as for the other keys.
  - [x] `workq worker --help`, `workq settings` and the quick start say so. The changelog entry says that earlier versions turn the worker off when they find the key.

- [x] (up-for-sure) Do not list a worker that has crashed as up.
  Why: when several `workq worker --status` run at the same moment, one can hold the lock of a crashed worker for an instant while it checks it, and another then takes that worker for one that is up. It was seen in 101 of 1800 looks that ran without a pause, never in single ones.
  Done when: a lock that is found held is checked again a few milliseconds later before the worker counts as up, and a test shows that one short hold by another look does not list a crashed worker. A worker that is up is still always listed. <!-- workq:wq-06a06d6d -->


## Checks


## Watching

## Documents

- [x] (exercise-guide) Write the step-by-step guide for the release exercise.
  Why: 0.6.0 is released when two people have done the exercise in `workq-v0.md`, on two machines, one of them with Windows. The brief says what has to happen, and not who types what and when.
  Not part of this: doing the exercise, and changes to the code.
  Done when: <!-- workq:wq-05b13511 -->
  - [x] `docs/EXERCISE.md` leads two people through it in a throwaway repo, one step at a time, with the command for each step and what each of them should then see: setting up, competing for one task, stopping one worker in the middle of a task, another worker taking it over, the first one coming back, a worker that reaches its limit, one result merged and one rejected.
  - [x] A list at the end says what to compare afterwards: the boxes, the pull requests, the claims, and `workq worker --status` on each machine.
  - [x] It says about how long the whole exercise takes, and what to do while waiting: a claim of `workq worker` runs out only after 60 minutes, and no option shortens that. The steps that one person can try alone were tried, and the pull request says which were not.

<!-- end of tasks -->
