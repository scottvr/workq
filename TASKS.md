# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands


## Project

- [ ] (prove-tests) Prove that the tests catch bugs. `python3 -m tests.mutants` makes one small, deliberate mistake at a time in a temporary copy of the repo, such as a reversed comparison, a missing check or a wrong exit code, runs the tests that should notice, and says for each mistake whether one failed. It never changes the checkout it is started from. Start with at least 25 mistakes in `workq/claims.py`, `workq/choosing.py`, `workq/holds.py` and `workq/submitting.py`, chosen where a bug would hurt most: two workers holding one task, a claim that is taken over too early, a result submitted for a claim that was lost, or a hold that is ignored. Each is listed with its file, the text it replaces and the tests to run, and one whose text is no longer in the file is reported as out of date, not as caught. For every mistake that no test noticed, add a test that does, or say in the pull request why it changes nothing. `-j` limits how many run at a time. It is not part of the normal test run, and `AGENTS.md` says when to use it. The pull request lists each mistake and the result.

- [ ] (claims-tests) Test the rules for claims without Git. `tests/test_claims.py` has 30 tests that start Git about 1,300 times, and nearly all of their time goes to that. Whether a claim has expired, who may take, renew, submit or release it, what the new record says, and whether a record can be read are decisions that need no repo. Where such a decision is mixed with Git calls in `workq/claims.py`, move it into a function of its own that behaves the same, and test it directly. Keep real Git repos for what depends on Git: pushes, two workers at the same moment, history and unusual repos. No case that is tested now may be lost: the pull request lists each old test and where its cases are tested now. It gives the time and the number of Git starts of the file before and after, measured on the same machine. Do not change how workq itself calls Git, because (fewer-git-starts) does that.

- [x] (fewer-git-starts) Start Git less often. Starting a program is slow on some machines, and one `workq status` or `workq claim` starts Git many times. Count the starts of `claim`, `status`, `show`, `submit` and `renew` against a queue with 50 tasks, then ask Git for several things in one go where that is possible, for example with `git cat-file --batch`, `git for-each-ref` or one `git fetch` for several branches. What the commands print, their exit codes, what they write and how they notice a lost race stay the same, and Git 2.29 is still enough. Do not keep anything between runs. Aim for at most half the starts for `claim` and `status`. If that cannot be reached safely, say what stands in the way. A test for each of those two commands fails if its number of starts grows clearly again. The pull request gives the starts and the time of each command before and after, measured on the same machine. Do not restructure `tests/test_claims.py`, because (claims-tests) does that. <!-- workq:wq-bb4de120 -->

