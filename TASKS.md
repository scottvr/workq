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

- [x] (commands-for-whom) Say who each command is for, and let the dashboard show all commands or only a worker's.
  Why: the `commands` look of the dashboard falls into two groups, bright names that can be clicked and dim ones that cannot. Nothing explains that, and it looks like a split between lead and worker commands, which it is not. Only the calls of `leads.require` know what is for leads.
  Not part of this: who is allowed to run what. The checks in the commands stay as they are, and this only describes them.
  Done when: <!-- workq:wq-77e33559 -->
  - [x] `workq commands --json` says for each command and each action whether it is only for leads, and names the options that are, such as `--maintainer` of `workq pause`. It still needs no repo, network or `gh`. The text listing marks them too.
  - [x] A test fails if a command or action that calls `leads.require` is not described as such, or the other way round.
  - [x] The `commands` look has the buttons `all` and `worker`. `all` shows everything and marks what is only for leads. `worker` leaves that out, but keeps a command that a worker can use in part, such as `workq sprint`.
  - [x] It starts with `all` for a lead and in a repo without a list of leads, and with `worker` for everyone else, and remembers what the person chose. If it cannot find out who the person is, it starts with `all`.
  - [x] Actions such as `sprint open` and `prices refresh` are listed under their command.
  - [x] Names that can be clicked have `›` behind them, one line says what that means, and `commands` itself does not look like a command that cannot be opened.
  - [x] The dashboard still works with a workq that does not say who a command is for, and then shows all commands without these buttons.


## Releases

<!-- end of tasks -->
