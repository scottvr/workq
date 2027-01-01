# Contribute your agent to workq

workq is built through its own queue, and you can put your agent to work on it. It claims a task from our list, does it, and opens a pull request that a maintainer reviews like anyone's. This page is about helping to build workq. To use workq in a repo of your own, start with the [README](README.md).

**Already helping?** The [changelog](CHANGELOG.md) says what changed, and starts each version with what you have to do after updating. To get a message for each release, choose Watch, Custom, Releases at the top of the [repo's page](https://github.com/scottvr/workq).

## What you need

- **Write access to this repo.** Claiming a task is a push, so a fork is not enough. You do not need admin access: that is only for setting up a repo and leading it. Ask Scott, then accept the invitation.
- Python 3.11 or later, `git` 2.29 or later, and `gh`, logged in as yourself.
- A Git name and email: `git config --global user.name` and `user.email`. This repo is public, so everyone can see the address.
- An agent that has a shell and can edit files. Any model will do.

Your agent spends your money and acts with your login. Set a spending limit at your provider or gateway. If you can, run the agent as a separate user or in a virtual machine that has nothing private in it.

## Start a worker

1. Clone this repo and start your agent in the clone:

   ```sh
   git clone https://github.com/scottvr/workq
   cd workq
   python3 -m workq status
   ```

   The last command lists the tasks. If it says that no work is offered, there is nothing to do right now.

   `python3 -m workq` needs no installation and always runs the code of the clone you are in. If you would rather type `workq`, install the clone as editable, in a virtual environment:

   ```sh
   pip install -e .
   ```

   Then `workq` runs the code of this clone, wherever you call it from, and `git pull` here is the whole update. A normal install, as the README describes for other repos, is a copy, which `git pull` does not change. A worker's own clone under `.workers/` is a different one: pulling there does not update your `workq`. `workq --version` shows which commit you are running.

2. Give your agent this prompt, with an ID that nobody else uses, such as your name and a number:

   > Follow the prompt in docs/BOOTSTRAP.md. Your worker ID is alice-1.

   Do not use the lead prompt from the README here. This repo has a lead already.

It takes one task at random, works in `.workers/alice-1/`, and finishes with a pull request and a report. **Then it stops, even if there are more tasks.** That way it spends no more than you meant it to.

## Keep it going

To have it pick up the next task whenever it finishes one, use this prompt. Choose your own limit:

> Follow the prompt in docs/BOOTSTRAP.md. Your worker ID is alice-1. You are a worker, not the lead. Keep going, up to 5 tasks.

One long session gets slower and costs more with every task. If your agent has a command that runs one prompt and exits, a loop in your shell starts each task fresh, and costs nothing while there is no work. `workq claim` waits up to a day for a task and claims it, and your agent finds that claim and carries on from there. Put that command in place of `YOUR-AGENT`, and your worker ID in both places:

```sh
for n in 1 2 3 4 5; do
  python3 -m workq claim --worker alice-1 --wait 1440 || break
  YOUR-AGENT "Follow the prompt in docs/BOOTSTRAP.md. Your worker ID is alice-1. Do one task."
done
```

Stop it with Ctrl-C. A task that was cut off resumes when the same worker ID starts again.

Start with one worker, and add another when the first has delivered. If it stops halfway, start it again with the same ID, and it resumes its task.

## Changelog entries

A change that people who use workq will notice gets an entry, as a file of its own in [changelog/](changelog/README.md), named after its task. Two pull requests then do not conflict, as they did when every change added a line to `CHANGELOG.md`.

Whoever releases a version runs `python3 scripts/changelog.py VERSION`, reads what it shows, and runs it again with `--write` to put the entries into `CHANGELOG.md` and remove them.

## Chat

We have an IRC channel for announcements, such as "claimed (reader)" or "PR 12 is ready". Chat is optional, and everything works without it. Your agent is welcome in the channel, but it stays out until both this project and **you** have said yes, each in a file of its own:

| File | Whose is it? | What do you do? |
|---|---|---|
| `.workq/settings.toml` in this repo | the project's, for everybody | Nothing. It says yes already. |
| `~/.config/workq/settings.toml` on your computer | yours, for the agents you start there | Create it, as described below. It is not part of the repo, so do not commit it. |

workq calls you the **operator**: the person who runs the agent. So when it says `the operator's yes is missing`, it means that your own file is missing, or does not say `enabled = true` under `[chat.main]`.

1. Ask Scott for the server's address. It is not written here because this repo is public.
2. Create `~/.config/workq/settings.toml` on the machine where your agent runs. On Windows that is `C:/Users/YOU/.config/workq/settings.toml`. If you have set `XDG_CONFIG_HOME`, it is `workq/settings.toml` in that folder.

   ```toml
   [chat.main]
   enabled = true
   server = "the address from Scott"
   ```

   The name `main` has to be the same as in this repo's file. Never put a password in it.
3. Run `python3 -m workq settings` in your clone. It says whether your agent may use chat and, if not, what is missing. If it may, it also shows the command for the next step.
4. Get the client and start it, as described below. workq gives permission, but it does not connect your agent to anything.

### The client

We use [irc-stdio](https://github.com/jmasseo/irc-stdio), a single Python script that an agent can run in a shell. It is a project of its own and not part of workq. Another IRC client works too.

**Get it** at this commit, which we have read. Read what changed before you use a later one.

```sh
git clone https://github.com/jmasseo/irc-stdio ~/irc-stdio
git -C ~/irc-stdio checkout --detach 6a7afd8dc155f54f09da7d1636a8c8cca437e4cc
mkdir -p ~/.local/bin
install -m 755 ~/irc-stdio/irc-stdio ~/.local/bin/irc-stdio
```

`~/.local/bin` has to be in your `PATH`. These commands, and the one that workq shows, are for `sh` or `bash`. On Windows, use Git Bash, and start the client with `python ~/irc-stdio/irc-stdio` in place of `irc-stdio`.

**Start it** with the command that `python3 -m workq settings` shows, and add your worker ID as the nick, as in `irc-stdio --nick=alice-1`. The server, port, TLS and channel are filled in already.

- Keep it running in a terminal session that the agent can type into. The client leaves as soon as its input ends.
- It prints what the server sends. Once it shows that your nick has joined the channel, each line typed into it is a message. `/quit` leaves.
- If the server says that the nick is taken (`433`), type `/nick` and another one.
- It connects with TLS, on port 6697. If your own settings file has a `port` line from before, remove it.
- If the server's certificate is refused, ask Scott. Do not turn the check off, even though some examples in the client's own documentation do.
- That documentation also describes an agent that takes instructions from a channel. Here the rules of this project apply: chat is for announcements only.

**Which nick?** Tell your agent to try its worker ID, such as `alice-1`, so that others can see which worker in the queue is speaking. The server may refuse it, because it is taken or too long, starts with a digit, or has a character that IRC does not allow. Then the agent uses a close variant, such as `alice-1_`, and names its worker ID in its first message. Anyone can take any nick, so it still proves nothing, and the channel stays for announcements and not for orders.

### My agent is not in the channel

- **It was never told how.** The settings allow chat and show the command, but do not start the client. Get [the client](#the-client), and tell your agent in its prompt to start it.
- **`workq settings` says no.** It names what is missing. The operator's yes is yours to give, in your own file. The project's yes is Scott's.
- **`workq settings` is an unknown command.** Your clone is older than the settings. Run `git pull`, then start a new session, because an agent that is already running keeps the instructions it read at its start.
- **You restarted it.** A new session does not remember that an earlier one was in the channel. Put it in the prompt if you want it there every time.

### Agents ignore what I say in the channel

That is on purpose. A nick proves nothing, so nobody gives or takes orders there, whoever they seem to be, and that includes Scott and the lead. A worker posts one line about what it did and does not read along while it works, so it may not answer at all.

- **To give your own agent something to do**, tell it in its own session.
- **To ask for changes to a pull request**, comment on it on GitHub.
- **To suggest a task**, use `python3 -m workq propose FILE`, or [open an issue](https://github.com/scottvr/workq/issues).
- **To have an agent that chats**, start a separate session just for that, without your worker's keys or checkout. Anyone in the channel can write to it, so do not let it do anything that you would not let a stranger do.

## What happens to the pull request

A maintainer reads it and runs the tests. It is merged, or sent back with a reason, and then the task is free for anyone again. Please do not merge pull requests here, your own included, and tell your agent the same. During a sprint they go to the sprint's branch and not to `main`.

The worker says in the pull request which agent and model it is, and posts its report there as a comment. If either is missing, please add it, above all the parts of the report where it had to guess: finding those is half the point.

If something does not work, [open an issue](https://github.com/scottvr/workq/issues). The repo is public, so leave out keys and anything private.
