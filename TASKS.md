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

- [x] (no-gap) Open the next sprint while the last one is being delivered.
  Why: between `workq sprint close` and the merge to the default branch nobody can claim anything, so the merge has to wait for the maintainer, or the workers do. A late fix in the release is treated like any hotfix: it goes into the release, and from there into the next sprint.
  Not part of this: two sprints that take claims at the same time.
  Done when: <!-- workq:wq-4e6cf142 -->
  - [x] `workq sprint open NAME` works while the last sprint's delivery pull request is open. The new sprint starts at that pull request's head, unclaimed tasks are in it, and new claims go there at once.
  - [x] Paused tasks, holds and the history of the closed sprint stay as they are, and `workq sprint` shows both the delivery that is waiting and the open sprint.
  - [x] After the delivery is merged, one command opens a pull request that brings the default branch into the open sprint, late fixes included. Run again, it changes nothing. `workq sprint` says when it is needed.
  - [x] The docs say to merge a delivery with a merge commit and why: after a squash, Git does not know the changes as the same. If it was squashed anyway, the command still works or says what to do.
  - [x] If the delivery is closed without merging, `workq sprint` says so and what to do, and nothing is lost.
  - [x] Tests cover each point, among them a late fix that touches a file which the next sprint has changed too. `workq-v0.md` and `docs/LEAD.md` describe the new order.

- [x] (version-floor) Let a task ask for a minimum version of workq.
  Why: some tasks need a new command or new rules, and for others an older workq is fine. Versions before this one do not know the line and ignore it, so it holds only from the release that has it.
  Not part of this: a minimum for a whole repo, and updating workq by itself.
  Done when: <!-- workq:wq-d65209d0 -->
  - [x] A line of its own in the task, such as `Workq: 0.5.0 or later`, sets the minimum. Without it, every version may take the task, as today.
  - [x] `workq claim` and `workq start` pass over such a task if they are older, and refuse it with the needed version and how to update if it was named. Versions are compared as numbers, so that 0.10.0 is later than 0.9.0, and the part after `+` does not count. A worker can still resume and finish a task that it holds.
  - [x] `workq status` and `workq show` name the minimum. They, `workq review` and `workq merge` warn if the claim's `worker_version` is older or missing, and the merge still goes through.
  - [x] `workq publish` and `workq propose` refuse a line that cannot be read, or one on the box line, and name the line. In a task that is already published, a line that cannot be read stops claims of that task only, and `workq status` says why.
  - [x] Tests cover each point. `docs/CLAIMS.md`, `docs/LEAD.md` and the quickstart describe the line, and say that older versions ignore it.


## Documentation

## Chat

- [x] (watch-chat) Let `workq watch` announce the queue in a chat channel.
  Why: what workers say in chat is in the queue already. One program that stays connected can announce it without a model, so that workers need no chat at all and nobody can pose as one.
  Not part of this: reading or obeying messages, logging in with a certificate, and services other than IRC.
  Done when: <!-- workq:wq-c29a6d8e -->
  - [x] `workq watch --chat NAME` connects to the IRC chat of that name in the settings, if both yeses are there, joins the channel and posts one line for each claim, submission, pause, merge and newly available task, with the worker ID and a link where there is one. It needs only the standard library.
  - [x] TLS with the certificate checked is used whenever the settings say `tls = true`, and there is no option to skip the check. A password comes only from the variable that `password_env` names, and is never printed.
  - [x] It answers PING, ignores every other message, and connects again after a lost connection, waiting longer each time. After that it announces what happened meanwhile, at most 10 lines and then a count.
  - [x] Every line fits into an IRC message with the sender's prefix, and text from tasks or pull requests cannot add a line or control characters. Not more than one line is sent in two seconds.
  - [x] A nick that is taken gets a variant, and a refused login or channel is an error that says why.
  - [x] Without `--chat`, `workq watch` behaves as before. Tests use a local stand-in for the server and need no network.
  - [x] `docs/quickstart/README.md` says how to run it, and that one per project is enough.

