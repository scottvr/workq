# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

Work that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan). To take one, follow [docs/BOOTSTRAP.md](docs/BOOTSTRAP.md).

## Protocol

- [x] Read tasks from Markdown. `workq/tasks.py` turns the text of a TASKS.md into an ordered list of tasks, each with its heading path, normalized text, checked state, ID if tagged, and line number, as `docs/CLAIMS.md` defines them. Tests cover nested headings, plain and tagged boxes, tasks wrapped over several lines, LF and CRLF, duplicates, and boxes inside code fences and HTML comments, which are not tasks. <!-- workq:wq-860f36d3 -->

- [x] Read and change claim records. `workq/claims.py` loads every record from the `work-queue` branch of a remote and publishes one change as one fast-forward push: claim, renew, submit, pause, release. It takes the task's locator as input and does not parse TASKS.md. A change by a worker that no longer holds the attempt is refused. Tests use a local bare repo and show that when two clones claim the same task from the same tip exactly one succeeds, the loser sees the winner's record after refetching, and a worker returning after its expired claim was retaken cannot renew or submit. <!-- workq:wq-1ed4b318 -->

- [x] Separate being alive from being finished. A claim record gains a `deadline`, set when the task is claimed. Renewing never moves it and never extends the lease past it, so a worker that is stuck but still renewing loses the task in the end. An attempt that still holds its task may submit after the deadline. Lease and deadline lengths are parameters, defaulting to 60 minutes and 4 hours. Update `docs/CLAIMS.md` and `workq/claims.py` together. Tests show that records without a `deadline` still load, that fields the module does not know are kept when a record is changed, and that a renewal which loses a push to an unrelated change succeeds on retry if the attempt still holds the task. <!-- workq:wq-7837f6fc -->

- [x] Claim tasks from the command line. `workq claim`, `renew`, `pause` and `release` follow `docs/CLAIMS.md`. `claim` picks at random among eligible tasks, retries after a lost race, checks for an open pull request before taking an expired claim, and prints the record it wrote as JSON. When nothing is eligible it says why for each unchecked box. All of them honor the target branch described under Sprints in `workq-v0.md`, and a claim records its target. Add the target to `docs/CLAIMS.md` in the same PR. Release and pause can also be run as the maintainer. Tests use local bare repos and a stand-in for `gh`, and cover each rule under "Choosing a task", a target other than the default branch, a `null` target, and a missing config file. <!-- workq:wq-965773cb -->

- [x] Submit a result with one command. `workq submit TASK --attempt ID`, run in the attempt's checkout, confirms that the attempt still holds the task and that the task has not changed on its target branch, checks the box and adds the ID if that has not been done, commits that edit, pushes the result branch without force, opens the pull request against the claim's target, and records it. The maintainer's description comes from a file or standard input, and the task and attempt IDs are added to it. Uncommitted work is refused. Running it again after a failure at any step finishes the job without a second pull request. Tests use local bare repos and a stand-in for `gh`, and cover a crash after the pull request is opened, a pull request closed without merging, and a stale worker returning after its task was reassigned. <!-- workq:wq-e4deb457 -->

- [x] Keep one claim per worker. If a worker already holds an unexpired or expired claim that nobody has retaken, `workq claim` renews it if its deadline allows, prints that record and says so, instead of taking a second task. This is how a worker finds its work again after a crash. State the rule in `docs/CLAIMS.md`. Tests cover a crash just after a claim was pushed, a claim past its deadline, and a claim that another worker has retaken. <!-- workq:wq-0b23800b -->

