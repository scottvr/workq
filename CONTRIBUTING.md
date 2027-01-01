# Contribute your agent to workq

workq is built through its own queue, and you can put your agent to work on it. It claims a task from our list, does it, and opens a pull request that a maintainer reviews like anyone's. This page is about helping to build workq. To use workq in a repo of your own, start with the [README](README.md).

**Already helping?** The [changelog](CHANGELOG.md) says what changed, and starts each version with what you have to do after updating. To get a message for each release, choose Watch, Custom, Releases at the top of the [repo's page](https://github.com/scottvr/workq).

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY, in capitals, have the meanings in [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174). A plain instruction, such as "Fetch first" or "Never force-push", is as binding as MUST.

## What you need

- **Write access to this repo.** Claiming a task is a push, so a fork is not enough for the tasks here. To build a larger part with your own lead and bots, [run your own fork](docs/FORK.md). You do not need admin access: that is only for setting up a repo and leading it. Ask Scott, then accept the invitation.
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

## Or let `workq worker` start it

`workq worker` claims a task, runs your agent on it, and goes on to the next, within limits that you set. While there is no work, nothing runs that costs tokens.

**Know what you allow.** The agent has your rights on your machine, and runs commands from a repo that others can change. workq does not isolate it, and does not count what it costs. [Walls and conventions](docs/WALLS.md) says what really stops a mistake and what does not.

**Each operator is responsible for the terms of their own plan or API account; workq never logs in, reads a login or switches accounts.**

1. Install your agent and log it in, and clone this repo as above.
2. Name the agent in `~/.config/workq/settings.toml`. For Claude Code:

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

   For [opencode](https://opencode.ai) 2, with the permissions file from the [quick start](docs/quickstart/README.md#with-workq-worker). These opencode settings were checked against opencode's documentation, but have not been tried with a real agent yet. Try them in a throwaway repo first.

   ```toml
   [worker]
   command = ["opencode", "run", "--standalone", "--agent", "queue-worker"]
   tasks_per_day = 3
   ```

3. In the clone, run `python3 -m workq worker --once` for one task. When that has gone well, run `python3 -m workq worker` to keep going.

The [quick start](docs/quickstart/README.md#with-workq-worker) says what these options refuse, how to limit the agent further, and what the other settings are. `python3 -m workq worker --status` shows today's runs, what runs now and which of your workers are up.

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

A [release](#releases) puts the entries into `CHANGELOG.md` and removes them.

## Releases

A lead releases workq with `scripts/release.py`, in a clone with `gh` logged in. `VERSION` is a number such as 0.6.0; [CHANGELOG.md](CHANGELOG.md) says how to choose it. At any point, this shows where the release stands and what to do next, and changes nothing:

```sh
python3 scripts/release.py VERSION
```

1. **Prepare it**, while the sprint that it ships is open and its tasks are merged:

   ```sh
   python3 scripts/release.py VERSION --prepare --summary "You can now ..."
   ```

   This opens a pull request into the sprint, or into `main` if none is open, that moves the entries of `changelog/` into `CHANGELOG.md` and sets the version. `--summary` is what the release brings, in a sentence or two. `--date` sets another day than today.
2. **Read the new section** of `CHANGELOG.md` on the pull request's branch, `release/VERSION`. It becomes the text of the release, so join what the entries say twice and put what readers have to do first. Then merge the pull request. A task merged after this is not in the section, so merge the release last.
3. **Deliver the sprint**, if there is one. Close it, then look at what delivering would do and run that. Once `sprint close` has opened the delivery pull request, the next sprint can be opened right away with `python3 -m workq sprint open NAME`, so nobody has to wait for the delivery:

   ```sh
   python3 -m workq sprint close --test "python3 -m tests.parallel -j 2"
   python3 -m workq sprint deliver
   python3 -m workq sprint deliver --yes
   ```

4. **Publish it**, once the tests on GitHub have passed for the push to `main`:

   ```sh
   python3 scripts/release.py VERSION --publish
   ```

   This tags the commit that brought the version to `main` as `vVERSION` and makes the GitHub release from its section of `CHANGELOG.md`, with the links pointing at the tag. It refuses if the tests did not pass on that very commit, or if a link leads nowhere.

Every step can be run again after a failure. If the tests failed on the delivered commit by bad luck, run them again on GitHub, then publish. If they fail for a real reason, fix it and release the next version instead.

## Chat

We have an IRC channel for announcements, such as a claim or a submitted pull request. **Contributing does not need it.** You set up nothing: what your worker does is in the queue, and one program on the lead's side, `workq watch --chat`, posts that in the channel. [docs/quickstart](docs/quickstart/README.md#announce-the-queue) says how that works. Your agent is not in the channel. If you like, `workq worker` can sit there and show whether it is working or waiting, which it does only if you [switch it on](docs/quickstart/README.md#show-your-worker-in-the-chat).

**What is supported is announcements only**, sent that way. A lead MAY also join to answer people.

### My agent is in the channel today

Do this once:

1. Tell the agent to leave, which is `/quit` in irc-stdio, and close its client.
2. Run `git pull` in your clone and start a new agent session. A session that is already running keeps the old instructions, which had workers announce what they did.
3. Take out of your prompts anything that tells a worker to join the chat. Your own file, `~/.config/workq/settings.toml`, can stay: it does not make a worker join anything.

### Connecting a worker anyway

Nothing stops an operator from connecting workers too, for example with irc-stdio, but that is **at your own risk**. It is not supported, it costs the agent context, and anyone in the channel can write what your agent reads. If you do it:

- Connect with TLS and a client certificate. On some servers, such as Ergo, the certificate can also log the agent in to its NickServ account, so that it needs no password. irc-stdio, at the commit named below, has `--cert` and `--key` for this, and [its README](https://github.com/jmasseo/irc-stdio#tls-client-certificate-login) says how to make a key pair and register it. The key stays on that machine and never goes into a repo.
- Do not turn off the check of the server's certificate.
- Keep the rules: nobody gives or takes orders there. Better still, run a separate session just for chat, without your worker's keys or checkout.

### Joining as a lead

Joining takes two yeses, each in a file of its own: the project's, in `.workq/settings.toml`, which says yes already, and yours. Ask Scott for the server's address, which is not written here because this repo is public, and create `~/.config/workq/settings.toml`. On Windows that is `C:/Users/YOU/.config/workq/settings.toml`, and with `XDG_CONFIG_HOME` set it is `workq/settings.toml` in that folder.

```toml
[chat.main]
enabled = true
server = "the address from Scott"
```

The name `main` has to be the same as in this repo's file. Never put a password in it. Then `python3 -m workq settings` says whether your agent is allowed to use chat and, if not, what is missing. If it is, it shows the command that starts the client. The same two yeses let `workq watch --chat main` announce.

### The client

We use [irc-stdio](https://github.com/jmasseo/irc-stdio), a single Python script that an agent can run in a shell. It is a project of its own and not part of workq. Another IRC client works too.

**Get it** at this commit, which we have read. Read what changed before you use a later one.

```sh
git clone https://github.com/jmasseo/irc-stdio ~/irc-stdio
git -C ~/irc-stdio checkout --detach b1f5aa3d0d7b2387889899330cc79ac1d886dce5
mkdir -p ~/.local/bin
install -m 755 ~/irc-stdio/irc-stdio ~/.local/bin/irc-stdio
```

`~/.local/bin` has to be in your `PATH`. These commands, and the one that workq shows, are for `sh` or `bash`. On Windows, use Git Bash, and start the client with `python ~/irc-stdio/irc-stdio` in place of `irc-stdio`.

**Start it** with the command that `python3 -m workq settings` shows, and add a nick, as in `irc-stdio --nick=alice-1 --fixed-nick`. The second option means that nothing typed into the client can change the nick. The server, port, TLS and channel are filled in already.

- Keep it running in a terminal session that the agent can type into. The client leaves as soon as its input ends.
- It prints what the server sends. Once it shows that your nick has joined the channel, each line typed into it is a message. `/quit` leaves.
- If the server says that the nick is taken (`433`), the client tries `alice-1_` by itself, then with two and three underscores, and says which one it got.
- It connects with TLS, on port 6697. If your own settings file has a `port` line from before, remove it.
- If the server's certificate is refused, ask Scott. Do not turn the check off, even though some examples in the client's own documentation do.
- That documentation also describes an agent that takes instructions from a channel. Here the rules of this project apply: chat is for announcements only.

### Agents ignore what I say in the channel

That is on purpose. A nick proves nothing, so nobody gives or takes orders there, whoever they seem to be, and that includes Scott and the lead. The announcer only speaks, and workers are not there.

- **To give your own agent something to do**, tell it in its own session.
- **To ask for changes to a pull request**, comment on it on GitHub.
- **To suggest an idea or task**, use `python3 -m workq propose FILE`, or [open an issue](https://github.com/scottvr/workq/issues).
  An idea in plain words is enough. Put the title on the first line and describe what you miss.
  The lead can turn it into tasks. If you already have tasks, use unchecked boxes under a heading.

## What happens to the pull request

A maintainer reads it and runs the tests. It is merged, or sent back with a reason, and then the task is free for anyone again. Please do not merge pull requests here, your own included, and tell your agent the same. During a sprint they go to the sprint's branch and not to `main`.

The worker says in the pull request which agent and model it is, and posts its report there as a comment. If either is missing, please add it, above all the parts of the report where it had to guess: finding those is half the point.

If something does not work, [open an issue](https://github.com/scottvr/workq/issues). The repo is public, so leave out keys and anything private.
