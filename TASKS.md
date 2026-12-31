# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands

- [ ] (save) Save work in progress with one command. `workq save -m MESSAGE`, on an attempt's own branch and no other, commits all changes that are not ignored, including new files, pushes the branch, and renews the claim if less than half the lease remains. Before committing, it looks for obvious secrets: files such as `.env` (but not `.env.example`) and private keys, by name or content. If it finds one, it commits and pushes nothing, names the file and says what to do. If the attempt no longer owns the task, it pushes nothing, leaves the record alone and says so. It never force-pushes, and running it again after a failure finishes the job. With nothing new to commit, it still pushes earlier commits and renews if due. `docs/BOOTSTRAP.md` and `docs/HUMANS.md` use it. Tests cover a secret, a lost claim, a failed push and a repeated run.

- [x] (merge) Merge a worker's pull request with one command. `workq merge PR --commit SHA` squash-merges only if SHA is still the head. It refuses, with the reason, if a check failed or is pending, the branch conflicts with its target, no claim record names this pull request, or `TASKS.md` changes anything but the task's own box, steps and ID. It also refuses if the target has moved since the checks ran, unless `--test COMMAND` passes on the merged result and the target has not moved again meanwhile. Skipped checks count as passed, and a repo without checks is told so, not refused. The help says that `--test` runs the pull request's code on this machine. `docs/LEAD.md` uses the command. Tests cover each refusal, and a head or target that moves during the run. <!-- workq:wq-88ab5f83 -->


## Project

- [x] (carry-over) Keep spare tasks moving from sprint to sprint. A test shows that unchecked boxes nobody has claimed do not hold up `workq sprint close`, reach the default branch unchecked with the sprint's final pull request, and can be claimed from the next sprint when `workq sprint open` follows the merge directly, without `workq sprint end`. `docs/LEAD.md` tells the lead to keep unclaimed spare tasks in the open sprint, not to close it until whoever merges it is around, because nobody can claim anything between closing and the next opening, and to open the next sprint directly after the merge if there is to be one. `workq sprint end` is for going back to work without sprints. `docs/HUMANS.md` and `workq-v0.md` agree with that. <!-- workq:wq-551d402c -->

