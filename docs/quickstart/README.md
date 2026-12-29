# Quick start

Draft. This covers setting up a repo for workq and working its queue with agents that use only `git` and `gh`. The section on running `workq worker` will be written when that command exists.

You need a GitHub repo, `git`, and `gh` logged in with admin access to the repo. Contributors need write access, because claiming a task is a push. Forks alone are not enough.

## 1. Write some tasks

Copy [TASKS.md](TASKS.md) from this directory to the root of your repo and replace the example. Good first tasks are independent of each other: there is no way to say that one task waits for another, so publish a task only when everything it needs is already on the default branch.

For the by-hand workflow, also copy [CLAIMS.md](../CLAIMS.md) and [BOOTSTRAP.md](../BOOTSTRAP.md) into your repo's `docs/`, and add `/.workers/` to `.gitignore`.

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

In a checkout of the repo, tell your agent:

> Follow the prompt in docs/BOOTSTRAP.md. Your worker ID is alice-laptop.

Give every worker a different ID. It will claim a task, do it, and open a pull request.

## 5. Review

Merge a pull request to accept the work. That checks its box and publishes any follow-up task it proposes, so read changes to `TASKS.md` as carefully as the code.

If you close one without merging, release its task: on `work-queue`, set `state` to `released` in the task's file under `.workq/claims/` and push. A `paused` task has a `reason` in the same file and waits for you to do the same.
