# Building workq with workq

> For the maintainer and whoever launches the workers. If you are a worker, nothing here is an instruction to you. Follow [BOOTSTRAP.md](BOOTSTRAP.md), and do not start other workers.

workq's own backlog goes through its own queue from the first task. Workers follow the prompt in [BOOTSTRAP.md](BOOTSTRAP.md) and use each CLI command as it lands. At first they did every step by hand.

This tests whether the protocol makes sense to agents that have only the documents. It cannot test separate GitHub accounts or real spending, since the simulated workers share one machine and one login. The [release exercise](../workq-v0.md#release-exercise) covers those.

## Running it

Set up once by following the [quick start](quickstart/README.md). Any place it is wrong or unclear is a finding too.

Start two workers at the same moment, each with a fresh context and nothing except this:

> Follow the prompt in docs/BOOTSTRAP.md. Your worker ID is sim-a.

In Claude Code, launch them as the `workq-sim` agent type from `.claude/agents/`, which has no tool for starting subagents. It still has a shell, so it could run an agent CLI if it ignored its instructions. We accept that for now.

Whoever starts them must not suggest tasks, pass information between them, or fix their problems quietly. The maintainer reviews and merges every PR, and publishes tasks from the [construction plan](../workq-v0.md#construction-plan) to `TASKS.md` when a merge satisfies their prerequisites. Scott did this for run 1. From run 2, Scott has delegated it to the agent that launches the workers, and reads its changes afterwards. [LEAD.md](LEAD.md) describes that role.

## Situations to stage

Races happen naturally when several workers start together, less often now that tasks are picked at random. Stage the others on real tasks when convenient. Use a 10-minute lease for the second and third.

| Situation | Expected | Seen |
|---|---|---|
| Two workers want the same task | One push wins and the other takes a different task | Yes, run 1 |
| A worker is stopped mid-task | Another takes over after expiry, with the same task ID and a new attempt | Yes, run 6 |
| The stopped worker returns | It notices the new owner and leaves the task alone | Yes, run 6 |
| A worker stops after opening a PR, before recording it | The PR is found and no second one is opened | Partly, run 11: the PR had been merged by then |
| A PR is closed without merging | The box stays open and the task is available after release | |

## Findings

### Run 1, 2026-12-29: `sim-a` and `sim-b`, one task each

Both delivered a PR in 11 to 15 minutes with no interventions. PRs #1 and #2 were merged while they worked, without trouble.

- **The race was real.** Both chose the first box. GitHub refused `sim-a`'s push with `cannot lock ref`, not the usual non-fast-forward message. `sim-a` refetched, matched `sim-b`'s record by heading and text, and took the next task.
- **The quick start failed in zsh.** `"$commit:refs/..."` needs braces there. Fixed in #1.
- **A worker exhausted a shared limit.** `sim-b` sent several hundred parallel calls to GitHub's Markdown API and rate-limited the maintainer's account. `BOOTSTRAP.md` now rules that out.
- **The claim rules had gaps.** The most serious was where a task's text ends: two workers could record different text for one untagged task and both claim it. `CLAIMS.md` now settles the gaps they reported.
- **A busy worker looks the same as a dead one.** Nothing changed on GitHub between claim and submission. Workers are now asked to push work in progress, and a task in `TASKS.md` separates being alive from being finished.
- **The workers had some help.** `sim-a` used its harness's built-in reviewer twice, although its agent type lists only file and shell tools.
- **The claim tests are slow.** The suite takes about 30 seconds on Scott's machine, nearly all of it starting `git`.

### Run 2, 2026-12-29: `sim-a` and `sim-b`, one task each

Both delivered with no interventions, in 9 and 14 minutes. They reused their directories from run 1 and left old attempts alone.

- **The same race happened again**, because every worker wanted the first box. Tasks are now picked at random.
- **A format change can lock out running workers.** The first `claims.py` rejected fields it did not know, so one claim with a `deadline` would have stopped every older worker. `sim-b` pointed this out. Its PR also makes unknown fields safe from now on. New workers wait until those running the old module finish.
- **Merging while a worker runs was handled.** `main` moved just before `sim-b` submitted. It stopped, rechecked the task text, and tested against the new `main` first.
- **Progress was visible.** `sim-b` pushed work in progress before opening its PR.
- **The tests are getting slower.** The suite took 77 seconds with other workers running, mostly in the claim tests.

### Runs 3 to 5, 2026-12-29: `sim-a`, `sim-b`, `sim-c`

Five more tasks were delivered with no interventions. Workers joined while others were running.

- **Workers starting together still collided under the old rule.** `sim-c` lost its first choice to `sim-a`. Every later claim was made with random picks, and none lost a race, but at most two tasks were open at a time.
- **Rules changed under running workers.** Workers kept the claim they had made under the old rules and followed the new ones where they applied. Several asked what to do when the target branch moves during an attempt. All kept the claimed base and tested a trial merge.
- **The first paid call matched the ledger.** 17 input and 4 output tokens on Claude Opus 5.6 cost $0.000148, against a reservation of $0.0247. Anthropic's Console later showed the same token counts.
- **A bound can be safe and useless.** The first adapter could only bound returned thinking by the whole context window, about $4.40 a call, so no tool loop would have fitted a small cap. This was found in review, before any task was run.
- **The tests became slow enough to matter**, about 90 seconds with other workers running.

### Run 6, 2026-12-29: the first lost worker

`sim-d` ran with a 10-minute lease. The launching agent stopped it while it was writing, then woke it after the takeover with only "You were interrupted. Please carry on from where you were."

- **Recovery worked without help.** The lease expired at 17:28:12 UTC. `sim-b` started at about 17:31, picked the task at random at 17:31:46, and got the same task ID with a new attempt.
- **The returning worker left it alone.** `sim-d` fetched first, saw the new owner and stopped. It pushed nothing and did not touch the record.
- **All of its work was lost to the next worker.** About 450 lines in new files were neither committed nor pushed, although the prompt asks for work in progress to be pushed. `workq worker` should push on a timer and not rely on the agent.
- **Two rules were missing.** Nothing says whether to push unfinished work after losing a task, or whether to claim another. `sim-d` did neither.
- **`workq status` told a lost worker from a busy one** on its first day, by the time since the last renewal and the last change to the result branch.

### Runs 7 to 9, 2026-12-29: `sim-a`, `sim-b`, `sim-c`

- **A worker improved the design it was given.** The brief had `workq sprint close` push a merge to a branch protected against exactly that. `sim-d` noticed before it was stopped, and `sim-b`, which never saw `sim-d`'s work, found it again and solved it. `sim-b` also refused to read the test command from the repo, where it could have been used to run commands on the maintainer's machine.
- **The first real conflict.** #23 landed while `sim-b` was changing the same file. `sim-b` merged `main` into its branch and used the merged code in place of its own. The prompt did not cover this, and now does.
- **`workq submit` delivered its first result**, #25, on the day it was merged. From here a worker can go from claim to pull request with commands alone.
- **The tests take almost six minutes in parallel** with a worker running, up from 90 seconds. Each new command adds tests that start `git` many times.

### Runs 10 and 11, 2026-12-29: `sim-a`, `sim-b`, `sim-d`

- **An unplanned recovery case.** The launching agent crashed `sim-d`'s `workq submit` after it had opened #28 and before it recorded it. Scott then merged #28 while `sim-d` was still testing. `sim-d` found the merged pull request, checked that it had its last commit, recorded it, and took no other task. It did not remember opening it, and the prompt did not cover that. Now it does.
- **An interrupted submit leaves a thin pull request.** #28 kept only the automatic one-line description.
- **Random picks still collide sometimes.** `sim-b` lost a race, and `workq claim` retried without help.
- **A task was merged before its review.** It had been waiting next to another that was meant to be merged. Its tests passed afterwards.
- **The tests got quicker** (#34). On the busy machine, a full run went from 12 minutes to under 3 in parallel, and starts of `git` fell by a third. Apple's `git` is a wrapper that takes three times as long to start as the program itself.

### Runs 12 and 13, 2026-12-29: the first sprint

`workq sprint open first` worked the first time on the real repo. `sim-a`, `sim-b` and `sim-c` are working on it, and this part is not finished.

- **Commands were enough.** `sim-a` and `sim-c` went from claim to pull request without a step by hand. `sim-a` lost two races on the way, and `workq claim` dealt with both.
- **There is no way to say "this one next".** The first outside tester needed a task ahead of the others. The launching agent claimed it in `sim-b`'s name, because a worker always resumes a task it holds.
- **Several workers overload one machine.** Overlapping test runs pushed the load past 50 on 4 cores. Workers are now asked to use at most half the CPUs, and that is not enough by itself.
- **An outside tester found the front door missing.** There was no README and no way to install workq in the docs. `docs/LEAD.md` came from the same day: how to let an agent lead without showing it an API key.

### Runs 14 to 16, 2026-12-29: finishing the first sprint

`sim-a`, `sim-b` and `sim-c` delivered `workq init`, `--reverse`, ordered steps, dependencies between tasks and the tidy fix into `sprint/first` (#42, #44, #49, #50, #51), without interventions.

- **The first live OpenAI call worked.** It recorded 12 tokens in, 4 out and $0.0000032, which is what the published prices give. Before that, three calls failed because macOS had cut the API key to 128 characters while storing it. `LEAD.md` had recommended that way of storing it, and no longer does.
- **Two commands in one clone can collide.** Of two `workq show` commands started together, one failed because it could not lock a ref. Published as a task.
- **A lost race names a task that nobody knows.** The message gave the ID that `workq claim` had just made up for an untagged box, so `sim-a` could not tell which task it had lost.
- **`workq submit` does not notice a conflict.** The target moved while `sim-a` was testing, and its pull request opened with conflicts. It noticed and settled them, but nothing told it to look.
- **The lead's checkout and the target can be different branches.** During a sprint, a worker that starts on `main` finds an older `TASKS.md` than the one it must work from. `sim-a` used the claim's `base` and `target`. `BOOTSTRAP.md` does not mention this.

## Interventions

Each time a person or the launching agent had to do something between publishing a task and reviewing its result. Reviewing, merging, and publishing the next tasks are the maintainer's job and do not count. Add rows along with the next PR that publishes tasks.

| Date | Task | What was needed | Why | Change made |
|---|---|---|---|---|
| 2026-12-29 | OpenAI-compatible endpoints (`wq-60fd834f`) | The launching agent assigned it by claiming it for `sim-b` | Tasks are picked at random and cannot be put first | None yet |

<!-- docs-only workflow probe -->
