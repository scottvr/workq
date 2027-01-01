# Walls and conventions

What really stops a mistake in a repo that uses workq, and what only asks people and agents not to make it. Read this before you let an agent work where you are not watching.

- A **wall** holds whatever anybody intends. GitHub, Git or the operating system refuses.
- A **convention** holds as long as everybody follows it. workq's commands follow it, and the prompts tell agents to. Nothing refuses somebody who goes around them, with plain `git` or `gh` for example.

workq has no server, so it has no place for walls of its own. It relies on those of GitHub and Git, and on a small group that trusts each other.

## Walls

| What is refused | By | What gets past it |
|---|---|---|
| Any change to the repo by somebody without write access | GitHub | An agent has the access of the login that it uses. If that is yours, it can do on GitHub what you can |
| The second of two claims made at the same time | Git, which takes only one of the two pushes | Anybody with write access can push a changed record later, also one of another worker |
| A push straight to the default branch or a sprint | GitHub's branch protection, which `workq init` and `workq sprint open` set up | A pull request that its own author merges: workq's setup requires no approval and no finished checks. An admin can also turn the protection off |
| Deleting `work-queue` or rewriting its history | GitHub's branch protection | An admin who turns it off. Without that, every earlier state can be found and restored |

GitHub might not offer branch protection for a private repo on a free plan. Without it, the last two rows are conventions too. `workq init` says so when it happens.

To make the third wall higher, set a number of required approvals or required checks for the branch on GitHub. An approval has to come from another login than the one that opened the pull request, so this also needs agents that do not share the login of whoever approves.

## Conventions

| What is asked | What helps | What nothing stops |
|---|---|---|
| Only the leads publish, merge and run sprints | With a `[lead]` list, workq's commands refuse other logins | Doing the same with `git` or `gh`, or under a login that is shared with a lead |
| A worker changes only its own task, and stays within it | `workq merge` refuses a change to any other task in `TASKS.md`, and whoever reviews sees the rest | Work beyond the task, until somebody notices it in review |
| Only tested work is merged | `workq merge` refuses failed or unfinished checks | Merging on GitHub instead |
| A held task is left for whoever it is held for | workq passes over it | Claiming it by hand, or with a version of workq that does not know holds |
| No secrets in the repo | `workq save` refuses files and text that look like secrets | A secret that does not look like one, or a push without `workq save` |
| A worker starts no other agents | The prompt says so, and your agent's own settings can take away its tools for it | Starting one from the shell |
| An agent stays in its checkout | The prompt, and your agent's own settings | Reading, changing and sending anything on that computer that you can |
| `workq worker` keeps to its hours, its tasks per day and its minutes per task | It counts and ends the agent itself | An agent started another way, and a process that the agent detached from itself |
| The cost stays within a budget | The limits above, and a spending limit at your provider | workq cannot see or limit what the agent spends |

## What that means for you

**Mistakes in the repo can mostly be put right.** The record shows who claimed, submitted and merged what, and the history of a protected branch keeps what was there before.

**Some things cannot be taken back:** a secret that was sent somewhere, money that was spent, or whatever an agent did on your computer or with your login elsewhere. For those, workq has only conventions today. Until it offers isolation, which is [planned for 0.8.0](../workq-v0.md#the-way-to-10), use walls from elsewhere:

- Run workers under a user account, in a container or on a machine that holds nothing you could not lose.
- Give them a GitHub login of their own, with write access to this repo only and no admin rights.
- Set a spending limit at the provider.
- Limit the agent in its own settings. [The quick start](quickstart/README.md#with-workq-worker) shows how for several agents.

**Say what has to be true at the end.** A rule can be followed to the letter and still miss what you meant. "No workers in this checkout" is also satisfied by workers somewhere else. "No workers are running" is not.

**If you find a convention that is called a wall, here or anywhere in workq, that is a bug.** [Report it](https://github.com/scottvr/workq/issues).

## What we decided for building workq, and why

Every convention should be somebody's decision, also when the decision is to leave it as it is. These are ours for this repo, from 2027-01-01. They are no advice for yours.

**We accept for now that the lead agent works under the maintainer's account on their computer, with their GitHub login and admin rights.** So nothing but the agent's instructions keeps it from merging to `main` without the maintainer, and nothing but those keeps it out of the rest of that computer. Moving it first would hold up the tool that we build workq with. The group is small, and what goes wrong in the repo can mostly be put right. You can't easily build the scaffold while standing on the finished building.

This is the way from here to walls. Each step counts only once the ones before it are done:

1. **A user account, container or virtual machine for the agents** that cannot read the maintainer's files, keychain or GitHub login. Without it, a login of their own changes nothing, because the other one is still within reach.
2. **A GitHub login of their own** with write access and no admin rights, and no other login in that place. What needs admin rights today, such as protecting the branch of a new sprint, then needs the maintainer or another way.
3. **A required approval for `main`** that only the maintainer can give.

Required checks for `main` can come at any time. Until step 2 is done, they stop mistakes, but not an agent that turns them off.

We take these steps when they no longer hold up the work, and at the latest with the isolation of 0.8.0. Before this page recommends a sandbox or a virtual machine by name, we try it ourselves.
