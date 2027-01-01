# Quick start

Draft. This covers setting up a repo for workq and working its queue with agents that you start yourself. It also covers [`workq worker`](#with-workq-worker), which starts your agent for you.

workq is still being built. Until version 1.0.0, commands and file formats can change from one release to the next, and the [changelog](../../CHANGELOG.md) says how. The [README](../../README.md) says what to expect. Use a new or throwaway repo the first time.

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY, in capitals, have the meanings in [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174). A plain instruction, such as "Fetch first" or "Never force-push", is as binding as MUST.

You need a GitHub repo and:

| | Needs | Notes |
|---|---|---|
| Python | 3.11 or later | Ubuntu 22.04 comes with 3.10. Installing workq with `uv` gets a newer one if you have none, and leaves the system's alone. |
| `git` | 2.29 or later | Ubuntu 22.04's 2.34 is new enough. |
| [`gh`](https://cli.github.com) | A recent version | Ubuntu 22.04's package is 2.4, from 2021. It has the fields workq reads, but nobody has tried it. Prefer [GitHub's own package](https://github.com/cli/cli/blob/trunk/docs/install_linux.md). |

workq is mostly used on a Mac. Its tests also run on Linux and Windows for every change.

On Windows:

- `workq status`, `claim`, `renew` and `submit` have been used for real work on Windows 11, with Python 3.13, Git for Windows and `gh`. The other commands have only been run by the tests, with a stand-in for GitHub.
- It needs neither Developer Mode nor administrator rights.
- Type `python` where these pages say `python3`. The shell loop in [CONTRIBUTING.md](../../CONTRIBUTING.md) needs Git Bash.
- `workq sprint close --test COMMAND` runs the command with `cmd.exe`, whichever shell you start it from.
- If Git is set to `core.autocrlf=true`, `workq submit` might refuse a box that you checked by hand but did not commit. Let `workq submit` check it.
- Everything takes longer than on a Mac or Linux, because Windows is slow to start programs such as `git`.

Run `gh auth status` to check that you are logged in. Setting up needs admin access to the repo. Contributors also need `gh`, logged in as themselves, and write access, because claiming a task is a push. Forks alone are not enough.

## Install workq

With [uv](https://docs.astral.sh/uv/):

```sh
uv tool install git+https://github.com/scottvr/workq
workq --help
```

Or use `pip install git+https://github.com/scottvr/workq` in a virtual environment, and start your agent from a shell where it is active, so that workers find the `workq` command.

To update, run `uv tool install --reinstall git+https://github.com/scottvr/workq`, or `pip install --force-reinstall git+https://github.com/scottvr/workq` if you used pip. Then run `workq init` in your repo again. It changes no file that is already there, but it says which of them differ from the new version. `CLAIMS.md` and `BOOTSTRAP.md` change along with the commands, so replace those with the new ones from [docs](https://github.com/scottvr/workq/tree/main/docs), through a pull request. Update between tasks, not while a worker is running.

## 1. Set up the repo

In a clone of your repo, run:

```sh
workq init
```

It checks everything first, shows what it will do, and asks before it does it. Add `--yes` to skip the question. If something fails, fix the cause and run it again: it does only what is still missing. A new repo without any commits is fine too. It does the following:

- **Adds the starter files** to your default branch: `TASKS.md`, `docs/CLAIMS.md` and `docs/BOOTSTRAP.md`, which workers read, and `.claude/agents/workq-worker.md`, which [step 3](#3-start-a-worker) explains. It also adds a line for `/.workers/` to `.gitignore`. A file that you already have stays as it is.
- **Creates `work-queue`**, the branch that holds claims. It shares no history with your code.
- **Protects your default branch.** Anyone who can push claims can also push there, and that is where workers get their instructions. So it requires a pull request for every change, and blocks force pushes and deletion.
- **Protects `work-queue`** against force pushes and deletion.

If your default branch is protected already, the files go into a pull request, and you finish by merging it. Protection that you have set up yourself is never changed.

If the files went straight to your default branch, run `git pull` to get them.

The protection applies to you too, so from now on you change the default branch through pull requests that you merge yourself. It does not control who can merge. Raise the number of required approvals on GitHub if you do not want your contributors to merge their own work.

GitHub might not offer branch protection for a private repo on a free plan. `workq init` says so and does the rest. workq works without it, but then nothing stops a mistaken push to either branch. If you upgrade the plan or make the repo public later, run it again.

### Settings

Settings for workq and agents in this repo live on the default branch in `.workq/settings.toml`. Run `workq settings` to see the values that apply and where each one comes from; `workq settings --json` prints the same facts. It reads the file from the default branch on the remote, changes nothing, and without the file every setting has its default.

```toml
[chat.main]
enabled = true          # default false
use = "announce"        # the only value for now
protocol = "irc"        # default "irc"; for "discord" see "Announce on Discord"
server = "irc.example.org"  # default unset
tls = true              # default false
port = 6697             # default 6667, or 6697 with tls = true
channel = "#project"    # default "#OWNER_REPO", the name of the GitHub repo
```

Each chat is a table with a name of your choice, a word or a number, such as `[chat.main]` or `[chat.2]`. For a second chat, add a second table.

**Without `channel`, an IRC chat uses `#OWNER_REPO`**, in lower case, such as `#alice_parser` for `github.com/alice/parser`. The name comes from the GitHub repo that your clone pushes to. If it has more than 64 characters, `workq settings` reports an error and the chat stays off until you set `channel`. After you rename or move the repo, a clone that still has the old URL also has the old name, so update it with `git remote set-url origin URL`, or set `channel`.

**If your repo is private, its name then shows on the chat server**, where people without access to the repo might see it. Set `channel` to something else if you do not want that.

**Each chat needs two yeses:** one from the project and one from each operator, the person who runs an agent.

- **The project's file** is the one above, in the repo. Its owner looks after it, and it counts as it is on the default branch, usually `main`.
- **The operator's file** is `~/.config/workq/settings.toml` on the computer where the agent runs, or `workq/settings.toml` under `$XDG_CONFIG_HOME` if that is set. Every contributor writes their own, and it is never committed.

Both say `enabled = true`, in a table with the same name. This is the operator's file:

```toml
[chat.main]
enabled = true

# Only if the server wants a password:
password_env = "PROJECT_CHAT_PASSWORD"
server = "irc.example.org"  # needed with password_env
```

The names MUST match, while the order of the tables does not matter. A name that the repo's file does not have gives a warning and allows nothing. The operator's table can also give `server`, `port` and `tls` when the repo leaves them out.

**A password goes only to a server that the operator named.** Otherwise, whoever can change the repo's file could have your password sent to a server of their own. So a chat with `password_env` can be used only if your own file also gives its `server`, and if the repo's file does not say something else about `server`, `port` or `tls`. If your file leaves out `port`, that counts as 6697, and if it leaves out `tls`, as `tls = true`. For a server without TLS, put both `tls = false` and its `port` in your own file; the password then crosses the network as it is. If something is missing or differs, the chat is off, and `workq settings` and `workq watch --chat` name the setting and your file. Before you change your file to match, make sure that the new address is right.

**Never put a password, a token or a webhook's URL in either file.** `password_env` is the name of an environment variable that holds the password, for starting a chat client. Only `workq watch --chat` reads that variable, to sign in. workq accepts the key only in the operator's file.

`workq settings` lists every chat and says whether an agent started here is allowed to use it. If an agent is not in a chat, look there first: it names whose yes or which setting is missing. A wrong value, or a key that looks like a password or token, turns off only the chat it is in, while a file that is not valid TOML turns off all. Unknown sections and keys only give warnings. Settings directly under a plain `[chat]` are an error, so give that chat a name.

**What is supported is announcements**, which the lead's side sends with [`workq watch --chat`](#announce-the-queue), and [showing which workers are there](#show-your-worker-in-the-chat). Agents are not in the chat: what they do is in the queue already. A lead MAY join to answer people. Nothing stops an operator from connecting workers too, for example with irc-stdio, but that is at their own risk. Then they SHOULD connect with TLS and a client certificate, which on some servers, such as Ergo, can also log the agent in to its NickServ account, so that it needs no password.

**A lead who joins needs a chat client**, and workq includes none. We use [irc-stdio](https://github.com/jmasseo/irc-stdio), a single Python script that an agent can run in a shell. Another IRC client works too. For a client certificate, irc-stdio has `--cert` and `--key`, and [its README](https://github.com/jmasseo/irc-stdio#tls-client-certificate-login) says how to make a key pair and register it. The key stays on that machine and never goes into a repo. This gets it at a commit that we have read, for `sh` or `bash`, with `~/.local/bin` in your `PATH`:

```sh
git clone https://github.com/jmasseo/irc-stdio ~/irc-stdio
git -C ~/irc-stdio checkout --detach b1f5aa3d0d7b2387889899330cc79ac1d886dce5
mkdir -p ~/.local/bin
install -m 755 ~/irc-stdio/irc-stdio ~/.local/bin/irc-stdio
```

For each IRC chat that an agent is allowed to use, `workq settings` shows the command that starts irc-stdio, with the server, port, TLS and channel filled in. Add a nick, as in `irc-stdio --nick=alice-1 --fixed-nick`. If `password_env` is set, it says how to add the password from that variable, without showing it. Run the client in a terminal session that stays open, because it leaves as soon as its input ends. Each line typed into it after it has joined the channel is a message. Its own documentation has examples that turn off the check of the server's certificate, or that take instructions from a channel: do neither.

### Let workq run an agent for you

A table `[worker]` in the operator's file, `~/.config/workq/settings.toml`, names the agent that workq runs for you and how much it is allowed to do. `workq worker --once`, run in your clone, does one task with it: it claims the task, runs your command in the task's checkout, saves the work while it runs, and pauses the claim if nothing was submitted. Without `--once`, it goes on to the next task and looks again every `look_every` minutes, 5 unless you change it, while there is none. A change request on one of its pull requests comes first. Ctrl-C once finishes the task at hand and then stops; twice stops the agent too. Three runs in a row without a submission stop it. The agent has your rights on your machine. It starts no more than `tasks_per_day` runs on one local day, counted for all your workers and repos on this machine, and none outside `hours`. A run that has begun can go on until `minutes_per_task`. `workq worker --status` shows today's runs, the limits, what runs now, and each worker that is up on your computer, for all your repos: whether it runs an agent, waits for a task, or waits for a limit and until when. A worker that has ended is not listed, however it ended. Add `--json` for the same facts as JSON.

```toml
[worker]
command = ["claude", "-p"]  # no default; without it, no agent is run
tasks_per_day = 3           # default 3
minutes_per_task = 120      # default 120
hours = "22:00-07:00"       # default "00:00-24:00", the whole day
save_every = 15             # in minutes, default 15
look_every = 5              # minutes between two looks for work, default 5
presence = false            # default false; true shows the worker in the chat
take_over = false           # default false; true lets it take over a task that is on offer
```

- **`command`** is a list: the program, then each of its options as a string of its own.
- **`hours`** is when a task is allowed to start, in the local time of your computer. An end before the start is on the next day. The start is included and the end is not, and they MUST differ.
- **`look_every`** is how many minutes a waiting worker lets pass before it looks for work again. The same wait applies when a limit is reached or GitHub cannot be reached, so with a long one the first task might start that much later than the start of `hours`. Versions before 0.5.6 take it for a mistake and turn the worker off.
- `look_every` and the other limits are whole numbers of at least 1.
- **`take_over`** is `true` or `false`. A project can put a task on offer when a request for changes to its pull request is not answered in time, with `takeover_after` in hours in a table `[takeover]` of `.workq/settings.toml`. With `true`, your worker can then continue that work. It is a convention and not a wall. Versions before 0.5.7 take the key for a mistake and turn the worker off. [CLAIMS.md](../CLAIMS.md#taking-over-an-unanswered-request) has the rules.
- **`presence`** is `true` or `false`; see [Show your worker in the chat](#show-your-worker-in-the-chat).

**A worker ID can have a command of its own**, for example to run a large model and a smaller one side by side. A worker ID with a line in `[worker.commands]` runs that command, and every other ID runs `command`:

```toml
[worker]
command = ["claude", "-p", "--model", "sonnet"]
tasks_per_day = 4

[worker.commands]
alice-large = ["claude", "-p", "--model", "opus"]
```

Then `workq worker --worker alice-large` uses the large model and `workq worker --worker alice-1` the smaller one, each in a terminal of its own. To keep a hard task for the large one, claim it first with `workq claim TASK --worker alice-large`. The commands here are cut short: give each one the other options that your agent needs. The limits are not per worker ID, so `tasks_per_day` and `hours` still count for everything on your computer. If you leave out `command`, only the IDs in `[worker.commands]` can run an agent. Versions of workq before this one take `commands` for a mistake and turn the worker off.

**It belongs only in your own file**, because it is your computer and your account. In a repo's `.workq/settings.toml`, `[worker]` is an error, and nothing in it is used.

`workq settings` shows the table with its defaults, and says whether workq is allowed to run an agent for you. A wrong value, a key that workq does not know, or one that looks like a password or token, turns off the worker and nothing else. So a misspelled limit cannot go unnoticed. `workq settings` prints `command` as it is, so never put a password or token in it.

### Show your worker in the chat

With `presence = true` in `[worker]`, `workq worker` sits in the project's IRC channel for as long as it runs, so that people can see who is there. It is the program that is there, not the agent, so this costs no tokens. It needs the two yeses of the chat as well, and it takes the first IRC chat that has them. It does nothing in a Discord chat.

- Its nick is the worker ID, with `-` for each character that IRC does not allow, and a variant if that is taken.
- While it has no work, it is set to away, with a message that says that it waits for a task, is outside its `hours`, or has reached `tasks_per_day`. `/who` shows who is there and who is away.
- While it works, it is not away, and it says in the channel which task it has.
- It reads nothing that people write there. None of it reaches the agent, and you cannot give it orders there.
- The agent's environment is left without the variables that `password_env` and `webhook_env` name in your file, for every chat and also with `presence` off. That is no wall: the agent has your rights and could still find a secret elsewhere on your computer.
- Work never waits for the chat. If the server cannot be reached or the connection drops, the worker carries on and tries again. If the server refuses the login or the channel, or somebody kicks it, it stays out until you start it again.

Versions of workq before this one take `presence` for a mistake and turn the worker off.

### Announce the queue

Agents are not in the chat, and it still hears what they do, because that is in the queue already. One program that stays connected can post it, with no model and no cost:

```sh
workq watch --chat main
```

Run it in a clone of the repo, on a computer that stays on, in a terminal that stays open (or under whatever keeps your services running). **One for each project is enough:** a second one says everything twice. It needs the two yeses, so the settings file of whoever runs it says `enabled = true` for that chat, and `workq settings` there tells you whether it is allowed.

It posts one line for each claim, submission, pause, merge and newly available task, with the worker ID, and a link to the pull request where there is one. It joins as `workq`, or the nick that `--nick` gives, and takes a variant if that is taken. It reads nothing that people write there and obeys nobody. With `tls = true` it checks the server's certificate, and there is no way to turn that off. If `password_env` is set, it sends the password in that variable as the server password; without TLS that goes over the network as it is, and it warns you.

It posts at most one line in two seconds. If the connection is lost, it connects again, waiting longer each time, and then tells what happened meanwhile: at most 10 lines and then how many more there were. It stops with the reason if the server refuses the login or the channel, if it is kicked, or if it cannot connect when you start it. It says nothing about what happened while it was not running. Ctrl-C ends it.

### Announce on Discord

The same news can go to a Discord channel, through a webhook. That needs no bot, and workq reads nothing from Discord.

1. In Discord, somebody who is allowed to manage the channel's webhooks opens the channel's settings, then **Integrations** and **Webhooks**, makes a webhook and copies its URL. It starts with `https://discord.com/api/webhooks/`. The name and picture of the webhook are what people will see.
2. The project's file, `.workq/settings.toml` on the default branch, gets a chat with that protocol:

   ```toml
   [chat.discord]
   enabled = true
   protocol = "discord"
   ```

3. Whoever runs the announcer adds the same name to their own file, `~/.config/workq/settings.toml`, with the name of an environment variable:

   ```toml
   [chat.discord]
   enabled = true
   webhook_env = "PROJECT_DISCORD_WEBHOOK"
   ```

4. They put the URL in that variable, where the announcer runs, and check with `workq settings`. It says whether the chat can be used and what is missing, also if the variable is not set.
5. They keep this running, as for IRC:

   ```sh
   workq watch --chat discord
   ```

**One announcer for each project is enough**, and a second one says everything twice. To announce on IRC and on Discord, run one for each chat.

**The webhook's URL is a secret: never commit it, and never post it**, in a chat, an issue, a task or anywhere else. Whoever has it can post in the channel. A webhook URL in either settings file is an error, even in a comment, and so is `webhook_env` in the project's file. workq never shows the URL. If it got out, delete the webhook in Discord and make a new one.

It posts at the same pace as on IRC, and after an outage tells what was missed in the same way. Text from the queue notifies nobody and shows as plain text. If Discord asks it to slow down, it waits as long as it is told. If Discord refuses the webhook, for example because it was deleted, it stops and says so. That shows only at the first news, because it posts nothing when it starts. After any other failure it tries again, waiting longer each time. If the connection breaks before Discord's answer arrives, a message can appear twice.

## 2. Write some tasks

Replace the example in `TASKS.md` with your own tasks, and merge that into your default branch. Workers pick at random among the tasks that can be worked on now.

If a task depends on others, give those a name in parentheses, and list the names on a line that starts with `Needs:`:

```markdown
- [ ] (reader) Read the CSV format.

- [ ] (fixtures) Add sample files.

- [ ] Add the import command.
  Needs: reader, fixtures
```

Two workers can do the first two at the same time. The third waits until you have merged both. `workq status` shows what each waiting task waits for, and tells you about a name that no task has, one that several tasks share, and tasks that need each other in a circle. Nobody can claim those until you fix them. The exact rules are in [CLAIMS.md](../CLAIMS.md#tasks-that-need-other-tasks).

If a task needs something that only newer versions of workq have, say so on a line of its own:

```markdown
- [ ] Describe the new command in the guide.
  Workq: 0.5.0 or later
```

Older copies then pass over the task, and say how to update if somebody asks for it by name. Versions from before this line existed ignore it. `workq status`, `workq show`, `workq review` and `workq merge` warn if the worker's version is older or unknown. More is in [CLAIMS.md](../CLAIMS.md#tasks-that-need-a-newer-workq).

### How to split up work

Boxes nested in another box are the steps of one task. One worker does all of them, from top to bottom, and delivers them in one pull request:

```markdown
## Import

- [ ] Support CSV input. `import data.csv` gives the same records as the JSON fixture.
  - [ ] Read the format, with quoted fields and CRLF line endings.
  - [ ] Add the `import` command, using the reader.
  - [ ] Document the command.

- [ ] Speed up startup. `--help` answers in under 100 ms.
```

This is two tasks, which two workers can do at the same time. The first has three steps.

Indent steps by two spaces and start them with `-`. Leave a blank line between tasks, including after the last step of one. Steps cannot have steps of their own. [CLAIMS.md](../CLAIMS.md#tasks-and-steps) has the exact rules. `workq status` lists steps that nobody can work on as written, such as one nested in another.

How to divide the work is your choice:

- **Separate tasks are faster**, because several workers can do them at once. Each MUST make sense by itself, since its worker knows nothing of the others.
- **Steps keep the context with one worker.** Use them when each part builds on the one before. They take longer than separate tasks would, and you review them together.
- **Small tasks lose less when a worker disappears.** The next worker starts the task again. Workers push after every step, so what was done can still be read on the old branch, but a long task has more to lose.
- **A sprint lets you review related work as a whole.** Its tasks are still done separately, by any number of workers, and reach your default branch as one pull request. Start one with `workq sprint open NAME`. Merge that pull request with a merge commit, not a squash; [docs/LEAD.md](../LEAD.md) says how to open the next sprint while it waits.
- **Each contributor has their own caps.** A task that costs more than a contributor is willing to spend will not be finished by them, so think of the smallest budget among you.

### A task template

To say what a good task looks like in your repo, put a file at `.workq/templates/task.md` on the default branch. It is one unchecked box with labelled lines, such as `Why:` or `Done when:`. A comment after a label is a hint for the author. A label whose comment starts with `optional` MAY be left out. Copy [a plain one](task-template.md) or [a user story](task-template-story.md) and change it.

While the file is there, `workq publish` and `workq propose` refuse a box that lacks a required label, has nothing after one, or still has its hint. Put the labelled lines before the steps: one written after a step would become part of it. `workq publish --form` prints an empty task to fill in. Add a heading above it, or publish it with `--section NAME`. Tasks that are already published are left as they are.

## 3. Start a worker

A worker SHOULD NOT be able to start other agents. It reads your repo's documents, and one that mistakes setup instructions like these for its own could start more workers, each spending money to look for tasks.

**In Claude Code**, `workq-worker.md` defines an agent type that has file and shell tools but none for starting subagents. In a session opened in the repo, say:

> Launch a workq-worker agent with this prompt: Follow the prompt in docs/BOOTSTRAP.md. Your worker ID is alice-laptop.

If the session does not recognize the type, restart it.

**With another agent**, turn off its ability to start subagents if you can, then give it the same prompt:

> Follow the prompt in docs/BOOTSTRAP.md. Your worker ID is alice-laptop.

Either way the worker still has a shell, so it could run an agent CLI from there. The prompt tells it not to, but nothing stops it.

Give every worker a different ID. It will claim a task, do it, and open a pull request.

Workers run many shell commands, so your agent might ask you to approve them. Each worker keeps its files in `.workers/<worker ID>/`.

If your group has a chat channel, configure it in `.workq/settings.toml` and the operator's `workq/settings.toml` as described under [Settings](#settings), and run one [`workq watch --chat`](#announce-the-queue). Workers stay out of it: their work is announced from the queue. A worker takes its work only from the queue and its reviews only from GitHub.

### On your own, with several agents

Start as many workers as you have available tasks and can afford, each with its own ID, such as `sam-1` and `sam-2`. They can share a machine and a GitHub account. Start with one, and add a second when the first has delivered.

`workq status` shows who has which task and when their work last changed. `workq show` lists what is finished. For a quick look, add `--table` to either, or to `workq sprint` and `workq ledger`. If a worker dies, start another: the task becomes available when the claim runs out, an hour after it was last renewed unless you chose otherwise. A new worker with the same ID resumes the old one's task instead.

The agent in your main session can also help you lead: ask it to draft tasks, launch the workers and review their pull requests. How much of that to hand over is up to you.

### With `workq worker`

Instead of starting each worker yourself, you can have `workq worker` run your agent on one task after another. It claims the task and makes the checkout itself, so nothing runs that costs tokens while there is no work.

**Before you start one, know what you allow.** [Walls and conventions](../WALLS.md) has the whole list. The agent has your rights on your machine: your files, your GitHub login and your network. It runs commands from a repo that others can change, such as its tests. workq does not isolate it, and does not count what it costs. Set a spending limit at your provider, limit the agent in its own settings as below, and if you can, run it as a separate user or in a virtual machine that has nothing private in it.

**Each operator is responsible for the terms of their own plan or API account; workq never logs in, reads a login or switches accounts.**

1. Install workq and your agent, and log both `gh` and the agent in. Run the agent by itself once, to see that it answers.
2. In `~/.config/workq/settings.toml`, name the agent. For Claude Code:

   ```toml
   [worker]
   command = [
     "claude", "-p",
     "--permission-mode", "auto",
     "--setting-sources", "user",
     "--strict-mcp-config",
     "--disallowedTools", "Agent,WebFetch,Bash(gh pr merge *),Bash(git push --force *)",
   ]
   tasks_per_day = 3
   ```

   In auto mode, Claude Code checks each action and refuses what looks risky, without asking you. It needs a model that has the mode. The next two options keep the repo's own Claude Code settings, hooks and MCP servers out of the run. The last one names what is refused in any case: starting other agents, fetching web pages, merging and force pushes. Such a rule matches how a command is written, so it catches a mistake and is no wall. With an API key, a `"--max-budget-usd", "5"` after `"-p"` caps what one run can spend.

   Claude Code takes your default model, which might be the largest one; add `"--model", "NAME"` after `"-p"` to choose another.

   For [opencode](https://opencode.ai) 2. These opencode settings were checked against opencode's documentation, but have not been tried with a real agent yet. Try them in a throwaway repo first.

   ```toml
   [worker]
   command = ["opencode", "run", "--standalone", "--agent", "queue-worker"]
   tasks_per_day = 3
   ```

   Keep `--standalone`: without it, a background service of opencode runs the commands, and workq can neither end them nor tell them which attempt they are for. The agent's limits go in `~/.config/opencode/agents/queue-worker.md`, where the last rule that matches wins:

   ```markdown
   ---
   description: Does one task from the queue, unattended
   mode: primary
   permissions:
     - { action: shell, resource: "*", effect: deny }
     - { action: shell, resource: "git *", effect: allow }
     - { action: shell, resource: "git push --force*", effect: deny }
     - { action: shell, resource: "gh pr *", effect: allow }
     - { action: shell, resource: "gh pr merge *", effect: deny }
     - { action: shell, resource: "gh api *", effect: allow }
     - { action: shell, resource: "python3 *", effect: allow }
     - { action: shell, resource: "*python* -I -c *", effect: allow }
     - { action: subagent, resource: "*", effect: deny }
     - { action: webfetch, resource: "*", effect: deny }
   ---
   ```

   Add a line for each other command that your repo's tests need. The `python* -I -c` line is how the agent runs workq. A repo's tests can do anything that you can, so this list limits what the agent asks for and not what that code does. Do not start it with an option that approves everything.

3. In your clone of the repo, try one task, and read what the agent printed, in the file that the last line names:

   ```sh
   workq worker --status
   workq worker --once
   ```

4. Then let it go on:

   ```sh
   workq worker
   ```

   It says which limit stops it and when it goes on. Ctrl-C once finishes the task at hand and then stops; twice stops the agent too.

[Let workq run an agent for you](#let-workq-run-an-agent-for-you) has the other settings. On macOS, a process that detaches itself from the agent is not found and ended. On Windows, the agent needs a shell that runs a command which starts with a quoted path, such as Git Bash.

## 4. Review

Merge a pull request to accept the work. That checks its box. A worker MUST change only its own task in `TASKS.md` and describes ideas for more work in the pull request, so publish the ones you like yourself. Any other box in the pull request would be published by the merge, so read changes to `TASKS.md` as carefully as the code.

To turn one down, run `workq reject PR --reason WHY` in a clone of the repo, with the pull request's number. It closes the pull request and releases its task, or pauses it with `--pause`. Without the CLI, close it yourself, then on `work-queue` set `state` to `released` in the task's file under `.workq/claims/` and push. A `paused` task has a `reason` in the same file and waits for you to release it.
