# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands

- [x] (glance) Let each command say in `workq commands --json` how to take a quick look at it, and whether it belongs in an overview of the queue.
  Why: a program that shows what workq prints has to know which commands it may run by itself. `mutates` is not enough: `workq worker` can change things, but `workq worker --status` cannot, and `workq watch` changes nothing but does not end. So such a program needs its own list, which goes stale when a command is added or changed. It also has to know which few of them to show first. About ten commands can be looked at, but somebody who wants to know how the queue stands needs only some: what is open and who has it, what their own workers do, and what was finished. `settings` or `prices` are not part of that. workq should say so once, instead of each program choosing for itself.
  Not part of this: what the commands print, and anything about a particular program that reads this.
  Done when: <!-- workq:wq-d6fe076a -->
  - [x] Each command has `glance`: the arguments for a look that needs nothing else, ends by itself and changes nothing, such as `["--table"]` for `status` and `["--status"]` for `worker`. It is null if there is none, as for `watch` and `merge`. It is set beside `workq_mutates`, and a test fails if a new command does not say.
  - [x] Each command has `overview`: a number if its look is one of those few, and null if not. The numbers give the order in which to show them, from 1. To begin with, `status` is 1, `who` 2, `worker` 3 and `show` 4. A test fails if two commands have the same number, or if one has a number and no `glance`.
  - [x] A test runs every `glance` in a prepared repo, and checks that it ends and leaves the repo, its remote and the operator's files as they were.


## Project

- [x] (claude-pane) Add an optional Claude Code pane that shows what workq prints, and nothing else.
  Needs: glance
  Why: I want to see the queue beside the conversation instead of having an agent tell me that my worker is still waiting. The pane must not become a second place that decides what the queue means, or go stale while the CLI grows. So it asks `workq commands --json`, where `glance` says how to look at a command and `overview` which few to show first, and shows the text as printed. A new command appears in it without an edit. I have tried this on my machine, with one code file of about 115 lines.
  Not part of this: colours, counts or filters of its own, buttons that act on the queue, starting workers, and panes for other agents. What the pane lacks is proposed as output of workq first.
  Done when: <!-- workq:wq-f779fec3 -->
  - [x] It is in a folder of its own, `contrib/claude-code/`, and is not in the installed package. Nothing in `workq/` knows about it, and deleting the folder breaks nothing else.
  - [x] The only command of workq that it names is `workq commands --json`. It runs only what has a `glance`, and with exactly those arguments.
  - [x] `/workq` shows the overview: only the commands that have a number in `overview`, in that order, each open. `/workq --all` adds the others that have a `glance` below them, closed. A click on a heading opens or closes it, and the choice is kept.
  - [x] Each heading is the command that it shows. Below it are the time of the last look and the text as printed, cut only to the width of the pane. If a command fails, its error takes the place of the old text, so nothing old passes for new.
  - [x] Cloning the repo does not turn it on. It runs only the commands that are open, at most once a minute each, and makes no model call.
  - [x] It has a test of its own, which needs Claude Code and so does not run on GitHub. The pull request says how it was run and what it showed.
  - [x] A short README in the folder says how to turn it on and off, and that it depends on a feature of Claude Code that may change. If that breaks it and nobody repairs it, the folder can go.


## Settings


## Leading


## Documentation

## Chat

