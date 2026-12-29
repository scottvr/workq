# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers take the first available box, top to bottom.

Only tasks whose prerequisites are on `main` appear here. The rest are in the [v0 brief](workq-v0.md#construction-plan). To take one, follow [docs/BOOTSTRAP.md](docs/BOOTSTRAP.md).

## Protocol

- [x] Read tasks from Markdown. `workq/tasks.py` turns the text of a TASKS.md into an ordered list of tasks, each with its heading path, normalized text, checked state, ID if tagged, and line number, as `docs/CLAIMS.md` defines them. Tests cover nested headings, plain and tagged boxes, tasks wrapped over several lines, LF and CRLF, duplicates, and boxes inside code fences and HTML comments, which are not tasks. <!-- workq:wq-860f36d3 -->

- [x] Read and change claim records. `workq/claims.py` loads every record from the `work-queue` branch of a remote and publishes one change as one fast-forward push: claim, renew, submit, pause, release. It takes the task's locator as input and does not parse TASKS.md. A change by a worker that no longer holds the attempt is refused. Tests use a local bare repo and show that when two clones claim the same task from the same tip exactly one succeeds, the loser sees the winner's record after refetching, and a worker returning after its expired claim was retaken cannot renew or submit. <!-- workq:wq-1ed4b318 -->

- [ ] Separate being alive from being finished. A claim record gains a `deadline`, set when the task is claimed. Renewing never moves it and never extends the lease past it, so a worker that is stuck but still renewing loses the task in the end. An attempt that still holds its task may submit after the deadline. Lease and deadline lengths are parameters, defaulting to 60 minutes and 4 hours. Update `docs/CLAIMS.md` and `workq/claims.py` together. Tests show that records without a `deadline` still load, that fields the module does not know are kept when a record is changed, and that a renewal which loses a push to an unrelated change succeeds on retry if the attempt still holds the task.

## Spending

- [x] Reserve spending before it happens. `workq/ledger.py` keeps a durable local ledger outside the repo. A caller reserves an upper bound for a repo, task and attempt, then settles it with actual usage. A reservation that would pass the daily cap or the per-task cap is refused, and the per-task cap covers all attempts on that task. Tests show that an unsettled reservation still counts after a restart, that a retry shares its task's cap, and that two processes reserving at once cannot together pass a cap. <!-- workq:wq-5849c760 -->

- [ ] Put every model call behind the ledger. `workq/backend.py` defines what a provider adapter implements and the one way workers make a call. An adapter states the most a request could cost, sends it, and reports usage and actual cost. The bound is reserved before sending and settled afterwards. A request that cannot be bounded, or would pass a cap, is declined before anything is sent. If the outcome is unknown the reservation stays open. Nothing in the interface or the ledger may be specific to one provider: adapters for Anthropic, for OpenAI, and for a free local model must all fit. The ledger also records the provider, model and base commit of each call and why each attempt ended. Nobody has a ledger yet, so its format can change without a migration. Include a fake backend. Tests use it to show each of these cases, and that caps still hold after a restart and on a second attempt at the same task.

## Commands

- [x] Edit TASKS.md without disturbing it. `workq/tasks.py` gains functions that check a task's box, add its ID comment, and insert an unchecked follow-up directly beneath a task with a blank line on each side. Every other byte stays the same, including line endings and a missing final newline. An edit is refused unless it finds exactly one matching task. Tests cover LF and CRLF, wrapped and nested tasks, tasks that already have an ID, and the last task in a file, and show that a task's heading and text read the same before and after its box is checked and its ID added. <!-- workq:wq-750d7536 -->
