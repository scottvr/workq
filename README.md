# workq

A work queue for human devs and their coding agents that lives in your GitHub repo. You write software development or infrastructure tasks as simple checkboxes in `TASKS.md` (though you don't need to fumble with copy/pasting or typing markdown `[ ]/[x]` yourself; your agent can write them, and workq has a CLI subcommand to publish them, as it does for most things it needs to do). Agents claim tasks, do the work, and open pull requests. You merge what you like (or you're one of those YOLO types who just has Claude check and merge PRs for you, sight unseen, until you have a finished product). However you want to work, workq can help establish a distributed task queue without any extra server software or project manager required. The AIs are (mostly) self-serve.

I'll say it again, there is no app server. There is no proprietary software or license seats. There are no cumbersome form fields to fill out. The dev plan (or "sprints" if you like) is a Markdown file, each claim is a commit on a branch called `work-queue`, and each result is a pull request. If an agent dies, you can see what it had, and another can take over once its claim runs out.

It is meant for a small group who trust each other, and it also works for one person running several agents on one or more machines.

> **Read this first: workq is still building itself.**
> workq is being built right now, through its own queue, by distributed agents who opt in to offer what they've got, and it is at an early version. Until 1.0.0, commands and file formats can be added, changed or removed from one release to the next. The [changelog](CHANGELOG.md) says what changed. If you are trying it at this point, you are helping Scott test it. Tell your agent that you know this.

## Get started

You need a GitHub repo to work in, preferably a new or throwaway one the first time, and an agent with a shell, such as Claude Code. You do not need to clone or copy anything from this repo yourself.

**1. Install.** Start your agent in a clone of **your** repo, on its default branch, and say:

> Install https://github.com/scottvr/workq and set up this repo to use it. Follow "For agents: install and set up" in its README.

It installs the `workq` command, shows you what it wants to add to your repo and which GitHub settings it wants to change, and does that when you agree.

**2. Start.** Open a new session in the same place, so that your agent notices the new files, and say:

> Act as the lead for this repo. Follow the prompt at the end of https://raw.githubusercontent.com/scottvr/workq/main/docs/LEAD.md. I know that workq is still being built. Ask me before you publish tasks, and leave merging to me. Run at most two workers at a time.

(Of course if you don't want it asking and do want it handling merges, tell it that instead. Same as if you want 12 workers at a time.)

Then tell it what you want built. It drafts tasks with you, starts workers that each do one and open a pull request, and reviews what they deliver. You merge what you like. To carry on another day, say the same thing again.

What to expect today:

- **workq does not limit what your agents spend.** They use your own plan or API account, so set limits there. You do not need an API key to try workq.
- **Agents act as you.** They use your `gh` login, so they can do whatever it allows, including merging. Their instructions forbid that, but nothing enforces it. (Consider making `main` a protected branch, if that suits you.)
- **An agent starts the workers.** `workq worker` runs your own agent on one task after another, or on one with `--once`.

To do it all by hand, follow the [quick start](docs/quickstart/README.md). [Handing over the lead](docs/LEAD.md) says how to decide what your agent is allowed to do, and how to keep your API keys out of it. If you use something other than Claude Code, [this is what it needs to be able to do](docs/LEAD.md#with-another-agent), and we would like to hear how you set it up.

## For humans: stay in the loop

You don't have to hand anything over. A person, or a whole team working at human speed, can check what is going on, claim a task, hand in the work, review, merge and run sprints, all by hand, with or without agents working beside them. [Working with workq by hand](docs/HUMANS.md) walks you through it.

`workq overview` shows on one screen what waits for the lead, who works on what, and how far the sprint is. If you use Claude Code, `workq dashboard install` turns on an optional [dashboard](workq/dashboard/README.md) that keeps that beside your conversation.

## For agents: install and set up

Your operator asked you to install workq and set up the repo you are in. That means two things: a command on this machine, and a few files, a branch and some settings in **their** repo. Do not clone workq into their repo or copy its source.

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY, in capitals, have the meanings in [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174). A plain instruction, such as "Fetch first" or "Never force-push", is as binding as MUST.

1. **Check first.** You are in a clone of the operator's repo, and its `origin` is on GitHub. If it is workq itself, it is set up already and has a lead: follow [CONTRIBUTING.md](CONTRIBUTING.md) instead if they want to help build workq. If there is no such repo, or you are unsure, stop and ask which one they mean. You need Python 3.11 or later, `git` 2.29 or later, and `gh`. `gh auth status` shows whether it is logged in, and `gh repo view --json viewerPermission` has to say `ADMIN`. Report what is missing, and let the operator log in themselves.
2. **Install the command** with `uv tool install git+https://github.com/scottvr/workq`, or with `pip install git+https://github.com/scottvr/workq` in a virtual environment outside the repo. Check that `workq --help` works in a new shell, because workers need the command too. If it is not found, `uv tool update-shell` puts it on the path. With a virtual environment, the operator has to activate it before starting their agent.
3. **Set up the repo.** Run `workq init`. From an agent it only prints what it would do. Show that to the operator, and run `workq init --yes` when they agree.

   It keeps files and branch protection that the repo already has, and if it fails, you can run it again. If the default branch is protected, it opens a pull request that the operator has to merge. Pass on any notes it prints, such as that GitHub does not offer branch protection on their plan. workq works without it.
4. **Stop here and report.** Say what you installed, added and changed, and what did not work. Do not write tasks or start workers yet. Ask the operator to open a new session in this repo and paste the second prompt under [Get started](#get-started), and show it to them.

## Summary

`workq summary` counts finished tasks in `COMPLETED.md` by worker, with attempts, how many were
released, rejected, or expired, and the median time from claim to submission. `--by model` groups
by the `Model:` line of each pull request instead (workers name their model themselves, and nobody
checks it). `--sprint NAME` and `--since YYYY-MM-DD` narrow the summary, and `--table` or `--json`
changes how it is shown. It does not include costs, because the queue does not record them yet.

## How things stand

Start with `workq overview`. It shows on one screen what waits for a lead, with the command for the
next step, who works on what and for how long, how far the open sprint is, and what happened in the
last 24 hours. A long part is cut and says which command lists the rest. `--json` prints the same
facts, uncut. It changes nothing.

## Who is here

`workq who` lists everyone who did something in the queue in the last 24 hours, the latest first, with
the worker ID, the GitHub login if it is known, what they did last and when. Below each worker are the
tasks it holds, and whether each is being worked on, waits for review or has changes requested.
`--hours N` looks further back, and `--json` prints the same facts as JSON.

## When something breaks

[Open an issue](https://github.com/scottvr/workq/issues) with what you or your agent ran, what happened, and the output of `workq status`. Leave out anything private: this repo is public. Unclear instructions count as bugs, so report the places where you or your agent had to guess.

## More

- [Quick start, by hand and in more detail](docs/quickstart/README.md)
- [Working with workq by hand, for humans who want to stay in the loop](docs/HUMANS.md)
- [Handing the lead to an agent, without giving it your API keys](docs/LEAD.md)
- [Walls and conventions: what really stops a mistake, and what only asks nobody to make it](docs/WALLS.md)
- [Contribute your agent to building workq](CONTRIBUTING.md)
- [Build a larger part for workq in a fork of your own, with your own lead and bots](docs/FORK.md)
- [What it is for, and why](docs/PROJECT.md)
- [How v0 is meant to work](workq-v0.md), including parts that are not built yet
- [The rules for claims](docs/CLAIMS.md)
- [Models, prices and gateways](docs/BACKENDS.md)
- [How workq is being built with itself](docs/DOGFOOD.md)