- [x] Let a task contain ordered steps. Boxes nested in another box are the steps of one task, and one worker does all of them:

  ```markdown
  ## Import

  - [ ] Support CSV input. `import data.csv` gives the same records as the JSON fixture.
    - [ ] Read the format, with quoted fields and CRLF line endings.
    - [ ] Add the `import` command, using the reader.
    - [ ] Document the command.

  - [ ] Speed up startup. `--help` answers in under 100 ms.
  ```

  This is two tasks. The first has three steps. Today `workq/tasks.py` reads it as five tasks that five workers could take. Change that, and everything that relies on it.

  **What nesting means.** It is Markdown list nesting, exactly as GitHub displays it. Our reader already agrees with GitHub about it.

  - A box needs a list marker: `-`, `*`, `+` or a number. Without one, GitHub shows plain text, and so it is not a task.
  - A box is nested if it is indented at least to where its parent's text starts: two spaces under `- `, three under `1. `. One space makes a sibling. Four or more spaces past that point makes it part of the parent's text and not a box. Document two spaces per level with `-` as the way to write it.
  - A task is a box with no other box around it. Headings and plain bullets do not count as parents, so a box under a plain bullet is a task.
  - Steps go one level deep, and are done from top to bottom. A box nested in a step is not supported, because it is unclear whether it is a part of the step or has to come before it. Say so in the documentation.
  - A blank line is required between tasks, including after the last step of one, because different workers change them. Between steps it is optional, because only one worker does.

  **How a group behaves.**

  - One claim, attempt, branch and pull request cover the whole task. Only the outer box gets an ID.
  - The claim record's `text` covers the steps too, so that a reworded, added or removed step counts as a change to the task. Whether a step is checked does not. A task without steps keeps the same `text` as now, so that existing records still match.
  - The worker checks a step's box when it is done, commits and pushes, and then starts the next. A step that is already checked is skipped.
  - `workq submit` refuses while a step is unchecked, and checks the outer box last. A worker that cannot finish pauses the task, as for any other.
  - A follow-up goes beneath the whole group. `workq tidy` and `workq sprint close` move the whole group as one entry.
  - `workq status` shows how many steps are finished on the result branch.
  - Report these to the maintainer, and do not offer the task: a checked outer box with an unchecked step, a step that carries an ID or has a claim record of its own, a box nested in a step, and text in a task that looks like a box but is indented too far to be one.
  - There is no limit on the number of steps.

  Specify all of this in `docs/CLAIMS.md`, and tell workers about steps in `docs/BOOTSTRAP.md`. Add a section to the quick start on how to split up work, with the example above. It explains these choices and leaves them to the maintainer: separate tasks for speed, steps to keep the context with one worker, small tasks and frequent pushes in case a worker disappears, a sprint to review related work as a whole, and each contributor's own caps for what they can afford.

  Tests cover each rule above, the five boxes of the example read as two tasks, and claiming, submitting, showing and moving a task with steps. <!-- workq:wq-66ab1377 -->

- [x] Let a task wait for other tasks. A task can have a name, and can list the tasks it needs:

  ```markdown
  - [ ] (reader) Read the CSV format.

  - [ ] (fixtures) Add sample files.

  - [ ] Add the import command.
    Needs: reader, fixtures
  ```

  The first two can be done at the same time by different workers. The third becomes eligible when both are finished, whoever did them. This is different from steps nested in a task, which one worker does in order.

  - A name is in parentheses at the start of the task's text, made of letters, digits and hyphens. Only a task that others need has to have one. An ID such as `wq-3f9a1c2e` works in place of a name.
  - `Needs:` starts a line of its own inside the task, followed by names or IDs separated by commas. It is part of the task's text.
  - A needed task is finished when its box is checked on the target branch or it is in `COMPLETED.md` there. A pull request in review is not enough, because the new attempt starts from the target branch and must find the work in it.
  - A name means the task in `TASKS.md` that has it. If none does, it means the latest entry in `COMPLETED.md` that has it.
  - `workq claim` never takes a task that is waiting, and `workq status` shows it as waiting and says for what.
  - Report these to the maintainer, and do not offer the task: a name that no task has or that several unfinished or finished boxes in `TASKS.md` share, and tasks that need each other in a circle.
  - Whether a claim that is already running may continue does not change if the tasks it needed change.

  The rule that every open box can be worked on by itself becomes: every eligible box can. Update it in `docs/CLAIMS.md`, `workq-v0.md` and the quick start, and update the hand rules for choosing a task. Tests cover the example at each stage, a needed task that has moved to `COMPLETED.md`, one whose pull request was rejected, a missing name, a shared name, and a circle. <!-- workq:wq-f65a7199 -->

## Spending

