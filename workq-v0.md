# workq v0

Build a repo-native way for a small group to contribute independently funded coding agents to one project. A maintainer writes a Markdown checkbox. A contributor authorizes their worker to take project work within a local budget. The worker submits a pull request. Merging it delivers the work and checks the box.

The project builds itself through its own queue from the first task. An operator either starts an agent with the prompt in [docs/BOOTSTRAP.md](docs/BOOTSTRAP.md), and the agent uses the other commands, or has `workq worker` start it. [What is built](#construction-plan) is listed below. Scott owns the project and has [handed the lead to an agent](docs/LEAD.md), which publishes tasks and reviews results. "workq" is a working name. Paths, command spellings, and the claim protocol below are implementation defaults.

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY, in capitals, have the meanings in [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174). A plain instruction, such as "Fetch first" or "Never force-push", is as binding as MUST.

## Who v0 is for

A small group of people who trust each other. GitHub's access list is the member list: the owner adds someone, they accept, and each person sets their own budget. v0 does not defend against a malicious contributor, and has no pool of strangers bidding for work.

A private repo is recommended and not required. GitHub offers branch protection on private repos only with a paid plan. Without it, claims still work, because Git refuses a conflicting push, but nothing guards against a force push or a direct push to the default branch. workq says so and carries on.

## The contributor interface

The default branch contains TASKS.md, and so does the branch of an open [sprint](#sprints). A heading groups related work. Each unchecked task states an outcome and enough evidence for a reviewer to recognize completion. A person can add a task with any editor. A blank line between boxes keeps the pull requests that check them from conflicting.

Example:
```markdown
## Parser

- [ ] Accept CRLF input. LF and CRLF fixtures should produce identical records.

- [ ] Preserve empty fields at the end of a record.
```

Read completion status from the default branch. An unchecked box can be available, claimed, or awaiting review. A checked box means the project accepted the result. A worker checks (replaces the space with an 'x') the box in the same PR that delivers the code, test, report, or benchmark. It describes newly discovered work in the PR and never adds a box for it, because merging the PR would publish a task that nobody chose. A task becomes eligible when it lands on the [target branch](#sprints).

```sh
workq worker --repo owner/project --daily-usd 3 --per-task-usd 0.75
workq status
```

So far `workq worker` works through the queue, or does one task with `--once`: it runs the agent that the operator named in `[worker]`, with a prompt that comes with workq, and does not apply the dollar limits above. It keeps the `tasks_per_day` and `hours` of `[worker]`, counted on the operator's machine. It picks a worker ID from the GitHub login unless given one. It looks for an eligible task, picks one at random and runs one attempt at a time. Dollar limits are [a later milestone](#the-way-to-10). Status runs in a clone of the repo, like the claim commands, and joins the target branch's checkboxes, live claims, and submitted PRs. An add command is optional. Editing Markdown MUST always suffice.

**Steps.** Boxes nested in another box are ordered steps of one task. One worker does them all under one claim, and delivers them in one pull request. This is for work whose parts build on each other, where a second worker would first have to learn what the first one knew. Steps go one level deep. The rules are in [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps).

**Tasks that need others.** Every eligible task can be worked on by itself, in any order. One that depends on others lists them on a line that starts with `Needs:`, by the name in parentheses at the start of their text or by ID. It is waiting, a state of its own beside those above, and becomes eligible when all of them are finished on the target branch, whoever did them. The rules are in [docs/CLAIMS.md](docs/CLAIMS.md#tasks-that-need-other-tasks).

**Tasks that need a newer workq.** A line that starts with `Workq:`, such as `Workq: 0.5.0 or later`, keeps older copies from claiming a task. Versions from before this line existed ignore it, so a claim by an older or unknown version gives a warning, also at the merge, and is not refused. The rules are in [docs/CLAIMS.md](docs/CLAIMS.md#tasks-that-need-a-newer-workq).

**One command per job.** When a person has to take several steps to start or finish something in workq, those steps belong in a single command where possible. It checks what it needs before changing anything, and running it again after a failure finishes the job without repeating work.

**A bare command shows the state.** A command that has actions, such as `workq prices` or `workq sprint`, shows how things stand when it is run without one. Only its actions change anything.

**Requirements.** For now, workq needs Python 3.11 or later, `git`, and the GitHub CLI `gh`, logged in as the person running it. workq uses that login and never asks for or stores a GitHub token. Contributors need write access to the repo, because a claim is a push. Maintainer commands that protect branches need admin access. A command that needs `gh` says so clearly when it is missing, logged out, or lacks the access.

## Shared state and ownership

The record format and the exact rules are in [docs/CLAIMS.md](docs/CLAIMS.md). A worker records its `workq --version` output, and the attempt it belongs to, when it changes its own claim; a version of another attempt counts as unknown. `workq status` and `workq show` print it beside the worker, note when the clone knows that commit and lacks newer changes to `workq/` on the remote's default branch, and say "not reported" when there is none.

Use GitHub for Git refs, branches, and PRs. A dedicated work-queue branch holds .workq/claims/ records. Local workers poll outbound. One successful fast-forward push publishes one coordination transition. Two workers starting from the same branch tip can both prepare a claim, but only the winner can begin paid work. On a rejected push, fetch and reevaluate the task and its ownership before trying again. Never automatically rebase and push a losing claim.

Give each task a stable ID carried in a trailing HTML comment. To support ordinary untagged checkboxes and protected default branches, use this first-claim rule:

1. Resolve an untagged box by its heading path and exact task text on the current target branch. Require the match to be unique. Save the source revision and locator with the generated task ID in the atomic claim. A competing worker MUST consult this mapping after refetching.
2. Put the ID comment beside the checkbox in the result PR. Until the ID lands, an edit to an active untagged task can make the mapping ambiguous. Pause new claims for unrecognized untagged items if an active locator disappears, and report it for maintainer reconciliation. An already tagged task keeps its identity through moves and edits. Recheck the task's current scope before submission.
3. Record worker ID, fresh attempt ID, base commit, lease expiry, and a deadline. Renew while working. Renewing never moves the deadline or extends the lease past it, so a worker that is alive but stuck loses the task in the end. A worker that loses ownership stops launching calls. Before accepting a shared-state transition, check its attempt ID against the current claim. A worker holds one task at a time, and one that restarts gets back the claim it still holds instead of a second task. Expiry permits recovery after a laptop disappears. An in-flight call can still cost money after ownership changes.

## Sprints

A sprint is a batch of tasks that reaches the default branch as one pull request. The maintainer can review the finished batch as a whole, and unfinished work stays off the default branch.

- **The target branch** is where workers read `TASKS.md`, take their base commit, and send their pull requests. `.workq/config.json` on `work-queue` names it: `{"target": "sprint/first"}`. Without that file, the target is the default branch. A `target` of `null` offers no work.
- **One at a time.** There is one target, so a new sprint opens only after the last one has closed: nothing is still claimed or submitted on it, and it is delivered, or its delivery pull request is open or was closed. While that pull request is open, the next sprint starts at its head, so that nobody has to wait for the merge. If the maintainer closed it without merging before the next sprint opened, that sprint starts from the default branch, without that work; `sprint/OLD` and `sprint-close/OLD` keep it.
- **Opening.** `workq sprint open NAME` creates `sprint/NAME` from the default branch, or from the head of the last sprint's delivery while that pull request is open, protects it like the default branch, and sets the target. In the second case the config also has `after`, with the last sprint's name and that head. A name is used once. Protection by rulesets is not copied: if one covers the default branch but not `sprint/NAME`, the command stops and says so. The maintainer then publishes the sprint's tasks to its `TASKS.md`.
- **During.** A claim records its target, so an attempt finishes against the branch it started from even if the target changes. A task published during the sprint joins it when its pull request is merged. If it depends on tasks that are not finished, it has to list them.
- **Closing.** `workq sprint close` sets the target to `null` so that nothing new is claimed, and lists what is still claimed or submitted. A paused task does not hold it up. Once nothing is left, it merges the sprint and the default branch on a separate branch, `sprint-close/NAME`, moves the finished tasks to `COMPLETED.md`, runs the repo's tests on the result, and opens the pull request to the default branch from there. The sprint branch is protected like the default branch, so the merge cannot be pushed to it. If the two conflict, the maintainer merges the default branch into the sprint through a pull request and runs the command again. Merging the final pull request is the maintainer's decision. The test command is given as `--test COMMAND` and is never read from the repo or the queue, because it runs on the maintainer's machine. Unchecked boxes nobody has claimed do not hold up closing: they stay in `TASKS.md`, reach the default branch unchecked in the delivery pull request, and can be claimed from the next sprint. Once the delivery pull request is open, opening the next sprint lets workers go on while it waits to be merged. Closing that next sprint waits until the earlier delivery is merged or closed. While a sprint has closed, `workq claim` and `workq sprint close` mention `workq sprint end`.
- **Delivering with a merge commit.** Merge a delivery with a merge commit, not a squash. The next sprint might have started from its commits, and after a squash Git does not know that the default branch has them, so the same changes count as new on both sides and conflict.
- **Delivering.** A lead can preview the delivery with `workq sprint deliver`. With `--yes` it
  waits for checks and merges the delivery with a merge commit. The preview and the merge
  after the wait both require the delivery head to contain the tip of the default branch.
  It verifies that the default branch contains the merge commit and that the merge commit
  contains the delivery head and has the same Git tree. If the next sprint started at that
  head, it runs sync and waits for checks before merging that pull request too. Run it
  again to resume after a failure.

- **Bringing the default branch back.** After the delivery is merged, `workq sprint sync` opens a pull request that brings the default branch into the open sprint, with any late fixes. A late fix is handled like any hotfix: it goes into the release, and from there into the next sprint. The maintainer merges that pull request with a merge commit too. Running the command again changes nothing while the request is open or when the sprint lacks nothing. If the delivery was squashed after all, the command makes a commit that has the files of the default branch and both the default branch and the delivery's head as parents, so that only what changed after that head can conflict. `workq sprint` says when `sync` is needed, and `workq sprint close` refuses to close over a squashed delivery before it.
- **A delivery closed without merging** loses nothing when the next sprint has started from it: that sprint holds the work and delivers it when it closes. `workq sprint` says so.
- **Ending.** `workq sprint end` makes the default branch the target again after a closed sprint when there is to be no next sprint; it is for going back to working without sprints. Opening the next sprint directly after the delivery pull request is merged with `workq sprint open NAME` works without ending the last one first. Ending refuses while a sprint is open or while the last one has not been delivered as `workq sprint open` requires, and says what to do first. Running it again changes nothing and says so.
- **Listing.** `workq sprint` shows the open sprint with how many of its tasks are in each state, a closing one with what it is waiting for, an earlier one whose delivery is still open, what the maintainer has to do now, and past ones with their pull requests. Which sprints there were comes from the history of `.workq/config.json`, because a sprint with nothing to deliver has no pull request. A finished task counts toward the sprint it was claimed from. When no sprint is open and the default branch is the target, it says that new work goes to the default branch.
- **Editing tasks.** While a sprint is open, its tasks are edited only on its own branch. Changing or adding beside them on the default branch conflicts when the sprint is delivered. Ideas for later go in a separate section on the default branch, where workers will not claim them.

Work that depends on a task in the current sprint can be in the same sprint, if it lists that task as needed. Work that depends on the sprint as a whole waits for the next one. Until the first sprint opens, everything targets the default branch.

## Finished tasks

Checked boxes would pile up in `TASKS.md`, which every worker reads. So they move to `COMPLETED.md`, grouped by sprint, each with its ID, pull request, worker and merge date. A checked box without an ID or a merged pull request stays and is reported. `workq sprint close` does this as part of the sprint's final pull request, and `workq tidy` does it through a pull request in a repo without an open sprint. Nothing else writes that file, so results never conflict over it. The format is in [docs/CLAIMS.md](docs/CLAIMS.md#finished-tasks).

`workq show` lists finished tasks, and `workq show ID` shows one in full, including its earlier attempts. With `--reverse`, either list is in the opposite order. It combines `COMPLETED.md`, the claim records and GitHub.

## Submission and recovery

Use a result branch unique to the task and attempt. Record both IDs in the PR. Publish the branch and open the PR, then record the PR number as submitted. Reconcile existing branches and PRs by those IDs before retrying submission or reclaiming an expired lease. An open PR reserves the task for review even after the worker exits. A stale attempt's PR requires explicit maintainer reconciliation if another attempt owns the task.

The result includes the artifact or diff, the checked task, and the checks run with their outcomes. Merging accepts it. Closing unmerged leaves the box open and releases the claim after reconciliation. Surface failed or budget-exhausted attempts with their reason and pause automatic retries for that task until the maintainer releases it. A worker that cannot verify current remote ownership pauses paid execution.

## Local authority and accounting

Each owner chooses trusted repos and task publishers, the agent/backend, spending caps, and when to stop participating. For the pilot, Scott controls what lands on the default branch. Workers take tasks only from that approved source. Changes proposed by a PR become inputs only after acceptance.

Start with a metered API adapter whose requests the worker can bound. Keep the adapter boundary usable for a contributor running a local model. Provider credentials stay on the owner's machine, in the worker process, outside the agent's checkout and shell environment. Each contributor pays their own provider. Assess any future provider adapter against the terms for its actual access method. This is about workq's own calls. An agent that the operator already has MAY use whatever plan or API account the operator set it up with: each operator is responsible for its terms, and workq never logs in, reads a login or switches accounts. Account rotation is outside v0.

Enforce per-task and daily limits locally before each model call. Use a durable local ledger and reserve a conservative upper bound covering the input, allowed output, and other billable features enabled for that adapter. Decline a call if it cannot be bounded or either cap would be exceeded. Settle against reported usage. Retain the reservation across a crash or ambiguous response until reconciled. Serialize reservations across local workers sharing the budget. The per-task cap applies across retries by that contributor. Record repo, task, attempt, source revision, usage, cost, and exit reason. The project can inspect submitted work without receiving a contributor's keys or private billing ledger.

**Sharing costs.** The ledger stays on its owner's machine. So that a group can weigh cost against benefit, a worker can report each attempt's total cost, model and token counts. This is on by default in a private repo, and people are told when they join. In a public repo it is off unless the contributor turns it on. Paused and failed attempts report too. A cost nobody reported is shown as unknown, never as zero. Reports are for analysis and prove nothing.

Reported costs are kept only on `work-queue`, never on the default branch or in a pull request. A group that wants to publish its project can then push the default branch alone to a new public repo, and leave costs, claims and pull requests behind. Do not make the original repo public, because `work-queue` would become public with it.

## Construction plan

`TASKS.md` is the live list. These are the tasks in the order they can be published. A stage goes into `TASKS.md` when everything it needs has been merged, and individual tasks can go earlier if their own prerequisites are in. Use a fake backend for coordination and spend tests.

**Built:** stages 1, 2 and 4, and stage 3 except for the parts below. `workq --help` lists the commands there are.

**Not built, or only in part:**

- **Isolation.** Each attempt has a checkout of its own, which `workq start` and `workq worker` make. But the agent runs with the operator's rights, and only chat secrets are kept out of its environment.
- **Dollar limits and costs.** The ledger, the prices and both API adapters exist, and only `workq check-backend` uses them. `workq worker` limits tasks, hours and minutes, and does not know what an agent costs. Nobody's costs are reported, so nothing under "Sharing costs" exists yet.
- **Local policy.** The operator's own settings file has the agent's command and the limits. It has no list of trusted repos or task publishers.
- **The [release exercise](#release-exercise)** with two people.

**Built beyond the first plan,** because using workq showed the need:

- **For the lead:** `workq publish` and task templates, `workq hold`, `workq review`, `workq revise`, `workq merge` with a test of the merged result, standing orders, and a list of leads that keeps a lead's commands to them.
- **For workers:** `workq start`, `workq save`, and `workq propose` for ideas.
- **To see what goes on:** `workq watch`, `workq who`, `workq summary`, `workq worker --status`, and `workq commands --json` for programs that show what workq prints.
- **Around it:** settings files for the repo and the operator, announcements in IRC and Discord, workers that show themselves in the IRC channel, version floors for tasks, and a [guide for forks](docs/FORK.md).
- **For paid calls:** `workq ledger`, `workq prices` and `workq check-backend`.

**Stage 1: independent pieces.** Read tasks from Markdown. Read and change claim records. Reserve spending before it happens.

**Stage 2: commands on top of them.**

- Edit TASKS.md: check a box, add an ID comment, or insert a follow-up beneath a task, leaving every other byte unchanged. Needs the task reader.
- `workq claim`, `renew`, `pause` and `release`, including the target branch described under Sprints. `claim` applies the selection rules in `docs/CLAIMS.md`, including duplicates, expired claims with an open PR, and records that lost their box. Needs the task reader and claims.
- The backend interface and a fake backend. Every call goes through the ledger, and a call that cannot be bounded is declined. Needs the ledger.
- `workq status`: which unchecked tasks are available, waiting, running, awaiting review, or paused, and why. Needs the claim commands.

**Stage 3: one complete attempt.**

- The first metered API adapter, for Anthropic, with calls bounded before they are sent. Needs the backend interface. Publish it as soon as that lands, so that accounting can be checked against real charges early. A second adapter, for OpenAI and anything that speaks its Chat Completions API, such as a gateway or a local server, follows once the first has handled real calls. [docs/BACKENDS.md](docs/BACKENDS.md) says how to use both.
- Run a claimed task in an isolated checkout at the recorded base. Capture the deliverables and verification results, and keep provider credentials out of the agent's checkout and environment. Needs the backend interface.
- `workq submit`: push, open the PR, and record it. Reconcile after a crash following PR creation, a PR closed without merging, and a stale worker returning after reassignment. Needs the claim commands and the TASKS.md editor.
- `workq sprint`, `workq sprint open` and `workq sprint close`, as described under Sprints. Needs the claim commands.
- `workq init`: set up a repo in one step, replacing the manual setup in `docs/quickstart/`. It adds the starter files, creates `work-queue`, and protects both branches, after showing the plan and asking. The files are pushed straight to a default branch that is not protected yet, and go through a pull request otherwise. Existing files and existing protection are left alone. Needs the claim commands.
- `workq reject PR --reason`: close a result without merging and release or pause its task. Needs the claim commands.
- `COMPLETED.md` and `workq show`, as described under Finished tasks. Need the sprint commands and the claim commands.
- Local policy: the owner's trusted repos, task publishers, backend, and caps, read from a file outside any repo. Needs the ledger. Built in part: see above.

**Stage 4: the worker.** `workq worker` runs an agent that the operator already has, such as Claude Code, as the command in `[worker]` of the operator's own settings file.

- **Bookkeeping.** workq claims or resumes a task, makes its checkout, and gives the agent a prompt that comes with workq, with the rules of `docs/BOOTSTRAP.md` that still apply. While the agent runs, workq saves the work and renews the claim, because an agent might not. Afterwards it pauses a claim that was neither submitted nor paused, and changes nothing if another attempt owns the task.
- **One agent per attempt.** It sets `WORKQ_ATTEMPT` for the agent, and refuses to start when that is set, so an agent cannot start a worker inside its own attempt. Without an ID it picks one from the GitHub login that no other worker uses.
- **Going on.** It takes one task after another, change requests on its own pull requests first, and waits while there is none without running anything that costs tokens. Ctrl-C finishes the run at hand, and a second one ends it. Three runs in a row without a submission stop it.
- **The operator's limits.** `tasks_per_day`, `hours` and `minutes_per_task`, counted and kept on the operator's machine.
- **No isolation and no cost limit.** The agent has the operator's rights, and workq cannot tell or limit what it spends. The documents say so plainly, and how to limit the agent in its own settings.

**Dropped:** a loop of workq's own that calls a model through an adapter. The agents that people already have do that better. The adapters stay for `workq check-backend`.

**Later:** dollar limits and isolation, as the next section says. Also revise `docs/ENLIST.md` and finish `docs/quickstart/`, tested by an agent that has seen neither.

## The way to 1.0

1.0 keeps one promise: **a small group that trusts each other can let their agents work on one project for a week, each within their own limits, without anybody having to repair the queue by hand.**

Each milestone is a question, and its version is released when a real test has answered it. Everything smaller goes into point releases. This is a frame: the tasks of a milestone are planned when it is next.

| Version | Question | What answers it |
|---|---|---|
| 0.6.0 | Does it recover by itself? | The [release exercise](#release-exercise): two people with `workq worker` on two machines, one of them with Windows |
| 0.7.0 | What does it cost, and what do we get for it? | Each attempt reports its model, tokens and cost, and what nobody knows is shown as unknown. Dollar limits per task and per day hold. Models are compared on the same tasks |
| 0.8.0 | Can it be left alone? | Isolation as an option, which workq's own lead and workers use too, a list of trusted repos and task publishers, and a night in which neither the owner nor a lead steps in |
| 0.9.0 | Can others do it? | A group that had no part in building workq sets it up from the documents alone and uses it for a week |
| 1.0.0 | Can people rely on it? | Nothing new since 0.9. The claim format, the settings, the `--json` output and the commands stay compatible from here on |

workq does not make an agent's calls. So for 0.7.0 it can refuse to start the next task, and can stop a running one only if the agent reports its usage as it goes. In the release exercise for 0.6.0, the cap that one worker reaches is therefore `tasks_per_day` or `minutes_per_task`.

After 0.7.0, contributors can state an offer, such as an amount of tokens between 8 and midnight, for the lead to plan with. Contracts with consequences wait until after 1.0, and start with a look at formats that exist already.

## Backlog

Ideas that are not published yet, roughly in order. The names are not final. They are here and not in `TASKS.md`, because workers would claim them there.

- `step done`: check a step's box, commit and push.
- `next --worker ID`: print the one thing to do now.

## Release exercise

[docs/EXERCISE.md](docs/EXERCISE.md) leads through it step by step.

Building through the queue tests the protocol. This tests the software, with real budgets. Two people run `workq worker` on separate machines, with their own GitHub accounts, agents and limits.

They compete for one task, then take separate tasks. Stop one mid-task, recover its claim, and verify that the returning worker respects the new owner. Let one reach its cap. Merge one result and close another. Check the boxes on the default branch, PR history, claims, and each operator's local records against what happened.

[docs/DOGFOOD.md](docs/DOGFOOD.md) records every time someone had to intervene between publishing a task and reviewing its result, and why, from the first task onward. Use those interruptions to choose the next feature. Defer an explicit contract between repo owners and contributors (for example, whether the owner or the worker sets each timer), priorities, per-task model requirements, Issues integration, webhooks/pub-sub, and a hosted scheduler until there is a concrete need.