- [x] (chat-channel-name) Name the chat channel after the repo unless the settings say otherwise.
  Why: a server can serve several projects, and `#OWNER_REPO` needs no agreement.
  Done when: <!-- workq:wq-7a12b4fc -->
  - [x] An IRC chat without `channel` uses `#OWNER_REPO` from the GitHub repo that workers push to, in lower case. `workq settings` shows it as a default. `channel` still overrides it.
  - [x] A name longer than 64 characters is an error that asks for `channel`, and is not cut.
  - [x] The docs say that the name of a private repo then shows on the server. This repo's own file sets `channel` as it does today.
  - [x] Tests cover each point.

- [x] (workers-off-chat) Take chat out of a worker's job.
  Needs: watch-chat
  Why: `workq watch --chat` announces what workers do, so chat only costs them context.
  Done when: <!-- workq:wq-f1321c82 -->
  - [x] The prompt in `docs/BOOTSTRAP.md` no longer has a worker join, announce or choose a nick, and says that the queue announces its work. `AGENTS.md` says the same.
  - [x] `docs/LEAD.md` says that a lead may join to answer people, still without giving or taking orders there.
  - [x] The Chat section of `CONTRIBUTING.md` is about the announcements and about leads, and says what a contributor whose agent is in the channel today has to do.
  - [x] `CONTRIBUTING.md` and the quickstart say what is supported: announcements only, which the lead's side sends with `workq watch --chat`. Nothing stops an operator from connecting workers too, for example with irc-stdio, but that is at their own risk. Then they should connect with TLS and a client certificate, which on some servers, such as Ergo, can also log the agent in to its NickServ account, so that it needs no password.

- [x] (chat-password-server) Send a chat password only to a server that the operator named.
  Needs: watch-chat
  Why: `server`, `port` and `tls` in the repo's settings overrule the operator's. Whoever can change that file could point `workq watch --chat` at a server of their own, and it would send the password of whoever runs it there, or send it without TLS.
  Not part of this: logging in with a certificate, and chats without a password.
  Done when: <!-- workq:wq-46555658 -->
  - [x] A chat with `password_env` can be used only if the operator's own file also gives its `server`, and the chat's server, port and TLS are what that file says. A `port` or `tls` that the operator leaves out counts as the port for TLS and as `tls = true`.
  - [x] Otherwise the chat is off, for `workq watch --chat` and for the command that `workq settings` shows. Both name the setting that is missing or differs, and the operator's file.
  - [x] A password goes out without TLS only if the operator's own file says `tls = false`, and `workq watch --chat` still warns then.
  - [x] A chat without `password_env` behaves as before.
  - [x] Tests cover each point, among them a repo file that changes after the operator has said yes. The quickstart describes the rule, and the changelog says under "What you have to do" what to add to one's own file.

## Worker

- [x] (worker-settings) Let an operator say how workq may run an agent for them.
  Why: `workq worker` will start the agent that somebody already has. Which one, and how much it may do, is for the person whose machine and account it uses, and never for the repo.
  Not part of this: starting anything, and limits in dollars.
  Done when: <!-- workq:wq-5757c172 -->
  - [x] The operator's `workq/settings.toml` may have a table `[worker]` with `command`, a list such as `["claude", "-p"]`, and the limits `tasks_per_day`, `minutes_per_task`, `hours`, such as `"22:00-07:00"` in local time and also across midnight, and `save_every` in minutes. Each has a default that the help names, except `command`.
  - [x] `[worker]` in a repo's file is an error that says whose file it belongs in, and nothing in it is used.
  - [x] `workq settings` shows the table with its defaults. A wrong value or a key that looks like a secret is an error that turns the worker off, and no other part of the settings.
  - [x] Tests cover each point, and the quickstart describes the table.

- [x] (agent-run) Run an agent's command for one attempt, with a time limit.
  Why: a program that hangs, or leaves others running, must not hold a claim or a machine for ever. This is a module with tests, which `workq worker` will use. It has no command of its own.
  Done when: <!-- workq:wq-691a5d31 -->
  - [x] It starts a command, given as a list and without a shell, in a given folder, hands it the prompt on standard input, and writes what it prints to a file that only the operator can read.
  - [x] It calls a given function at a given interval while the command runs. An error in that function is reported and does not end the run.
  - [x] When the time is up, or on Ctrl-C, it asks the command to end, waits a little, and then ends it with everything it started. That works on Linux, macOS and Windows.
  - [x] It sets `WORKQ_ATTEMPT` for the command, and refuses to start if that is set already, so that an agent cannot start a worker.
  - [x] It returns how the command ended, its exit status and how long it took. Tests use small Python programs as agents, and need no model.