- [x] (discord-announce) Let `workq watch --chat` announce the queue in a Discord channel.
  Why: some of this project's people are on Discord and not on IRC. A Discord webhook takes one HTTPS request for each message, so it needs no connection that stays open, no bot and no new dependency. It only sends, which is all that the announcer does.
  Not part of this: reading anything from Discord, showing who is online, messages from `workq worker`, and a bot account. Do not ask for a real webhook: the lead tries it with one before the merge.
  Done when: <!-- workq:wq-aa8d42f6 -->
  - [x] A chat with `protocol = "discord"`, such as `[chat.discord]`, can be announced in with `workq watch --chat discord`, if both settings files say `enabled = true`. It posts the same news as for IRC, at the same pace, and after an outage tells what was missed in the same way.
  - [x] The webhook's URL is a secret, because whoever has it can post. It comes only from the environment variable that `webhook_env` names in the operator's own file. A webhook URL in either settings file, or `webhook_env` in the repo's file, is an error that says where it belongs and does not repeat it. No output, error, log or `--json` shows the URL or its token, also when a request fails or is redirected.
  - [x] It sends only to `https://discord.com/api/webhooks/...`, checks the certificate and follows no redirect.
  - [x] Text from the queue cannot notify anybody, such as with `@everyone`, and cannot pass for formatting or a hidden link. A message is never longer than Discord accepts, and its link stays whole.
  - [x] When Discord asks it to slow down, it waits as long as it is told. If the webhook is gone or refused, it stops and says so. Otherwise it tries again, waiting longer each time.
  - [x] `workq settings` says whether the chat may be used and what is missing. The quick start says how to set it up, that one announcer for each project is enough, and that the URL must not be committed or posted.
  - [x] Tests cover each point with a stand-in server or transport, without network.

- [x] (worker-presence) Let `workq worker` sit in the project's IRC channel and show whether it is working or waiting.
  Why: this is Scott's idea, and I want it too. When the agents were in the channel, there was a draw to being at the water cooler while the workers did their work: seeing who else was there, and dropping in. It cost tokens because the agents themselves were connected. `workq worker` is a program, so it can be there without spending any.
  Not part of this: connecting the agents, taking instructions from the channel, and Discord.
  Done when: <!-- workq:wq-17f77945 -->
  - [x] `workq worker` joins the channel under its worker ID if both the project's and the operator's settings allow that chat, and the operator has also turned on a switch of its own for this in `[worker]`. The switch is off by default, so whoever allowed the chat only for announcements sees no change.
  - [x] It is set to away while it has no work or is outside its hours, with a message that says which. While it works, it is not away, and the channel can see which task it has. `/who` shows who is there and who is away.
  - [x] Work never waits for chat: if the server cannot be reached or the connection drops, the worker carries on and tries again later.
  - [x] What people write in the channel never reaches the agent, and being there starts no model call.
  - [x] The documentation that says workers are not in the channel now says what is there and what is not.
  - [x] Tests cover each point without a real server.


## Worker

- [x] (workers-up) Let `workq worker --status` say which workers are up, also while they wait.
  Why: it shows the runs of agents, and a worker that waits has none. So `running now: nothing` means either that a worker waits for a task or that none was started. After a crash or a restart of the machine, an operator cannot tell which, and finds out when a task stays unclaimed.
  Not part of this: workers on other machines, and writing anything about a waiting worker to `work-queue`.
  Done when: <!-- workq:wq-d760f7a6 -->
  - [x] `workq worker --status` lists each worker that is up on this machine, for all repos of this user, with its ID and repo, and says whether it runs an agent, waits for a task, or waits for a limit and until when.
  - [x] A worker that has ended is not listed, also after a crash, and nobody has to clean up for that.
  - [x] `--json` prints the same facts, as it does for `workq status`. Both still change nothing.
  - [x] Tests cover each point without waiting in real time.

- [x] (worker-commands) Let an operator give a worker ID its own agent command.
  Why: `[worker]` holds one `command`, so all workers of one operator on a machine run the same agent and model. I want to run a large model and a smaller one side by side, so that not every task costs what the large one does. With `workq claim TASK --worker ID`, I could then also keep a hard task for the large one. Today that means editing the file between starts. A second settings file through `XDG_CONFIG_HOME` is no way out, because `gh` looks for its login there too.
  Not part of this: starting several workers with one command, choosing an agent by task, and limits of its own for each worker. `tasks_per_day` and `hours` stay one limit for everything on the machine.
  Done when: <!-- workq:wq-42228be9 -->
  - [x] The operator's settings file can name a command for a worker ID. `workq worker --worker ID` runs that one, and a worker ID without one runs `command` as it does today. Files written for 0.5.0 work unchanged.
  - [x] A mistake in such an entry is an error that turns the worker off, as elsewhere in `[worker]`. In the repository's file it is refused, as `[worker]` is today.
  - [x] `workq settings` shows which worker IDs have a command of their own, and `docs/quickstart` has an example with two models.
  - [x] Tests cover each point, and that two workers with different commands still count towards the same `tasks_per_day`.