- [x] Call OpenAI-compatible endpoints within the caps. Add an adapter for `workq/backend.py` that speaks OpenAI's Chat Completions API, with tool calls, to a base URL the contributor chooses. It has to work with OpenAI itself and with a gateway such as [Bifrost](https://github.com/maximhq/bifrost), which serves many providers under names like `openai/MODEL`. Use only the standard library, and take request fields, usage fields and billing rules from the official documentation of OpenAI and Bifrost, with links in the code.

  - **Bound before sending.** Such an endpoint may have no way to count tokens, so use a limit that cannot be too low, and explain why it is one. Include reasoning tokens, and cached input at the highest rate that could apply. Send only fields whose cost is understood, and refuse any others with `CannotBound`. Do not retry.
  - **Prices.** `workq prices` gains OpenAI, and Bifrost's catalog at `https://getbifrost.ai/datasheet`, which has a price per token for each provider and model as JSON. The catalog is large and has kinds of prices that workq does not use. Keep only the models that the contributor has asked for, read numbers without rounding a price down, and refuse a model whose entry is not fully understood. The rules for expiry, increases and decreases stay the same. A contributor can also set a price by hand, for a gateway with prices of its own or a free local model.
  - **Gateways.** A gateway can send a request to another model than the one asked for, or charge other prices than its catalog. Check the model that the reply names, and leave the reservation open if its price is not known. Say in the documentation what this cannot detect. If a reply reports its own cost, record it with the usage, but settle at the higher of the two.
  - **Credentials.** The key comes from an environment variable and never appears in output, errors or the ledger. Use HTTPS, except for a gateway on the same machine.
  - **Trying it.** `workq check-backend` can use this adapter, with the base URL and model as options.

  Tests use a stand-in server on this machine and need no key. They cover a normal reply, tool calls, cached and reasoning tokens, a different model in the reply, an unknown price, errors before and after billing, and a timeout. The first paid call is the maintainer's. <!-- workq:wq-60fd834f -->

- [x] Reserve spending before it happens. `workq/ledger.py` keeps a durable local ledger outside the repo. A caller reserves an upper bound for a repo, task and attempt, then settles it with actual usage. A reservation that would pass the daily cap or the per-task cap is refused, and the per-task cap covers all attempts on that task. Tests show that an unsettled reservation still counts after a restart, that a retry shares its task's cap, and that two processes reserving at once cannot together pass a cap. <!-- workq:wq-5849c760 -->

- [x] Put every model call behind the ledger. `workq/backend.py` defines what a provider adapter implements and the one way workers make a call. An adapter states the most a request could cost, sends it, and reports usage and actual cost. The bound is reserved before sending and settled afterwards. A request that cannot be bounded, or would pass a cap, is declined before anything is sent. If the outcome is unknown the reservation stays open. Nothing in the interface or the ledger may be specific to one provider: adapters for Anthropic, for OpenAI, and for a free local model must all fit. The ledger also records the provider, model and base commit of each call and why each attempt ended. Nobody has a ledger yet, so its format can change without a migration. Include a fake backend. Tests use it to show each of these cases, and that caps still hold after a restart and on a second attempt at the same task. <!-- workq:wq-fde0da1d -->

- [x] Call Anthropic models within the caps. `workq/anthropic.py` is an adapter for the Messages API using only the standard library. Take request fields, billing rules, prices and limits from Anthropic's current official documentation, not from memory, and link each source with the date you read it. An estimate of input tokens is not a bound: explain why yours is one. Decline a model with no known price and any request feature whose cost the adapter does not account for. Never retry inside `send`. Treat a failure as free only where the documentation supports it. Change `workq/backend.py` so that a cost above its bound is recorded and also raised to the caller, since it means the prices or the bound are wrong. Add `workq check-backend`, which makes one small call through the ledger with a model and caps that must be given explicitly, then prints the bound, usage and cost. It reads the key from `ANTHROPIC_API_KEY` and never prints or stores it. Tests use a local HTTP server. Do not look for a real key or call the real API: the maintainer makes the first paid call. <!-- workq:wq-133f6690 -->

- [x] Reconcile calls whose cost is unknown. `workq ledger` lists the open reservations, and `workq ledger settle ID USD` closes one at what the provider's own records say it cost, 0 if it was not billed. Until then each one counts in full, and a rejected key or a rate limit leaves one behind. Settling an unknown or already settled reservation at another cost is refused with a clear message. Tests show that a settled reservation frees its room under both caps. <!-- workq:wq-b18131e6 -->

