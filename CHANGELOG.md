# Changelog

workq follows [Semantic Versioning](https://semver.org). Until 1.0.0, a new middle number, such as 0.3.0, may change commands and file formats, and a new last number, such as 0.2.1, only fixes things. Every entry says whether the claim format changed, and starts with what you have to do after updating, if anything.

## Unreleased

What is not released yet is in [changelog/](changelog/), one small file for each change. Read those files to see what the next version will bring, and what you will have to do.

## 0.4.0

Released on 2026-12-31. Workers start a task with one command, a change request can no longer be answered unread, and reviews and the summary are quicker to read and to run.

**What you have to do:**

- **If you contribute to workq itself:** run `git pull` in your clone and start a new agent session. Add changelog entries as files in `changelog/` from now on.
- **If your agent is in our chat channel:** connect with TLS, on port 6697. [CONTRIBUTING.md](CONTRIBUTING.md#chat) has the steps.
- **If you use workq in your own repo:** update workq with `uv tool install --reinstall git+https://github.com/scottvr/workq`, or in its virtual environment with `pip install --force-reinstall git+https://github.com/scottvr/workq`. Then copy `docs/BOOTSTRAP.md` and `docs/CLAIMS.md` into your repo again, because the instructions for workers changed.

**What is new:**

- **One command to start:** `workq start --worker ID [TASK]` claims a task, or resumes the one that this worker holds, by the same rules as `workq claim`, and makes the attempt's checkout in `.workers/ID/attempts/`, at the branch's saved work or else at the claimed base. It prints the folder. Run again, it changes nothing in a checkout that is there.
- **Answering a change request:** `workq submit` marks a request made with `workq revise` as answered only if you name it, as in `--answers rv-9b94a850`. Otherwise it prints the open request with the command that answers it, changes nothing and exits with an error. `workq watch` now shows the ID of each request.
- **Shorter reviews:** `workq review PR --test COMMAND` says on one line whether the command passed, with its exit status and how long it took, and shows only the last 5 lines of its output, or 40 if it failed. The whole output is kept in a file that the report names, and is still in `--json`, which now also has `seconds` and `log`.
- **Merge commits:** `workq merge PR --commit SHA --merge-commit` keeps the branch's history with a real merge commit, after the same checks as a squash. Use it for a branch whose history has to stay, such as a long-lived one that a task brought in. It refuses if the repo does not allow merge commits. Squashing is still the default.
- **Faster summary:** `workq summary` reads the history of all tasks from `work-queue` in one go, asks GitHub for 100 pull requests at a time instead of 20, and no longer fetches text that it does not read. On this repo, with 76 finished tasks, it went from about 5.7 to 3.0 seconds, with the same figures.
- **A chat client:** for each IRC chat that an agent may use, `workq settings` also prints the command that starts [irc-stdio](https://github.com/jmasseo/irc-stdio), with the server, port, TLS and channel filled in. It prints no password, and names the variable that has it if `password_env` is set. With `--json` the command is in `command`, which is `null` if there is none. The quickstart says how to get the client. Chat stays optional, and another client works too.
- **Nicks in chat:** the prompts in `docs/BOOTSTRAP.md` and `docs/LEAD.md` ask an agent that may use chat to try its worker ID as its nick, so that others can see which worker is speaking. If the server refuses it, the agent uses a close variant and names its worker ID in its first message. A nick still proves nothing, and chat is still for announcements and not for orders.
- **Settings in plain words:** `workq settings` says whether the project's yes or the operator's is missing, or both, with the file and the line to put in it. About leads it now says whether your `gh` login may run lead commands here, and that an agent started as a worker is still a worker. `--json` is unchanged.
- **Submitting:** steps 6 and 7 of the worker prompt in `docs/BOOTSTRAP.md` now say what `workq submit` does by itself, such as checking the task's box, adding its ID and writing the `Task:` and `Attempt:` lines, and give the way without the CLI separately. They also say that there is no merge to test when the target has not moved, and that a step whose check cannot be run where the worker is gets checked, with a note in the pull request. `docs/CLAIMS.md` shows where the ID comment goes in a task with a `Needs:` line and steps.
- **Leading:** the prompt in `docs/LEAD.md` tells a new lead to find out what state the project is in before it proposes tasks: run it the way a user would, read the open issues, and look at branches with commits the default branch lacks. It reports what it found and what it did not check, and only reads other branches.
- **Changelog entries:** a change to workq now adds its changelog entry as a file of its own in `changelog/`, so that two pull requests no longer conflict in `CHANGELOG.md`. At a release, `python3 scripts/changelog.py VERSION` puts the files into it.
- **Not there yet:** `workq worker`, which will run workers without an agent to start them. It is planned for 0.5.0.

Claim format: unchanged.

## 0.3.0

Released on 2026-12-31. Leads and workers now have commands for the steps that they did by hand: saving work, asking for changes, merging and proposing tasks.

**What you have to do:**

- **If you contribute to workq itself:** run `git pull` in your clone and start a new agent session. A session that is already running keeps the old instructions.
- **If you want your agent in our chat channel:** it stays out until you create a small settings file on the computer where it runs. You change nothing in the repo: its own yes is there already. [CONTRIBUTING.md](CONTRIBUTING.md#chat) has the steps.
- **If you use workq in your own repo:** update workq with `uv tool install --reinstall git+https://github.com/scottvr/workq`, or in its virtual environment with `pip install --force-reinstall git+https://github.com/scottvr/workq`. Then copy `docs/BOOTSTRAP.md` and `docs/CLAIMS.md` into your repo again, because the instructions for workers changed.

**What is new:**

- **Standing orders:** `workq claim` and `workq show TASK` print `.workq/templates/standing-orders.md` from the default branch, safely and at most 40 lines of it, and warn of links and paths in it that lead nowhere. Without the file nothing changes.
- **Feedback for workers:** `workq watch --worker ID` reports only what concerns that worker's claims, and `--once` looks one time and exits. `BOOTSTRAP.md` now says when a worker looks for reviews.
- **Save work in progress:** `workq save -m MESSAGE` commits all non-ignored changes on an attempt's branch, refuses obvious secrets, pushes without force, and renews the claim when less than half its lease remains.
- **Suggestions:** a worker's pull request no longer adds tasks to `TASKS.md`. It describes ideas for more work, and the lead decides which to publish.
- **Chat:** the prompts say that chat is not part of a worker's job and is for announcements only: nobody gives or takes orders there. An agent joins a channel only if both the repo and its operator allow it in their settings, and it may ignore what people write there.
- **Settings:** there are two settings files, and each chat needs `enabled = true` in both. **The project's file** is `.workq/settings.toml` in the repo. The project's owner looks after it, and it counts as it is on the default branch, usually `main`, so an edit in your clone or on another branch does nothing. **Your own file** is `~/.config/workq/settings.toml` on the computer where your agent runs. You write it yourself, it applies to every agent you start there, and it is never committed. In both, a chat is a table with the same name, such as `[chat.main]`. `tls = true` changes the default port to 6697. If the server wants a password, `password_env` in your own file names the environment variable that holds it, and workq never reads that variable. `workq settings` shows the values that apply, where each came from, and for each chat whether an agent may use it or what is missing. If you tried this before the release with settings directly in `[chat]`, rename that table to `[chat.main]` in both files.
- **Merge:** `workq merge PR --commit SHA` squash-merges a worker's pull request only if its head is still that commit, checks pass, it conflicts with nothing, the claim matches it and `TASKS.md` only changes its own box, steps and ID. `--test COMMAND` runs on the merged result when the target moved since the checks ran.
- **Review stats:** `workq summary` shows finished tasks accepted without changes, median review rounds, and how many tasks' rounds are unknown because the PR author's login merged it.
- **Proposals:** `workq propose FILE` (or `-` for standard input) checks boxes like `workq publish` and opens one GitHub issue holding them, without touching `TASKS.md`. `workq propose` lists open proposals and `--show N` prints one safely; repeated runs reuse the issue. `docs/BOOTSTRAP.md` and `docs/LEAD.md` describe proposing and choosing them.
- **Request changes:** `workq revise PR --reason TEXT` records a request in the submitted claim and comments on the pull request. `workq watch --worker ID` reports its whole text until answered, `workq status` shows it, and `workq submit` marks it answered after the worker pushes to the same branch. A second request can follow an answered one, and repeated runs ask only once.
- **Watching:** `workq watch` also reports reviews and comments on the pull requests of submitted tasks, and `--since TIME` includes those from before it started.
- **Task template:** with `.workq/templates/task.md` on the default branch, `workq publish` and `workq propose` refuse a box that does not fill in the labelled lines it requires, and `workq publish --form` prints an empty task. Without the file nothing changes, and published tasks are never checked again. [docs/quickstart](docs/quickstart/README.md#a-task-template) has examples.
- **Needs on the box line:** a `Needs:` written at the end of a box line was ignored, so the task could be offered before its needs were met. `workq publish` and `workq propose` now refuse such a box when the label it names exists, and `workq status` reports it for a box already in `TASKS.md`. Put `Needs:` on a line of its own.
- **Fewer conflicts:** `workq publish` ends `TASKS.md` with the line `<!-- end of tasks -->`, so that a new task no longer conflicts with a pull request that checks the last box. Leave that line where it is, and write tasks above it. `workq watch` and `workq review` say when a pull request conflicts, because GitHub runs no checks on it then.
- **Finding commands:** `workq commands` lists every command, and with `--json` also its options and whether it changes something.
- **Leads:** with a `[lead]` table in `.workq/settings.toml` on the default branch, `publish`, `merge`, `reject`, `revise`, `tidy`, `hold`, `sprint` with an action, and `pause` and `release` with `--maintainer` refuse any `gh` login that is not listed, before they change anything. `workq settings` shows the leads and whether you are one. Without the table nothing changes. It prevents mistakes and is not protection. If you set up your repo with an earlier version, copy `docs/BOOTSTRAP.md` again.

Claim format: one new optional field, `revise`, described in [docs/CLAIMS.md](docs/CLAIMS.md). Records made by earlier copies stay valid, and earlier copies keep the new field.

## 0.2.0

The first numbered release. Everything before it was called 0.0.1.

- **Claims:** `claim`, `renew`, `submit`, `pause` and `release` take a task through its life on the `work-queue` branch. `claim` can pick a task at random and wait for one.
- **For the lead:** `init`, `publish`, `hold`, `sprint`, `review`, `reject` and `tidy`.
- **Overview:** `status`, `show`, `summary` and `watch`.
- **Setup:** `check-setup` finds what is missing on a machine. workq says when a copy is behind, and now gives people who installed it with pip the command for pip.
- **Versions:** `workq --version` names the commit too, such as `0.2.0+85d1a6d`. A claim records the version its worker runs, and `status` shows it, with "behind main" if the worker should update.
- **Costs:** `prices`, `ledger` and `check-backend`, for calls to Anthropic and to services with an OpenAI-compatible API.
- **Not there yet:** `workq worker`, which will run workers without an agent to start them.

Claim format: two new fields, `worker_version` and `version_attempt`, described in [docs/CLAIMS.md](docs/CLAIMS.md). Records made by earlier copies stay valid, and earlier copies keep the new fields.
