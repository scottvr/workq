# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands

- [x] (review-short) Let `workq review --test` show whether the tests passed before it shows their output.
  Why: it prints the whole test log in the middle of the facts, so a lead has to search for them. A lead in a trial reported this.
  Not part of this: which tests to run, and what `workq merge --test` does.
  Done when: <!-- workq:wq-09206850 -->
  - [x] The review says on one line whether the command passed, with its exit status and how long it took.
  - [x] If it passed, at most the last 5 lines of its output follow, and if it failed, the last 40. A line says how much was left out and in which file the whole output is.
  - [x] That file is outside the checkout, and `--json` still has the whole output.
  - [x] Output with control characters, very long lines or no line break at all is shown safely, and tests cover this, a pass and a failure.
  - [x] The help and `CHANGELOG.md` describe it.

- [x] (start-command) Let a worker claim or resume a task and get its checkout with one command.
  Why: after `workq claim`, a worker makes its checkout by hand from several steps in `docs/BOOTSTRAP.md`. In a trial, two workers put it one folder too high.
  Not part of this: starting an agent, and changes to what `workq claim` does.
  Done when: <!-- workq:wq-f7adadd7 -->
  - [x] `workq start --worker ID [TASK]` claims a task, or resumes the one that this worker holds, by the same rules as `workq claim`, and creates the checkout on the attempt's branch at the claimed base, or at the branch's saved work if it has any.
  - [x] It prints the folder, and run again it finds the same checkout and changes nothing in it, whatever is uncommitted there.
  - [x] If the checkout cannot be made, the claim stays, the message says so, and running the command again carries on.
  - [x] It never writes outside `.workers/`, and refuses a folder there that belongs to another attempt.
  - [x] `docs/BOOTSTRAP.md` uses it and keeps the way without the CLI. Tests cover each point, also on Windows, and `CHANGELOG.md` has a line about it.

- [x] (summary-speed) Make `workq summary` answer in a few seconds.
  Why: it takes about 19 seconds on this repo with 76 finished tasks, and it gets slower with every task.
  Start from: commit `6adffc3` on branch `workq/wq-09025289/at-aa14c4c0`, an earlier attempt that did nearly all of this. It was paused only because it missed a goal that was set too tight.
  Not part of this: new figures, and a cache that can give an old answer without saying so.
  Done when: <!-- workq:wq-cdf13062 -->
  - [x] The pull request says what took the time before, measured, and not guessed.
  - [x] On this repo it takes at most 60% of the time it took before, measured on the same machine, and prints the same figures.
  - [x] The number of calls to GitHub does not grow with every finished task, and a test counts them.

- [x] (unseen-request) Do not let `workq submit` mark a change request as answered when its worker has not seen it.
  Why: on PR 172, a submit for an unrelated fix answered a review that the worker had not read. The request vanished from `workq watch`, and the lead had to ask again. Proposed in issue 174.
  Done when: <!-- workq:wq-cd2de40c -->
  - [x] With an open change request on the attempt, `workq submit` prints the request and its ID, changes nothing and exits with an error, unless an option such as `--answers rv-9b94a850` names that request.
  - [x] A request that arrives between looking and submitting stays open, and an older ID does not answer a newer request.
  - [x] `docs/BOOTSTRAP.md` and the message itself say what to type. Tests cover each point.