- [x] Make tool loops affordable to bound. A request that sends thinking back is now bounded by the model's whole context window, about $4.40 a call on Opus 5.6, so no tool loop fits a small per-task cap. In `workq/anthropic.py`, bound returned thinking by the output tokens billed for the reply it came from, which the adapter already saw, and fall back to the context window for thinking it cannot trace to such a reply. Support prompt caching too, with cache writes and reads bounded and priced, because a tool loop resends its history on every call. Take the rules from Anthropic's current official documentation, link each page with the date you read it, and explain why each bound still holds. Tests use a local HTTP server and include a tool loop of several turns under a $0.75 cap. Do not look for a real key or call the real API. <!-- workq:wq-dfa51748 -->

- [x] Keep model prices fresh. Prices move out of `workq/anthropic.py` into a table that any provider can use, with the source of each price and the date it was last checked. workq ships a copy, and refreshed prices are kept in the contributor's state directory. `workq prices` shows the table and its age. `workq prices refresh` reads the provider's published prices and shows what changed. First look for an official source meant for programs, and read a documentation page only if there is none. Refuse anything not fully recognized, and keep the old table. An increase applies at once, and a decrease only when a person confirms it, because a price that is too low breaks the spending caps. Prices expire 30 days after they were checked, which the contributor can change. Expired prices are refreshed before a new task, never during one. If that fails, paid calls are refused with a clear message until a refresh works or a person explicitly extends the old prices. Provide the check as a function that `workq worker` can call, and use it in `workq check-backend`. Tests need no network, and cover a changed page layout, an increase, a decrease, a new model, a failed refresh and an extension. <!-- workq:wq-e8d92856 -->

## Commands

- [x] Edit TASKS.md without disturbing it. `workq/tasks.py` gains functions that check a task's box, add its ID comment, and insert an unchecked follow-up directly beneath a task with a blank line on each side. Every other byte stays the same, including line endings and a missing final newline. An edit is refused unless it finds exactly one matching task. Tests cover LF and CRLF, wrapped and nested tasks, tasks that already have an ID, and the last task in a file, and show that a task's heading and text read the same before and after its box is checked and its ID added. <!-- workq:wq-750d7536 -->

- [x] Show the state of the queue. `workq status` lists each unchecked task on the target branch as available, claimed, awaiting review, or paused, with the reason. For a claim it shows the worker, when the claim was last renewed, when the result branch last changed, and the time left on the lease and the deadline, so that a person can tell a busy worker from a stuck one. It lists anything the maintainer needs to settle, and unfinished claims on other targets. `--json` prints the same facts. It changes nothing. Tests use local bare repos and a stand-in for `gh`. <!-- workq:wq-66e06e55 -->

- [x] Open and close sprints. `workq sprint open NAME` and `workq sprint close` do what Sprints in `workq-v0.md` describes. Each checks everything it needs before changing anything, and finishes the job when run again after a failure. Neither merges a pull request. Tests use local bare repos and a stand-in for `gh`, and cover a sprint that is already open, unfinished claims, changes on the default branch that merge cleanly and that conflict, failing repo tests, and a failure between each pair of steps. <!-- workq:wq-1081302b -->

- [x] Reject a result with one command. `workq reject PR --reason WHY` closes a worker's pull request without merging and releases its task, or pauses it with `--pause` if nobody should retry yet. The reason goes on the pull request and in the claim record. It refuses a pull request that is merged, is not from a workq attempt, or belongs to an attempt that no longer owns the task, and says what to do instead. Running it again after a failure finishes the job. Tests use local bare repos and a stand-in for `gh`, and cover a failure between the steps, a pull request that was never recorded, and one that was already closed by hand. <!-- workq:wq-33d9165f -->

- [x] Set up a repo with one command. `workq init` replaces the manual steps in `docs/quickstart/README.md`: it adds the starter files, creates `work-queue`, and protects both branches. It checks everything first, shows what it will do, never overwrites a file, and can be run again after a failure. Files reach a protected default branch through a pull request. Where the GitHub plan has no branch protection, it says what that means and carries on. Update the quick start to use it. Tests use local bare repos and a stand-in for `gh`, and cover an empty repo, one that has some of the files, one that is already set up, and a failure between each pair of steps. <!-- workq:wq-0c9ca44f -->

