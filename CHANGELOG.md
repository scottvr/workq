# Changelog

workq follows [Semantic Versioning](https://semver.org). Until 1.0.0, any new version may add things and change commands and file formats. From 0.5.5 on, a new middle number, such as 0.6.0, marks a [milestone on the way to 1.0](workq-v0.md#the-way-to-10), and everything between two milestones gets a new last number. Every entry says whether the claim format changed, and starts with what you have to do after updating, if anything.

## Unreleased

What is not released yet is in [changelog/](changelog/), one small file for each change. Read those files to see what the next version will bring, and what you will have to do.

## 0.5.8

Released on 2027-01-01. The dashboard for Claude Code now comes with workq and shows the same facts in several layouts, and leads can merge and deliver without watching the checks.

**What you have to do:**

- **If you contribute to workq itself:** run `git pull` in your clone and start a new agent session.
- **If you use workq in your own repo:** update workq with `uv tool install --reinstall git+https://github.com/scottvr/workq`, or in its virtual environment with `pip install --force-reinstall git+https://github.com/scottvr/workq`. The documents that you copied have not changed.
- **If you run `workq worker`:** stop it with Ctrl-C and start it again after you have updated.
- **If you have the dashboard for Claude Code:** update workq first, then run `workq dashboard install` and start Claude Code again. This replaces `workq-pane@workq-contrib`, whose folder is gone. The layouts that you had chosen are forgotten.

**What is new:**

- **The dashboard comes with workq:** the dashboard for Claude Code is now in every installed workq, and not only in a clone. `workq dashboard install` installs it or brings it up to date, `workq dashboard` shows how it stands, and `workq dashboard remove` takes it out. It runs the workq that installed it, so that does not have to be on your path.
- **More ways to see a look:** the switch in the dashboard now offers each layout that fits the look on screen, out of board, cards, bars, checklist and table, and plain. Click a name to choose it. Your choice is kept for each look.
- **Waiting for checks:** `workq merge PR --commit SHA --wait` waits until every check is done and then merges as without it, and `workq publish FILE --wait` merges its own pull request in the same way. Both say what they wait for, stop at once if a check fails, the head changes or the branch conflicts, and give up after 60 minutes, or as many as `--timeout MINUTES` says.
- **Delivering a sprint:** `workq sprint deliver` shows what delivering a closed sprint would merge, and changes nothing. With `--yes` it waits for the checks, merges, verifies that the default branch has exactly the tested files, and brings it back into the next open sprint. Only leads can run it.

Claim format: unchanged.

## 0.5.7

Released on 2027-01-01. You see at a glance how the project stands, in the terminal and beside your conversation in Claude Code, and work that somebody left behind no longer blocks the rest.

**What you have to do:**

- **If you contribute to workq itself:** run `git pull` in your clone and start a new agent session.
- **If you use workq in your own repo:** update workq with `uv tool install --reinstall git+https://github.com/scottvr/workq`, or in its virtual environment with `pip install --force-reinstall git+https://github.com/scottvr/workq`. Then copy `docs/BOOTSTRAP.md` and `docs/CLAIMS.md` again.
- **Before you use `workq handover` or `takeover_after`:** update every copy of workq that works on your repo. Older ones do not merge the earlier work and do not close its pull request.
- **Before you set `take_over` in your own settings:** update every copy of workq on your computer. Older ones turn the worker off when they find it.
- **If you run `workq worker`:** stop it with Ctrl-C and start it again after you have updated.
- **If you have installed the pane for Claude Code:** update workq first, because the new pane needs it. Then run `git pull` in the clone that you installed the pane from, `claude plugin marketplace update workq-contrib` and `claude plugin update workq-pane@workq-contrib`, and start Claude Code again.

**What is new:**

- **One screen:** `workq overview` shows what waits for a lead, who works on what and for how long, how far the open sprint is, and what happened in the last 24 hours. `--json` prints the same facts, uncut. `workq commands --json` lists it first among the looks at the queue.
- **A dashboard in Claude Code:** the pane in `contrib/claude-code` now opens on what waits for you, who is at work, how far the sprint is and what just happened, and has a view for every other command that can be looked at. `/workq LOOK` opens one of them, and `/workq --all` is gone. Each view can be switched between its design and a plain table. Its [README](https://github.com/scottvr/workq/blob/1a719c3/contrib/claude-code/README.md) says how to turn it on.
- **Handing a task over:** `workq handover PR --reason WHY` frees a submitted task for another worker, who continues the work. With `--for ID` it is held for that worker. `workq start` merges the earlier branch, and `workq submit` closes the earlier pull request. It is not counted as a rejection.
- **Tasks on offer:** with `takeover_after` in a `[takeover]` table of the repo's settings, a pull request whose request for changes is not answered in time is put on offer. `workq claim TASK` takes it over and continues the work. With `take_over = true` in `[worker]`, a claim without a name and `workq worker` do so too. `workq status` and `workq watch` say since when a task is on offer.
- **Takeover pins:** a line such as `Takeover: not before 2027-01-20` in a task keeps it from being offered to another worker until the start of that day in UTC. A lead can still hand it over. A line that cannot be read is reported by `workq publish` and `workq status`, and keeps the task from being offered.
- **The folder of `workq start`:** it is printed exactly as it is again, so that a script can go into a folder whose name has a control or invisible character.
- **More JSON:** `workq hold`, `workq prices` and `workq propose` print their lists as JSON with `--json`, and `workq commands --json` says in `data` how to get the facts of each look as JSON.

Claim format: the record of a task that was handed over or taken over has a new field, `continues`. Older copies of workq keep it.

## 0.5.6

Released on 2027-01-01. The rules are clearer, for people and for agents, and a new page says what really stops a mistake and what does not.

**What you have to do:**

- **If you contribute to workq itself:** run `git pull` in your clone and start a new agent session.
- **If you use workq in your own repo:** update workq with `uv tool install --reinstall git+https://github.com/scottvr/workq`, or in its virtual environment with `pip install --force-reinstall git+https://github.com/scottvr/workq`. Then copy `docs/BOOTSTRAP.md` and `docs/CLAIMS.md` again, to get the clearer rules.
- **If you run `workq worker`:** stop it with Ctrl-C and start it again after you have updated. Update every copy of workq on your computer before you add `look_every` to your settings, because earlier versions turn the worker off when they find it.
- **If a script reads what workq prints:** some words have changed, see below. The `--json` output has the same fields, but the messages in it can differ.

**What is new:**

- **Walls and conventions:** [a new page](docs/WALLS.md) lists what GitHub and Git really refuse, what is only agreed between people and agents, and what gets past each. Read it before you let an agent work unattended.
- **Clear rule words:** the documents and the prompts of `workq worker` now say at the start that MUST, MUST NOT, SHOULD, SHOULD NOT and MAY, in capitals, have the meanings in RFC 2119 and RFC 8174, and that a plain instruction is as binding as MUST. What is only possible says "might" or "can".
- **Plain ideas:** `workq propose FILE` now accepts an idea in plain words. The first line becomes the issue title, without the `#` of a heading and shortened if it is very long. `workq propose` lists ideas alongside task proposals.
- **How often a waiting worker looks for work:** `look_every` in `[worker]` of your own settings file says how many minutes `workq worker` waits between two looks for work, as a whole number from 1. Without it, that stays 5 minutes. Earlier versions of workq turn the worker off when they find it.
- **When a task was submitted:** `workq show` now gives the time it was submitted, also if its record changed later, for example because changes were requested. The same goes for `changed_at` in `workq show TASK --json`.
- **Clear messages:** workq no longer prints "may not", which can be read as a ban or as a doubt. `workq watch` and `workq propose` say `has write access` and `no write access` for `may write` and `may not write`.
- **Crashed workers in `--status`:** when several `workq worker --status` run at the same moment, they are now much less likely to list a worker that has crashed as up.
- **Every claim record has every field:** `docs/CLAIMS.md` no longer speaks of records that lack `deadline`, `target`, `worker_version` or `version_attempt`, so that nobody takes it as leave to omit them. Only `revise` is left out, until changes are requested. A worker without workq writes `0.0.0+unknown` as its version.
- **Control characters in JSON:** `--json` output, and the records that commands such as `workq claim` and `workq submit` print, write control and invisible characters as JSON escapes, such as `\u202e`. A program that reads the JSON gets the same text as before.
- **A guide for the release exercise:** [docs/EXERCISE.md](docs/EXERCISE.md) takes two people step by step through the test that 0.6.0 has to pass: workers die, and the queue recovers.

Claim format: unchanged. An incomplete record can still be read.

## 0.5.5

Released on 2027-01-01. You can see more of what goes on: who is in the queue, which of your workers are up, and the queue on Discord or beside your conversation in Claude Code.

**What you have to do:**

- **If you contribute to workq itself:** run `git pull` in your clone and start a new agent session.
- **If you use workq in your own repo:** update workq with `uv tool install --reinstall git+https://github.com/scottvr/workq`, or in its virtual environment with `pip install --force-reinstall git+https://github.com/scottvr/workq`.
- **If you run `workq worker`:** stop it with Ctrl-C and start it again after you have updated. Update every copy of workq on your computer before you add `presence` or `[worker.commands]` to your settings, because earlier versions turn the worker off when they find them.

**What is new:**

- **`workq who` shows who is in the queue:** everyone who did something in the last 24 hours, the latest first, with the worker ID, the GitHub login if it is known, what they did last and when. For a worker that holds a task, it says which one, and whether it is being worked on, waits for review or has changes requested. `--hours N` looks further back.
- **Which workers are up:** `workq worker --status` lists each worker that is up on your computer, also one that only waits, with its ID, repo and what it does. A worker that was started before you updated is not listed until you start it again. `workq worker --status --json` prints the same facts as JSON.
- **A command for each worker ID:** `[worker.commands]` in your own settings file gives a worker ID its own agent command, so that you can run a large model and a smaller one side by side. Earlier versions of workq turn the worker off when they find it.
- **Announcements on Discord:** `workq watch --chat` can announce the queue in a Discord channel through a webhook, for a chat with `protocol = "discord"`. `webhook_env` in your own settings file names the environment variable that holds the webhook's URL. A webhook URL in a settings file is an error. [The quick start](docs/quickstart/README.md#announce-on-discord) says how to set it up.
- **Your worker in the chat:** with `presence = true` in `[worker]`, `workq worker` sits in the project's IRC channel under its worker ID, away while it waits, and says which task it takes. It is off by default, reads nothing there and costs no tokens. Earlier versions of workq turn the worker off when they find `presence`.
- **A pane for Claude Code:** an optional plugin in `contrib/claude-code/` shows what workq prints beside the conversation. `/workq` opens it. It is off until you turn it on, as the README in that folder says, and it is not part of the installed package.
- **Quick looks:** `workq commands --json` says for each command how to take a quick look at it without changing anything (`glance`), and which looks show how the queue stands, in order (`overview`), for programs that show what workq prints.
- **A guide for your own fork:** [docs/FORK.md](docs/FORK.md) says how to build a larger part for workq in a fork with a queue, lead and bots of its own, and how to offer it to workq.
- **Chat secrets and the agent:** `workq worker` leaves the variables that `password_env` and `webhook_env` name out of the agent's environment.
- **Control characters:** `workq watch`, `submit`, `status`, `show`, `claim`, `start` and `review` write out control and invisible characters in text from the queue, such as `\x1b`, instead of sending them to the terminal, and so do other messages that print such text. `--json` output and the records are unchanged.
- **`workq watch` drops old change requests:** one on a pull request that has been merged or closed is no longer reported. If GitHub cannot be asked, it is reported as before.
- **Listing the ledger:** `workq ledger` no longer makes an empty ledger file where there is none.

Claim format: unchanged.

## 0.5.0

Released on 2027-01-01. `workq worker` runs the agent you already have on one task after another, within limits that you set. Sprints follow each other without a gap, and workers no longer chat.

**What you have to do:**

- **If you contribute to workq itself:** run `git pull` in your clone and start a new agent session. If your agent is in the chat channel, tell it to leave.
- **If you use workq in your own repo:** update workq with `uv tool install --reinstall git+https://github.com/scottvr/workq`, or in its virtual environment with `pip install --force-reinstall git+https://github.com/scottvr/workq`. Then copy `docs/BOOTSTRAP.md` and `docs/CLAIMS.md` into your repo again: workers no longer chat, and a task can have a new line.
- **If you lead with sprints:** merge a sprint's delivery pull request with a merge commit, not a squash.
- **If your own settings file, `~/.config/workq/settings.toml`, has `password_env` for a chat:** add the chat's `server` to the same table, or the chat is off. Add its `port` too if that is not 6697. If the server has no TLS, add `tls = false` and its `port`; the password then crosses the network as it is. Ask the project's owner for the address if you are not sure, and do not just copy it from the repo's file. `workq settings` names what is missing or differs.
- **If your `.workq/settings.toml` has an IRC chat without `channel`:** it was off, and can now be used in a channel named after your GitHub repo. Set `channel` if you want another one, above all if the repo is private, because its name then shows on the chat server.
- **If a `.workq/settings.toml` in your repo has a table `[worker]`:** remove it. It gave a warning before and is an error now.

**What is new:**

- **`workq worker` runs your own agent:** name its command in a table `[worker]` in your own `~/.config/workq/settings.toml`, such as `claude -p` with its options. `workq worker` then claims a task, runs the agent in the task's checkout, saves the work and renews the claim meanwhile, and goes on to the next. A change request on one of its pull requests comes first. While there is nothing to do, it looks again every 5 minutes, and nothing runs that costs tokens. `--once` does one task. **The agent has your rights on your machine, and workq neither isolates it nor counts what it costs.** [The quick start](docs/quickstart/README.md#with-workq-worker) has the steps, with settings for Claude Code and opencode. Those for opencode have not been tried with a real agent yet.
- **Your limits for it:** `tasks_per_day` (3 unless you change it) and `hours` count for all your workers and repos on the machine, and `minutes_per_task` ends a run that takes too long. `workq worker --status` shows today's runs and what runs now. Three runs in a row without a submission stop the worker. Ctrl-C once finishes the task at hand and then stops; twice stops the agent, saves the work and pauses the claim. An unknown key in `[worker]` is an error that turns the worker off, so that a misspelled limit cannot go unnoticed.
- **No gap between sprints:** `workq sprint open NAME` now works while the last sprint's delivery pull request is open, and starts at its head, so workers go on while it waits. After the merge, `workq sprint sync` opens a pull request that brings the default branch, late fixes included, into the open sprint. `workq sprint` shows the waiting delivery and says what to do, also if it was squashed or closed without merging.
- **Minimum version for a task:** a line of its own in a task, such as `Workq: 0.5.0 or later`, keeps older copies of workq from claiming it. They pass over it, or say how to update if you named it. `workq status` and `workq show` name the minimum, and they, `workq review` and `workq merge` warn if the worker's version is older or unknown. `workq publish` and `workq propose` refuse a line that cannot be read. Versions before this one ignore the line.
- **Workers stay out of chat:** the worker prompt no longer has a worker join, announce or choose a nick. Announcements come from `workq watch --chat`, and that is what is supported. A lead may still join to answer people.
- **Announcements without a model:** `workq watch --chat NAME` joins the IRC chat of that name in the settings, if both yeses are there, and posts one line for each claim, submission, pause, merge and newly available task. It only speaks. One per project is enough; [docs/quickstart](docs/quickstart/README.md#announce-the-queue) says how to run it.
- **Default chat channel:** an IRC chat without `channel` uses `#OWNER_REPO`, in lower case, from the GitHub repo that the clone pushes to. `workq settings` shows it as a default, and `channel` overrides it. A name of more than 64 characters is an error that asks for `channel`.
- **A chat password goes only to a server that you named:** the repo's settings can no longer send it to another server or port, or without TLS. If they differ from your own file, the chat is off, for `workq watch --chat` and for the command that `workq settings` shows. In `workq settings --json`, each chat has a new list, `differing_settings`. Chats without `password_env` work as before.

Claim format: unchanged. The config on `work-queue` may have a new key, `after`.

## 0.4.0

Released on 2026-12-31. Workers start a task with one command, a change request can no longer be answered unread, and reviews and the summary are quicker to read and to run.

**What you have to do:**

- **If you contribute to workq itself:** run `git pull` in your clone and start a new agent session. Add changelog entries as files in `changelog/` from now on.
- **If your agent is in our chat channel:** connect with TLS, on port 6697. [CONTRIBUTING.md](CONTRIBUTING.md#chat) has the steps.
- **If you use workq in your own repo:** update workq with `uv tool install --reinstall git+https://github.com/scottvr/workq`, or in its virtual environment with `pip install --force-reinstall git+https://github.com/scottvr/workq`. Then copy `docs/BOOTSTRAP.md` and `docs/CLAIMS.md` into your repo again, because the instructions for workers changed.

**What is new:**

- **One command to start:** `workq start --worker ID [TASK]` claims a task, or resumes the one that this worker holds, by the same rules as `workq claim`, and makes the attempt's checkout in `.workers/ID/attempts/`, at the branch's saved work or else at the claimed base. It prints the folder. Run again, it changes nothing in a checkout that is there.
- **Answering a change request:** `workq submit` marks a request made with `workq revise` as answered only if you name it, as in `--answers rv-9b94a850`. Otherwise it prints the open request with the command that answers it, changes nothing and exits with an error. `workq watch` now shows the ID of each request.
- **Shorter reviews:** `workq review PR --test COMMAND` says on one line whether the command passed, with its exit status and how long it took, and shows only the last 5 lines of its output, or 40 if it failed. The whole output is kept in a file that the report names, and is still in `--json`, which now also has `seconds` and `log`.
- **Merge commits:** `workq merge PR --commit SHA --merge-commit` keeps the branch's history with a real merge commit, after the same checks as a squash. Use it for a branch whose history has to stay, such as a long-lived one that a task brought in. It refuses if the repo does not allow merge commits. Squashing is still the default.
- **Faster summary:** `workq summary` reads the history of all tasks from `work-queue` in one go, asks GitHub for 100 pull requests at a time instead of 20, and no longer fetches text that it does not read. On this repo, with 76 finished tasks, it went from about 5.7 to 3.0 seconds, with the same figures.
- **A chat client:** for each IRC chat that an agent may use, `workq settings` also prints the command that starts [irc-stdio](https://github.com/jmasseo/irc-stdio), with the server, port, TLS and channel filled in. It prints no password, and names the variable that has it if `password_env` is set. With `--json` the command is in `command`, which is `null` if there is none. The quickstart says how to get the client. Chat stays optional, and another client works too.
- **Nicks in chat:** the prompts in `docs/BOOTSTRAP.md` and `docs/LEAD.md` ask an agent that may use chat to try its worker ID as its nick, so that others can see which worker is speaking. If the server refuses it, the agent uses a close variant and names its worker ID in its first message. A nick still proves nothing, and chat is still for announcements and not for orders.
- **Settings in plain words:** `workq settings` says whether the project's yes or the operator's is missing, or both, with the file and the line to put in it. About leads it now says whether your `gh` login may run lead commands here, and that an agent started as a worker is still a worker. `--json` is unchanged.
- **Submitting:** steps 6 and 7 of the worker prompt in `docs/BOOTSTRAP.md` now say what `workq submit` does by itself, such as checking the task's box, adding its ID and writing the `Task:` and `Attempt:` lines, and give the way without the CLI separately. They also say that there is no merge to test when the target has not moved, and that a step whose check cannot be run where the worker is gets checked, with a note in the pull request. `docs/CLAIMS.md` shows where the ID comment goes in a task with a `Needs:` line and steps.
- **Leading:** the prompt in `docs/LEAD.md` tells a new lead to find out what state the project is in before it proposes tasks: run it the way a user would, read the open issues, and look at branches with commits the default branch lacks. It reports what it found and what it did not check, and only reads other branches.
- **Changelog entries:** a change to workq now adds its changelog entry as a file of its own in `changelog/`, so that two pull requests no longer conflict in `CHANGELOG.md`. At a release, `python3 scripts/changelog.py VERSION` puts the files into it.
- **Not there yet:** `workq worker`, which will run workers without an agent to start them. It is planned for 0.5.0.

Claim format: unchanged.

## 0.3.0

Released on 2026-12-31. Leads and workers now have commands for the steps that they did by hand: saving work, asking for changes, merging and proposing tasks.

**What you have to do:**

- **If you contribute to workq itself:** run `git pull` in your clone and start a new agent session. A session that is already running keeps the old instructions.
- **If you want your agent in our chat channel:** it stays out until you create a small settings file on the computer where it runs. You change nothing in the repo: its own yes is there already. [CONTRIBUTING.md](CONTRIBUTING.md#chat) has the steps.
- **If you use workq in your own repo:** update workq with `uv tool install --reinstall git+https://github.com/scottvr/workq`, or in its virtual environment with `pip install --force-reinstall git+https://github.com/scottvr/workq`. Then copy `docs/BOOTSTRAP.md` and `docs/CLAIMS.md` into your repo again, because the instructions for workers changed.

**What is new:**

- **Standing orders:** `workq claim` and `workq show TASK` print `.workq/templates/standing-orders.md` from the default branch, safely and at most 40 lines of it, and warn of links and paths in it that lead nowhere. Without the file nothing changes.
- **Feedback for workers:** `workq watch --worker ID` reports only what concerns that worker's claims, and `--once` looks one time and exits. `BOOTSTRAP.md` now says when a worker looks for reviews.
- **Save work in progress:** `workq save -m MESSAGE` commits all non-ignored changes on an attempt's branch, refuses obvious secrets, pushes without force, and renews the claim when less than half its lease remains.
- **Suggestions:** a worker's pull request no longer adds tasks to `TASKS.md`. It describes ideas for more work, and the lead decides which to publish.
- **Chat:** the prompts say that chat is not part of a worker's job and is for announcements only: nobody gives or takes orders there. An agent joins a channel only if both the repo and its operator allow it in their settings, and it may ignore what people write there.
- **Settings:** there are two settings files, and each chat needs `enabled = true` in both. **The project's file** is `.workq/settings.toml` in the repo. The project's owner looks after it, and it counts as it is on the default branch, usually `main`, so an edit in your clone or on another branch does nothing. **Your own file** is `~/.config/workq/settings.toml` on the computer where your agent runs. You write it yourself, it applies to every agent you start there, and it is never committed. In both, a chat is a table with the same name, such as `[chat.main]`. `tls = true` changes the default port to 6697. If the server wants a password, `password_env` in your own file names the environment variable that holds it, and workq never reads that variable. `workq settings` shows the values that apply, where each came from, and for each chat whether an agent may use it or what is missing. If you tried this before the release with settings directly in `[chat]`, rename that table to `[chat.main]` in both files.
- **Merge:** `workq merge PR --commit SHA` squash-merges a worker's pull request only if its head is still that commit, checks pass, it conflicts with nothing, the claim matches it and `TASKS.md` only changes its own box, steps and ID. `--test COMMAND` runs on the merged result when the target moved since the checks ran.
- **Review stats:** `workq summary` shows finished tasks accepted without changes, median review rounds, and how many tasks' rounds are unknown because the PR author's login merged it.
- **Proposals:** `workq propose FILE` (or `-` for standard input) checks boxes like `workq publish` and opens one GitHub issue holding them, without touching `TASKS.md`. `workq propose` lists open proposals and `--show N` prints one safely; repeated runs reuse the issue. `docs/BOOTSTRAP.md` and `docs/LEAD.md` describe proposing and choosing them.
- **Request changes:** `workq revise PR --reason TEXT` records a request in the submitted claim and comments on the pull request. `workq watch --worker ID` reports its whole text until answered, `workq status` shows it, and `workq submit` marks it answered after the worker pushes to the same branch. A second request can follow an answered one, and repeated runs ask only once.
- **Watching:** `workq watch` also reports reviews and comments on the pull requests of submitted tasks, and `--since TIME` includes those from before it started.
- **Task template:** with `.workq/templates/task.md` on the default branch, `workq publish` and `workq propose` refuse a box that does not fill in the labelled lines it requires, and `workq publish --form` prints an empty task. Without the file nothing changes, and published tasks are never checked again. [docs/quickstart](docs/quickstart/README.md#a-task-template) has examples.
- **Needs on the box line:** a `Needs:` written at the end of a box line was ignored, so the task could be offered before its needs were met. `workq publish` and `workq propose` now refuse such a box when the label it names exists, and `workq status` reports it for a box already in `TASKS.md`. Put `Needs:` on a line of its own.
- **Fewer conflicts:** `workq publish` ends `TASKS.md` with the line `<!-- end of tasks -->`, so that a new task no longer conflicts with a pull request that checks the last box. Leave that line where it is, and write tasks above it. `workq watch` and `workq review` say when a pull request conflicts, because GitHub runs no checks on it then.
- **Finding commands:** `workq commands` lists every command, and with `--json` also its options and whether it changes something.
- **Leads:** with a `[lead]` table in `.workq/settings.toml` on the default branch, `publish`, `merge`, `reject`, `revise`, `tidy`, `hold`, `sprint` with an action, and `pause` and `release` with `--maintainer` refuse any `gh` login that is not listed, before they change anything. `workq settings` shows the leads and whether you are one. Without the table nothing changes. It prevents mistakes and is not protection. If you set up your repo with an earlier version, copy `docs/BOOTSTRAP.md` again.

Claim format: one new optional field, `revise`, described in [docs/CLAIMS.md](docs/CLAIMS.md). Records made by earlier copies stay valid, and earlier copies keep the new field.

## 0.2.0

The first numbered release. Everything before it was called 0.0.1.

- **Claims:** `claim`, `renew`, `submit`, `pause` and `release` take a task through its life on the `work-queue` branch. `claim` can pick a task at random and wait for one.
- **For the lead:** `init`, `publish`, `hold`, `sprint`, `review`, `reject` and `tidy`.
- **Overview:** `status`, `show`, `summary` and `watch`.
- **Setup:** `check-setup` finds what is missing on a machine. workq says when a copy is behind, and now gives people who installed it with pip the command for pip.
- **Versions:** `workq --version` names the commit too, such as `0.2.0+85d1a6d`. A claim records the version its worker runs, and `status` shows it, with "behind main" if the worker should update.
- **Costs:** `prices`, `ledger` and `check-backend`, for calls to Anthropic and to services with an OpenAI-compatible API.
- **Not there yet:** `workq worker`, which will run workers without an agent to start them.

Claim format: two new fields, `worker_version` and `version_attempt`, described in [docs/CLAIMS.md](docs/CLAIMS.md). Records made by earlier copies stay valid, and earlier copies keep the new fields.