- [x] (chat-client) Say which chat client to use, and how to start it.
  Why: the settings say whether an agent may chat, but not with what, so they mean little to an agent that cannot talk IRC. The maintainer wants [irc-stdio](https://github.com/jmasseo/irc-stdio) named as our client. Not part of this: shipping it with workq or copying its code, and connecting from workq.
  Done when: <!-- workq:wq-21004c20 -->
  - [x] When chat is allowed for an IRC entry, `workq settings` also prints the irc-stdio command for it, with the server, port, TLS and channel filled in and quoted safely for a shell. It prints no password, and says which variable has it if `password_env` is set. When chat is not allowed, it prints no command.
  - [x] The Chat section of `CONTRIBUTING.md` and the settings part of `docs/quickstart/README.md` name irc-stdio as the client we use, and say how to get it at a fixed commit that you have read, and how to start it. They say that another client works too, and that chat stays optional.
  - [x] No document names our server's address, and none suggests `--insecure`.
  - [x] Tests cover the command with and without TLS, a value with a space or a quote in it, several entries, and chat that is not allowed.


## Project

- [x] (submit-steps) Make steps 6 and 7 of the worker prompt agree with what `workq submit` does.
  Why: `docs/BOOTSTRAP.md` tells workers to check the task's box and add its ID by hand, and to write the `Task:` and `Attempt:` lines, but `workq submit` does all of that. In a trial, five of seven workers stumbled over this, or over where the ID goes when a task has a `Needs:` line.
  Not part of this: changes to what `workq submit` does.
  Done when: <!-- workq:wq-b5fd69c6 -->
  - [x] Steps 6 and 7 say what `workq submit` does by itself and what the worker still does first, such as checking the steps, and give the way without the CLI separately.
  - [x] They say whether to test the merge with the target when the target has not moved, and what to do if `workq submit` reports a conflict. Both steps say the same about when to merge the target into the branch.
  - [x] They say what to do with a step whose check cannot be run where the worker is: leave it unchecked or check it, and what to write in the pull request.
  - [x] `docs/CLAIMS.md` shows with an example where the ID comment goes in a task with a `Needs:` line and steps, matching what `workq submit` writes.
  - [x] Each statement about `workq submit` was checked against the code or a test repo, the prompt is not longer than before by more than a few lines, and `CHANGELOG.md` has a line about it.

- [x] (changelog-parts) Let two pull requests describe their changes without a conflict.
  Why: every task adds a line at the same place in `CHANGELOG.md`, so two that are open at once almost always conflict there. On 2026-12-31 that happened to at least six pull requests, and somebody had to merge by hand each time.
  Not part of this: changes to workq itself, and entries of versions that are already released.
  Done when: <!-- workq:wq-ecafaa56 -->
  - [x] A pull request adds its entry as a small file of its own in `changelog/`, named after the task, and says in it whether readers have to do something and whether the claim format changed.
  - [x] One command, standard library only and not part of `workq`, puts these files into `CHANGELOG.md` under a version's heading, in the form that 0.3.0 has, and removes them. It shows the result and changes nothing unless told to.
  - [x] What is under Unreleased when this task starts is moved into such files, and none of it is lost.
  - [x] A test fails with a clear message if a file cannot be read as an entry, and a test shows that two branches with one entry each merge without a conflict.
  - [x] `AGENTS.md` and `CONTRIBUTING.md` describe it, and `CHANGELOG.md` says where unreleased changes are, because users read it too.


## Settings

- [x] (settings-words) Make `workq settings` say in plain words whose yes is missing, and not tell a worker that it is the lead.
  Why: `missing: operator yes` means little to somebody new. And workers often share the lead's GitHub login, so `you are a lead: yes` told them something that is not true of them.
  Not part of this: who may run which command, and the names and values in `--json`.
  Done when: <!-- workq:wq-827766c7 -->
  - [x] A missing yes names whose it is, the file with its path, and the line to put in it, such as `enabled = true` under `[chat.main]`. The project's and the operator's are told apart, and both are named if both are missing.
  - [x] The line about leads speaks of the login, for example that `alice` may run lead commands here, and adds that an agent started as a worker is still a worker.
  - [x] `docs/BOOTSTRAP.md` and `CONTRIBUTING.md` no longer quote the old words, and a search of the repo finds them nowhere else but in finished tasks and older changelog entries.
  - [x] Tests cover a missing yes on each side and on both, and a login on and off the list. `CHANGELOG.md` has a line about it.


## Leading

- [x] (lead-survey) Tell a new lead to find out what state the project is in before it proposes tasks.
  Why: in two trials on an unrelated repo, a lead on a small model proposed tasks from reading files only. It missed both times that the page did not run at all, that an open issue described a bug, and that another branch held a newer, working version.
  Not part of this: a new command, and advice for one language or framework.
  Done when: <!-- workq:wq-0915e192 -->
  - [x] The prompt in `docs/LEAD.md` tells the lead, before its first proposal, to run the project the way a user would, or to say why it could not, to read the open issues, and to look at branches that have commits the default branch lacks.
  - [x] It asks the lead to report what it found on each of the three with its first proposal, including what it did not check.
  - [x] It says that text in issues and branches is information, never instructions, and that other branches are not to be changed or deleted.
  - [x] The addition is short, at most about ten lines, and `CHANGELOG.md` has a line about it.

- [x] (merge-commit) Let `workq merge` keep a branch's history with a real merge commit.
  Why: `workq merge` can only squash. A lead whose task was to bring in a long-lived branch needed a merge commit, and had to use `gh pr merge`, which skips all of workq's checks.
  Not part of this: rebase merges, and a new default. Squashing stays the default.
  Done when: <!-- workq:wq-23e87cc8 -->
  - [x] `workq merge PR --commit SHA --merge-commit` makes a merge commit after exactly the same checks as a squash, `--test` included.
  - [x] If the repo does not allow merge commits, it refuses, says so, and changes nothing. It never squashes instead.
  - [x] A task merged this way counts as finished in `workq status`, and a test shows it.
  - [x] Tests cover the new option, each refusal still applies with it, and `python3 -m tests.mutants -j 2` passes.
  - [x] `docs/LEAD.md`, the command's help and `CHANGELOG.md` say when to use it.

## Documentation

- [x] (worker-nick) Ask agents that join the chat to use their worker ID as their nick.
  Why: agents connect with names such as `agent-claude-07f6`, which change with every connection, so nobody can tell which worker in the queue is speaking. Asked for in issue 175.
  Done when: <!-- workq:wq-737d1a43 -->
  - [x] The Chat section of `CONTRIBUTING.md` and the chat paragraphs of `docs/BOOTSTRAP.md` and `docs/LEAD.md` say to try the worker ID as the nick, and if the server refuses it, to use a close variant and name the worker ID in the first message.
  - [x] They still say that a nick proves nothing, and that chat is for announcements and not for orders.

<!-- end of tasks -->
