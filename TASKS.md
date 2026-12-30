# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands

- [x] (watch-feedback) Report review feedback in `workq watch`, as issue #117 asks. For the open pull request of every submitted attempt, print one line for each new conversation comment, inline review comment and formal review, also when the queue, the commits and the checks have not changed. With `--json`, the event has the task, attempt, worker ID, pull request number, author, the author's association with the repo as GitHub gives it, the kind of feedback, the state of a formal review, the time, GitHub's ID and the link. The association lets a reader tell a maintainer from a passer-by, because a lead often cannot formally request changes and writes an ordinary comment instead. An ordinary comment is never reported as a request for changes. Nothing is reported twice, and feedback written while GitHub could not be reached is reported once when it is back. Feedback from before `watch` started is left out, unless `--since TIME` asks for it. `watch` still changes nothing, and text from a comment cannot send control characters to the terminal. Keep the number of GitHub requests per look small, and say in the pull request how many there are with ten open pull requests. <!-- workq:wq-c247f767 -->

- [x] (list-commands) Let a program ask workq what it can do. A new command, `workq commands`, lists every subcommand with its one-line description, and with `--json` also its actions, arguments and options: name, help text, whether it is required, whether it takes a value, the choices and the default. It is read from the parsers that the commands already define, so that a new command or option appears by itself and nothing is listed twice by hand. For each command and action, the JSON also says whether it can change anything, and a test fails if a new command does not say so. It needs no repo, network or `gh`. The output has the workq version and a format number, so that a program that reads it can tell when the format changes. The web interface that a contributor is building is the first user. <!-- workq:wq-bc293f03 -->


## Project

- [x] (windows-tests) Make the tests faster on Windows. The full run on GitHub's Windows machine took 558 seconds on 2026-12-30, against less than a minute on Linux. Add an option to `python3 -m tests.parallel` that prints the slowest tests and test files with their times, and use it on Windows, on your own machine or in the GitHub run of your pull request. Then speed up what costs most there, for example by starting fewer programs, sharing a prepared repo, or dividing the tests better between the processes. No case that is tested now may be lost, no test may be skipped on Windows, and the tests may not become slower on Linux. Do not change how workq itself behaves. The pull request gives the time before and after on the same kind of machine, and lists what still takes longest. <!-- workq:wq-7fef511a -->

- [x] (try-humans) Try the walkthrough for people. `docs/HUMANS.md` describes `workq reject`, `workq release --maintainer`, `workq tidy` and the `workq sprint` commands, but nobody has followed those steps by hand yet. Do so exactly as written, in a throwaway repo with a local bare remote and a stand-in for `gh` like the ones in `tests/repos.py`, never against a real project's queue. Correct whatever is wrong, missing or unclear in the text. If a command itself misbehaves, fix it with a test if the fix is small, and otherwise describe it in the pull request. The pull request lists each step, what you ran and what happened, and what a stand-in could not show. <!-- workq:wq-977bc064 -->