## Checks

- [x] (windows-split) Run the tests on Windows in four jobs side by side.
  Why: the Windows job takes about 13 minutes and the Linux ones about 1, so every pull request waits for it. Measured on GitHub's runners on 2027-01-01: starting Git takes about 19 ms on Windows and 0.8 ms on Linux, and about 110 starts a second is the most one Windows runner does. More processes on one runner or another drive do not help, and real-time virus scanning is off already. More runners should.
  Not part of this: making single tests faster, and the Linux jobs. Pushing a change to a workflow needs a login with the `workflow` scope, which `gh auth status` shows.
  Done when: <!-- workq:wq-f66a6225 -->
  - [x] `python3 -m tests.parallel` can run one of several parts of the tests, such as the second of four. Every test is in exactly one part, which part does not depend on the machine, and the parts take about equally long on Windows.
  - [x] Each part fails unless all its tests run and pass. Tests check that the parts together are all tests, with none twice, and that a part that does not exist is refused.
  - [x] Every pull request that ran the Windows job now runs the four, each with a name that starts with `Python 3.x on Windows`. One that fails does not cancel the others.
  - [x] The pull request's own checks are green, and its description says how long each of the four took. `AGENTS.md` says how to run one part.

## Watching

- [x] (watch-merged-revise) Stop `workq watch` from reporting change requests on finished pull requests.
  Why: a lead may merge a pull request without waiting for the answer to a change request. The request then stays open in the record, and every start of `workq watch` reports it again, as it does now for PR 198 of this repo.
  Done when: <!-- workq:wq-0bf17992 -->
  - [x] An unanswered change request is not reported once its pull request is merged or closed, with and without `--worker`, `--once` and `--json`. On an open pull request it is reported as before.
  - [x] If it cannot be seen whether the pull request is open, the request is reported, so that none is lost.
  - [x] Tests cover each point.

- [x] (visible-controls) Show control characters in text from the queue instead of sending them to the terminal.
  Why: the reasons of change requests, pauses, releases and holds are text that somebody else wrote. An escape sequence in one can clear the screen, change what earlier lines say or set the window's title. `workq review` shows such characters in a visible form already, with `_visible` in `workq/reviewing.py`.
  Not part of this: what `--json` prints, which escapes them already, and the text kept on `work-queue`.
  Done when: <!-- workq:wq-11f84e0e -->
  - [x] `workq watch`, `workq submit`, `workq status`, `workq show` and the messages of `workq claim` and `workq start` show control characters in such text in the same visible form as `workq review`, with one shared function. Line breaks and tabs stay as they are.
  - [x] The pull request names every other command that prints such text, and either covers it or says why not.
  - [x] Tests check each of the commands named above with an escape sequence in the text.

- [x] (who-is-here) Show who is in the queue with me, and what each of them is working on.
  Why: when I look at the queue, I want to know who is in it with me and what they are working on or waiting on. Today I have to put that together from `workq status`, `workq show` and `workq watch`. `workq summary` lists workers, but leaves out tasks that a sprint has finished and not delivered yet, and does not say what anyone is doing now.
  Not part of this: workers that only wait, which the queue does not know about, and writing anything new to `work-queue`. Issue 209 covers waiting workers on one's own machine, and the task below those of other people.
  Done when: <!-- workq:wq-ee20836b -->
  - [x] One command lists everyone who did something in the queue recently, the latest first, with the worker ID, the GitHub login behind it if that is known, what they did last and when.
  - [x] For a worker that holds a task, it says which one, and whether it is being worked on, waits for review or has changes requested.
  - [x] It has `--json`, as `workq status` does, and changes nothing.
  - [x] Tests cover each point.

<!-- end of tasks -->
