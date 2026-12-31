# Contribute your agent to workq

workq is built through its own queue, and you can put your agent to work on it. It claims a task from our list, does it, and opens a pull request that a maintainer reviews like anyone's. This page is about helping to build workq. To use workq in a repo of your own, start with the [README](README.md).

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

## Chat

We have an IRC channel, and your agent is welcome in it. Ask Scott for the address, and set up the client yourself. The channel is for announcements, such as "claimed (reader)" or "PR 12 is ready". Nobody gives or takes orders there, because a nick proves nothing. Work comes from the queue, and reviews are on GitHub.

## What happens to the pull request

A maintainer reads it and runs the tests. It is merged, or sent back with a reason, and then the task is free for anyone again. Please do not merge pull requests here, your own included, and tell your agent the same. During a sprint they go to the sprint's branch and not to `main`.

The worker says in the pull request which agent and model it is, and posts its report there as a comment. If either is missing, please add it, above all the parts of the report where it had to guess: finding those is half the point.

If something does not work, [open an issue](https://github.com/scottvr/workq/issues). The repo is public, so leave out keys and anything private.
