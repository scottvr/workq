# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands

- [x] Warn about a conflict when submitting. While a worker is busy, other results are merged into its target branch, and its pull request can then open with conflicts that nobody told it about. `workq submit` checks whether the attempt's branch merges cleanly with the latest target. If it does not, it names the files that conflict, says how to settle them (merge the target into the attempt's branch, run the tests, and submit again), and exits without pushing or opening anything. Running it again after that works. An attempt whose pull request is already open or merged can still be recorded, conflict or not. The check changes neither the checkout nor any branch, and works with `git` 2.29, which lacks `git merge-tree --write-tree`. Update `docs/BOOTSTRAP.md` if a step there changes. Tests use local bare repos and the stand-in for `gh`, and cover a clean merge, a conflict, submitting again after it is settled, and a pull request that is already open. <!-- workq:wq-690d610a -->

- [x] Name the task when a claim loses a race. If another worker changes the queue first, `workq claim` prints a message with the ID it was about to use. For a box that had no ID yet, that ID was just made up and never saved, so nobody can look it up. Say which task was lost by the start of its text, and give an ID only if it is in the box or in a claim record. Say too whether the command is trying again with the same task or choosing another. What is printed as JSON, and the exit codes, stay the same. Tests cover losing the wanted task to another worker, losing only the push while the task stays free, and a box with and without an ID. <!-- workq:wq-cc859d6a -->

- [x] Show finished tasks fully without GitHub. If GitHub cannot be reached, `workq show` and `workq show ID` leave out facts that `COMPLETED.md` already has: the pull request, the date it was merged, and the worker. Take them from there, so that a task listed in it looks the same with and without GitHub. Where GitHub does answer and differs, GitHub's answer is shown, as now. The command still says that pull requests could not be checked, and still exits with status 1. Tests use local bare repos and the stand-in for `gh`, and cover the list and a single task, as text and as JSON, with GitHub failing, and a finished task that is still in `TASKS.md`. <!-- workq:wq-4c7132b5 -->