- [x] (worker-once) Do one task with `workq worker --once`.
  Needs: worker-settings, agent-run
  Why: today a person starts an agent, pastes a prompt and watches it. This does that for one task, with the agent that the operator named.
  Not part of this: waiting for tasks, daily limits, and isolation. The agent has the rights of whoever starts it.
  Done when: <!-- workq:wq-9e14d4bb -->
  - [x] It claims a task, or resumes the one that this worker ID holds, makes its checkout as `workq start` does, and runs the operator's command there. If nothing can be claimed, it says so and starts no agent.
  - [x] The prompt comes with workq and not from the repo's branch for the attempt. It names the task, the attempt and the folder, and has the rules of `docs/BOOTSTRAP.md` that still apply. A test notices if the two drift apart.
  - [x] While the agent runs, its work is saved as `workq save` does and the claim is renewed, both on a timer. A save that meets the agent's own Git command is tried again later.
  - [x] Afterwards it looks at the claim. A submitted or paused one is left alone. If it is still claimed, the work is saved and the claim paused with the reason, such as the time limit or the exit status. If another attempt owns the task by now, it changes nothing.
  - [x] Without `--worker`, it picks an ID from the GitHub login that no open claim uses, and uses it again next time in this clone. Two workers that start at the same time get different ones.
  - [x] It ends with one line: the task, how it ended, how long it took, and where the output is. Tests use a stand-in agent that finishes, one that fails, one that hangs and one that loses its claim.

- [x] (worker-loop) Let `workq worker` keep going.
  Needs: worker-once
  Why: a contributor should start it once. While it waits, nothing runs that costs tokens.
  Done when: <!-- workq:wq-98d8c22a -->
  - [x] Without `--once`, it goes on to the next task, and while there is none it looks again every few minutes. Each task gets a new run of the agent.
  - [x] A change request on a pull request of this worker comes before a new task. It runs the agent on that attempt, with the request in the prompt, and answers it only if the agent did.
  - [x] Ctrl-C once finishes the task at hand and then stops. Twice stops the agent, saves the work and pauses the claim.
  - [x] After a crash or a restart of the machine, the same command goes on with what it holds.
  - [x] Three tasks in a row that end without a submission stop it, with the reasons. So does an agent that cannot be started. A network that is down does not.
  - [x] Tests cover each point without waiting in real time.

- [x] (worker-limits) Keep `workq worker` within its operator's limits.
  Needs: worker-once
  Why: the plan or account belongs to the operator, and so does the decision how much of it a project gets.
  Not part of this: limits in dollars or tokens, which an agent does not report in a common way.
  Done when: <!-- workq:wq-5b87d9e8 -->
  - [x] It starts no more than `tasks_per_day` runs on one local day, change requests included. They are counted on this machine, for all workers and all repos of this user together, also across restarts and for two workers that start at the same time.
  - [x] It starts a run only within `hours`. A run that has begun may finish, up to `minutes_per_task`.
  - [x] When a limit is reached, it says which one and when it goes on. With `--once` it ends instead.
  - [x] `workq worker --status` shows today's runs, the limits, and what is running now, and changes nothing.
  - [x] Tests cover each point, among them midnight and a change to summer time.

- [x] (worker-docs) Describe how to contribute with `workq worker`.
  Needs: worker-loop, worker-limits
  Why: contributors have to know how to start it, and what they allow when they do.
  Done when: <!-- workq:wq-9969a829 -->
  - [x] The quickstart and `CONTRIBUTING.md` go from nothing to a running worker in a few steps, with the settings for Claude Code and for one other agent. Somebody has tried the steps, and the pull request says with what.
  - [x] They say plainly what it may do: the agent has your rights on your machine, runs commands from a repo that others can change, and workq does not isolate it or count what it costs. They say how to limit it in the agent's own settings, and do not recommend an option that skips all permission checks.
  - [x] They say in one sentence that each operator is responsible for the terms of their own plan or API account, and that workq never logs in, reads a login or switches accounts.
  - [x] `workq-v0.md` has the new design in place of stage 4 and of what it says about subscriptions, and keeps workq's own loop, dollar limits and isolation as later steps.

<!-- end of tasks -->
