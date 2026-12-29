# Quick start

Draft. This covers setting up a repo for workq and working its queue with agents that use only `git` and `gh`. The section on running `workq worker` will be written when that command exists.

You need a GitHub repo, Python 3.11 or later, `git`, and the GitHub CLI `gh`. Run `gh auth status` to check that you are logged in. Setting up needs admin access to the repo. Contributors also need `gh`, logged in as themselves, and write access, because claiming a task is a push. Forks alone are not enough.

## 1. Write some tasks

Copy [TASKS.md](TASKS.md) from this directory to the root of your repo and replace the example. Workers pick at random and there is no way to say that one task waits for another, so publish a task only when everything it needs is already on the default branch.

For the by-hand workflow, also copy [CLAIMS.md](../CLAIMS.md) and [BOOTSTRAP.md](../BOOTSTRAP.md) into your repo's `docs/`, and add `/.workers/` to `.gitignore`. If you use Claude Code, copy [workq-worker.md](workq-worker.md) to `.claude/agents/` as well. Step 4 explains what it is for.

Commit and push all of it to your default branch.

## 2. Create the queue

Claims live on a branch that shares no history with your code. Run this in your repo once:

```sh
commit=$(git commit-tree "$(git mktree </dev/null)" -m "Start work queue")
git push origin "${commit}:refs/heads/work-queue"
```

## 3. Protect both branches

Anyone who can push claims can also push to your default branch, which is where workers get their instructions. Require pull requests there. Change `main` if yours has another name:

```sh
gh api -X PUT 'repos/{owner}/{repo}/branches/main/protection' --input - <<'JSON'
{"required_pull_request_reviews": {"required_approving_review_count": 0},
 "enforce_admins": true, "required_status_checks": null, "restrictions": null}
JSON
```

This applies to you too, so from now on you publish tasks through a pull request you merge yourself. It does not control who may merge. Raise the approval count if your contributors should not merge their own work.

Then block force pushes and deletion on the queue, which protection does by default:

```sh
gh api -X PUT 'repos/{owner}/{repo}/branches/work-queue/protection' --input - <<'JSON'
{"required_pull_request_reviews": null,
 "enforce_admins": true, "required_status_checks": null, "restrictions": null}
JSON
```

GitHub may not offer branch protection for a private repo on a free plan.

## 4. Start a worker

A worker should not be able to start other agents. It reads your repo's documents, and one that mistakes setup instructions like these for its own could start more workers, each spending money to look for tasks.

**In Claude Code**, `workq-worker.md` defines an agent type that has file and shell tools but none for starting subagents. In a session opened in the repo, say:

> Launch a workq-worker agent with this prompt: Follow the prompt in docs/BOOTSTRAP.md. Your worker ID is alice-laptop.

If the session does not recognize the type, restart it.

**With another agent**, turn off its ability to start subagents if you can, then give it the same prompt:

> Follow the prompt in docs/BOOTSTRAP.md. Your worker ID is alice-laptop.

Either way the worker still has a shell, so it could run an agent CLI from there. The prompt tells it not to, but nothing stops it.

Give every worker a different ID. It will claim a task, do it, and open a pull request.

## 5. Review

Merge a pull request to accept the work. That checks its box and publishes any follow-up task it proposes, so read changes to `TASKS.md` as carefully as the code.

To turn one down, run `workq reject PR --reason WHY` in a clone of the repo, with the pull request's number. It closes the pull request and releases its task, or pauses it with `--pause`. Without the CLI, close it yourself, then on `work-queue` set `state` to `released` in the task's file under `.workq/claims/` and push. A `paused` task has a `reason` in the same file and waits for you to release it.
