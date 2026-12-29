# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers take the first available box, top to bottom.

Only tasks whose prerequisites are on `main` appear here. The rest are in the [v0 brief](workq-v0.md#construction-plan). To take one, follow [docs/BOOTSTRAP.md](docs/BOOTSTRAP.md).

## Protocol

- [x] Read tasks from Markdown. `workq/tasks.py` turns the text of a TASKS.md into an ordered list of tasks, each with its heading path, normalized text, checked state, ID if tagged, and line number, as `docs/CLAIMS.md` defines them. Tests cover nested headings, plain and tagged boxes, tasks wrapped over several lines, LF and CRLF, duplicates, and boxes inside code fences and HTML comments, which are not tasks. <!-- workq:wq-860f36d3 -->

- [x] Read and change claim records. `workq/claims.py` loads every record from the `work-queue` branch of a remote and publishes one change as one fast-forward push: claim, renew, submit, pause, release. It takes the task's locator as input and does not parse TASKS.md. A change by a worker that no longer holds the attempt is refused. Tests use a local bare repo and show that when two clones claim the same task from the same tip exactly one succeeds, the loser sees the winner's record after refetching, and a worker returning after its expired claim was retaken cannot renew or submit. <!-- workq:wq-1ed4b318 -->

- [ ] Separate being alive from being finished. A claim record gains a `deadline`, set when the task is claimed. Renewing never moves it and never extends the lease past it, so a worker that is stuck but still renewing loses the task in the end. An attempt that still holds its task may submit after the deadline. Lease and deadline lengths are parameters, defaulting to 60 minutes and 4 hours. Update `docs/CLAIMS.md` and `workq/claims.py` together. Tests show that records without a `deadline` still load, that fields the module does not know are kept when a record is changed, and that a renewal which loses a push to an unrelated change succeeds on retry if the attempt still holds the task.

## Spending

- [x] Reserve spending before it happens. `workq/ledger.py` keeps a durable local ledger outside the repo. A caller reserves an upper bound for a repo, task and attempt, then settles it with actual usage. A reservation that would pass the daily cap or the per-task cap is refused, and the per-task cap covers all attempts on that task. Tests show that an unsettled reservation still counts after a restart, that a retry shares its task's cap, and that two processes reserving at once cannot together pass a cap. <!-- workq:wq-5849c760 -->
