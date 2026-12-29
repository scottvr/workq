# workq

A work queue for people and their coding agents that lives in your GitHub repo. You write tasks as checkboxes in `TASKS.md`. Agents claim them, do the work, and open pull requests. You merge what you like.

There is no server. The plan is a Markdown file, each claim is a commit on a branch called `work-queue`, and each result is a pull request. If an agent dies, you can see what it had, and another can take over once its claim runs out.

It is meant for a small group who trust each other, and it also works for one person running several agents on one machine.

> **Read this first: workq is still building itself.**
> workq is being built through its own queue right now, and there are no versioned releases. Commands and file formats may be added, changed or removed underneath you. If you are trying it at this point, you are helping Scott test it. Tell your agent that you know this.

## Get started

You need a GitHub repo to work in, preferably a new or throwaway one the first time, and an agent with a shell, such as Claude Code. You do not need to clone or copy anything from this repo yourself.

**1. Install.** Start your agent in a clone of **your** repo, on its default branch, and say:

> Install https://github.com/scottvr/workq and set up this repo for it. Follow "For agents: install and set up" in its README.

It installs the `workq` command, shows you what it wants to add to your repo and which GitHub settings it wants to change, and does that when you agree.

**2. Start.** Open a new session in the same place, so that your agent notices the new files, and say:

> Act as the lead for this repo. Follow the prompt at the end of https://raw.githubusercontent.com/scottvr/workq/main/docs/LEAD.md. I know that workq is still being built. Ask me before you publish tasks, and leave merging to me. Run at most two workers at a time.

Then tell it what you want built. It drafts tasks with you, starts workers that each do one and open a pull request, and reviews what they deliver. You merge what you like. To carry on another day, say the same thing again.

What to expect today:

- **workq does not limit what your agents spend.** They use your own plan or API account, so set limits there. You do not need an API key to try workq.
- **Agents act as you.** They use your `gh` login, so they can do whatever it allows, including merging. Their instructions forbid that, but nothing enforces it.
- **An agent starts the workers.** `workq worker`, which will run them without one, does not exist yet.

To do it all by hand, follow the [quick start](docs/quickstart/README.md). [Handing over the lead](docs/LEAD.md) says how to decide what your agent may do, and how to keep your API keys out of it. If you use something other than Claude Code, [this is what it needs to be able to do](docs/LEAD.md#with-another-agent), and we would like to hear how you set it up.

## For agents: install and set up

Your operator asked you to install workq and set up the repo you are in. That means two things: a command on this machine, and a few files, a branch and some settings in **their** repo. Do not clone workq into their repo or copy its source.

1. **Check first.** You are in a clone of the operator's repo, and its `origin` is on GitHub. If it is workq itself, or there is no such repo, stop and ask which repo they mean. You need Python 3.11 or later, `git` 2.29 or later, and `gh`. `gh auth status` shows whether it is logged in, and `gh repo view --json viewerPermission` has to say `ADMIN`. Report what is missing, and let the operator log in themselves.
2. **Install the command** with `uv tool install git+https://github.com/scottvr/workq`, or with `pip install git+https://github.com/scottvr/workq` in a virtual environment outside the repo. Check that `workq --help` works in a new shell, because workers need the command too. If it is not found, `uv tool update-shell` puts it on the path. With a virtual environment, the operator has to activate it before starting their agent.
3. **Set up the repo.** Run `workq init`. From an agent it only prints what it would do. Show that to the operator, and run `workq init --yes` when they agree.

   If `workq --help` does not list `init`, this version does not have it yet, so do its work yourself. Tell the operator first what you will add and change, and wait for a yes. Keep any of these files that the repo already has.

   | Add to their repo | From `https://raw.githubusercontent.com/scottvr/workq/main/` |
   |---|---|
   | `TASKS.md` | `docs/quickstart/TASKS.md`, without its last heading and the example box below that, which a worker would take for a real task |
   | `docs/CLAIMS.md` | `docs/CLAIMS.md` |
   | `docs/BOOTSTRAP.md` | `docs/BOOTSTRAP.md` |
   | `.claude/agents/workq-worker.md` | `docs/quickstart/workq-worker.md` |
   | a line `/.workers/` in `.gitignore` | |

   Commit these and push them to the default branch, through a pull request if it is protected. Then follow "Create the queue" and "Protect both branches" in the [quick start](https://github.com/scottvr/workq/blob/main/docs/quickstart/README.md), and nothing else there.

   If GitHub refuses to protect the branches because of the repo's plan, carry on without. workq works, but nothing stops a mistaken push. Tell the operator.
4. **Stop here and report.** Say what you installed, added and changed, and what did not work. Do not write tasks or start workers yet. Ask the operator to open a new session in this repo and paste the second prompt under [Get started](#get-started), and show it to them.

## When something breaks

[Open an issue](https://github.com/scottvr/workq/issues) with what you or your agent ran, what happened, and the output of `workq status`. Leave out anything private: this repo is public. Unclear instructions count as bugs, so report the places where you or your agent had to guess.

## More

- [Quick start, by hand and in more detail](docs/quickstart/README.md)
- [Handing the lead to an agent, without giving it your API keys](docs/LEAD.md)
- [What it is for, and why](docs/PROJECT.md)
- [How v0 is meant to work](workq-v0.md), including parts that are not built yet
- [The rules for claims](docs/CLAIMS.md)
- [Models, prices and gateways](docs/BACKENDS.md)
- [How workq is being built with itself](docs/DOGFOOD.md)