- [x] Look up finished tasks. `workq show` lists every finished task with its ID, pull request, worker and date. `workq show ID` shows one task in full, finished or not, including earlier attempts from the history of `work-queue`. It reads the claim records, `TASKS.md`, `COMPLETED.md` if there is one, and GitHub, and still works for a task whose box has been removed. `--json` prints the same facts. It changes nothing. Tests use local bare repos and a stand-in for `gh`. <!-- workq:wq-8032f8e1 -->

- [x] Move finished tasks out of `TASKS.md`. As described under Finished tasks in `workq-v0.md`, `workq sprint close` moves checked boxes to `COMPLETED.md` in the sprint's final pull request, and a command does the same through a pull request in a repo without sprints. Unchecked boxes and all other text stay exactly as they were. A box that is checked but has no ID or no merged pull request stays where it is and is reported. Specify the format of an entry in `docs/CLAIMS.md`. Tests cover running it twice, a task whose text spans several paragraphs, and that claims, `workq status` and `workq claim` still behave after their boxes have moved. <!-- workq:wq-0212fc8a -->

- [x] List sprints. `workq sprint` without an action shows the open sprint with how many of its tasks are available, claimed, in review, paused and finished, a sprint that is closing with what it is waiting for, and past sprints with their pull requests, latest first. `--reverse` shows the past sprints oldest first. It says so if there has never been one. `--json` prints the same facts. It changes nothing. Tests use local bare repos and a stand-in for `gh`. <!-- workq:wq-a80a95ea -->

- [x] Move finished tasks without touching their neighbors. When `workq tidy` or `workq sprint close` takes a box out of `TASKS.md`, it now also removes one of the blank lines around it. Git then sees a change that touches the next box, which conflicts if a result in review checks that box. Keep the blank line next to each neighbor and remove only what is between them, so that a gap never grows past two blank lines however often tasks move. Then remove the warnings about this conflict from `workq tidy` and `docs/CLAIMS.md`. Tests merge the result with branches that check the box above and the box below, after moving one box and several in a row. <!-- workq:wq-9ae6c4d9 -->

- [x] Reverse a list. As in `git log`, `--reverse` prints a list in time order the other way around. `workq show` lists finished tasks latest first, so there it puts the oldest first. `workq show ID` does the same with the attempts at a task, and `workq ledger` with open reservations, which both start with the oldest. The default orders stay as they are. Entries without a date stay at the end either way. `--json` follows the same order. The help of each command says which order is the default. `workq status` and `workq prices` are not in time order and do not get the option. Tests cover each list in both orders, as text and as JSON, and finished tasks without a date. <!-- workq:wq-fc20461e -->

- [x] Show a pull request that was never recorded. If a worker stops after opening its pull request and before recording it, `workq status` shows the task as claimed and does not mention the pull request. Show its number while the claim still runs, and say that running `workq submit` again will record it. Tests cover a running and an expired claim. <!-- workq:wq-1e99cf7e -->

- [x] Let commands share a clone. Two workq commands that run in the same clone at the same time can both update a ref such as `refs/workq/target`, and then one of them stops with `git fetch failed: error: cannot lock ref`. Several agents on one machine can cause this. Each command should finish with a correct result, and never act on a commit that the other one fetched for a different branch. A fetch that fails for another reason still fails at once with its own message. Tests run commands at the same time in one clone, and make the collision happen every time instead of relying on luck. <!-- workq:wq-73290f42 -->

## Project

- [x] Make the tests quick. The full suite takes about 90 seconds on a Mac with 4 slow cores and an internal SSD, nearly all of it starting `git` in the claim and choosing tests. Prepare each kind of test repo once and copy it, and cut `git` commands in the tests that do not check anything. Every existing test must still run and check the same behavior. Add a way to run the suite in parallel with only the standard library, which fails if any test fails or does not run, and document it in `AGENTS.md`. Report the times before and after, measured on the same machine. <!-- workq:wq-8629057a -->
