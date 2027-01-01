# Run your own fork of workq

For somebody who wants to build a larger part for workq with their own lead and bots, and offer it to workq when it is ready. In your fork you decide everything. Nothing reaches workq until you open a pull request there and its maintainer merges it.

To do single tasks from workq's own list, you need no fork: see [CONTRIBUTING.md](../CONTRIBUTING.md).

You can follow this page yourself or give it to your agent, with your yes to run `workq init` in your fork. Replace `YOU` with your GitHub login. On Windows, type `python` for `python3`.

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY, in capitals, have the meanings in [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174). A plain instruction, such as "Fetch first" or "Never force-push", is as binding as MUST.

## 1. Fork and clone

Do this in a new folder, so that it does not meet a clone of workq that you already have:

```sh
mkdir workq-fork
cd workq-fork
gh repo fork scottvr/workq --clone --default-branch-only
cd workq
gh repo set-default YOU/workq
git remote set-url --push upstream no-push
git remote -v
```

- **`--default-branch-only`** leaves workq's `work-queue` and sprints behind, so your fork starts with a queue of its own.
- **`gh repo set-default`** matters: after a fork, `gh` uses the original repo, and a plain `gh pr create` would open your pull request there.
- **`no-push`** makes every push to workq fail. You might have write access there, and your bots use your login.

`git remote -v` MUST show your fork for `origin`, and `no-push` as the push address of `upstream`.

On GitHub, a fork starts without issues and without running workflows:

- Turn on issues, which `workq propose` needs: `gh repo edit YOU/workq --enable-issues`
- Open the **Actions** tab of your fork and allow the workflows, so that the tests run on your pull requests.

## 2. Change the settings, before `workq init`

`workq init` protects `main`, and from then on every change to it needs a pull request. So do this first. Change two files in your clone, on `main`:

1. **`.workq/settings.toml`**: replace everything in it with this. It makes you the lead, and takes out workq's chat, so that news of your fork does not go there.

   ```toml
   [lead]
   logins = ["YOU"]
   ```

2. **`AGENTS.md`**: add this section at the end. Agents look there for a repo's rules, and the prompts below send them there too, whichever model you use that day.

   ```markdown
   ## This is a fork

   - This is the fork of scottvr/workq that YOU owns, with its own queue and lead. Where a document here names scottvr/workq as the place to clone, claim or open issues, use YOU/workq.
   - Push only to `origin`, and never to `upstream`. Only the lead opens a pull request at scottvr/workq, after YOU said yes to that one.
   - The rules are in docs/FORK.md, under "Rules for every bot".
   ```

If your clone has no `docs/FORK.md`, because you forked before workq 0.5.5, save this page there. The bots need its rules.

Then push all of it, and check:

```sh
git add .workq/settings.toml AGENTS.md docs/FORK.md
git commit -m "Make this fork a project of its own"
git push origin main
python3 -m workq settings
```

It MUST name you under `leads`, say that your login can run lead commands, and list no chat from the repo.

Your own settings file, `~/.config/workq/settings.toml`, counts for all repos on your computer. So the limits in `[worker]`, such as `tasks_per_day`, are shared between your fork and workq itself.

## 3. Set up the queue

```sh
python3 -m workq init
git pull
python3 -m workq sprint open sprint/first
```

`init` shows what it will do and asks first. It MUST name only your fork. Use `python3 -m workq` in the clone, which runs the code you have there.

Now give your lead this prompt, in the clone:

> You are the lead of this fork, YOU/workq. Read AGENTS.md and docs/FORK.md, and then follow the prompt at the end of docs/LEAD.md. `workq init` has been run. Ask me before you publish tasks, and before you open a pull request at scottvr/workq.

And each worker this one, with an ID of its own:

> Read AGENTS.md and docs/FORK.md, and then follow the prompt in docs/BOOTSTRAP.md. Your worker ID is YOU-1.

## Rules for every bot

**Where things go**

- Work only in the fork and in clones of it. Name the repo whenever you call `gh`: `--repo YOU/workq`.
- One task, one branch, one pull request, to the fork's open sprint. `workq start` and `workq submit` take care of that.
- The fork is public. No keys, webhook addresses or private matters in files, tasks, commits or pull requests.

**While you work on a task**

- Save with `workq save`, so that a bot with another model can go on if yours runs out of quota. `workq pause` hands the task back with a note.
- **Never rebase or force-push a branch that is already pushed.** Others might have it, and workq relies on it. If the sprint has moved, merge it into your branch.
- Before you submit, run all tests: `python3 -m tests.parallel`. Say in the pull request what you ran, what it showed, and what you did not check. Do not skip or weaken a test to make it pass.

**For the lead**

- Merge only what you have read and tested, and only when GitHub's tests are green.
- What you need from workq itself goes to workq as a proposal: write the task in a file, and run `python3 -m workq propose FILE` in a clone of scottvr/workq, not in the fork.
- Leave workq's version number and `CHANGELOG.md` alone. workq's own releases change them.

## Keep up with workq

Do this after each release of workq, and always before you offer something:

```sh
git fetch origin
git fetch upstream
git switch -c sync-upstream origin/main
git merge --no-commit --no-ff upstream/main
git restore --source=origin/main --staged --worktree -- TASKS.md COMPLETED.md .workq/settings.toml
git status
```

The merge might report conflicts in the three files that are your own. The `git restore` line puts yours back and settles them. If `git status` shows conflicts in other files, solve them by hand. Then:

```sh
git commit -m "Bring in upstream main"
python3 -m tests.parallel
git push origin HEAD
gh pr create --repo YOU/workq --base main --fill
```

Merge that pull request with **Create a merge commit**, not squashed, or Git reports the same conflicts again next time. If a sprint is open, run `python3 -m workq sprint sync` afterwards.

## Offer your work to workq

The work has to be on your fork's `main` first, so close and deliver the sprint it was done in. Then start a fresh branch from workq's `main` and bring only the finished work into it. Here that is a folder `contrib/my-part`; name all files and folders that belong to it:

```sh
git fetch origin
git fetch upstream
git switch -c offer-my-part upstream/main
git restore --source=origin/main --staged --worktree -- contrib/my-part
git commit -m "Add my part"
```

If your work changes a file that workq changes too, sync first, as above. Otherwise this would undo workq's changes to that file.

Before you open the pull request, every time:

1. **Rebase on the newest `main`:** `git fetch upstream`, then `git rebase upstream/main`. Nobody else has this branch yet, so a rebase is right here.
2. **Run all tests after the rebase,** not only before: `python3 -m tests.parallel`
3. **Look at what you send:** `git diff --stat upstream/main`. It MUST list only your work, and not `TASKS.md`, `COMPLETED.md`, `.workq/settings.toml` or the section in `AGENTS.md`.
4. **Add a changelog entry** if people who use workq will notice it: [changelog/README.md](../changelog/README.md) has the form.

Then, after the owner of the fork said yes:

```sh
git push origin HEAD
gh pr create --repo scottvr/workq --base main --head YOU:offer-my-part
```

In the description, say what it does and why, what you tested and on which system, what you did not check, and which agent and model wrote it. Keep it to one topic: two small pull requests are read sooner than a large one.

**Once it is open, do not rebase any more.** Answer a review with new commits, so that the reviewer sees what changed. If `main` has moved and there is a conflict, merge `upstream/main` into the branch and run the tests again. workq's maintainer might ask for changes, move it to another branch, or say no. Your fork keeps working either way.
