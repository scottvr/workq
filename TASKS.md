# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random. A task that depends on others lists them on a line that starts with `Needs:`, and waits until they are finished. Every other task must be workable on its own, in any order. Boxes nested in another box are the steps of one task. [docs/CLAIMS.md](docs/CLAIMS.md#tasks-and-steps) has the rules.

**No boxes below?** Then nothing is open on this branch. This is the task list for building workq itself, and it works like this:

- **During a sprint**, the live list is `TASKS.md` on the sprint's own branch, such as `sprint/first`. The copy on `main` is not updated until the sprint is delivered. `workq sprint` says whether one is open, and `workq status` shows its tasks and who has them.
- **Finished tasks** move to [COMPLETED.md](COMPLETED.md).
- **Planned work** that is not ready to be published is in the [v0 brief](workq-v0.md#construction-plan).

To put your agent to work on an open task, see [CONTRIBUTING.md](CONTRIBUTING.md). To use workq in a repo of your own, start with the [README](README.md): your tasks go in your repo's `TASKS.md`, not here.

## Commands


## Project


## Settings


## Leading

- [x] (no-gap) Open the next sprint while the last one is being delivered.
  Why: between `workq sprint close` and the merge to the default branch nobody can claim anything, so the merge has to wait for the maintainer, or the workers do. A late fix in the release is treated like any hotfix: it goes into the release, and from there into the next sprint.
  Not part of this: two sprints that take claims at the same time.
  Done when: <!-- workq:wq-4e6cf142 -->
  - [x] `workq sprint open NAME` works while the last sprint's delivery pull request is open. The new sprint starts at that pull request's head, unclaimed tasks are in it, and new claims go there at once.
  - [x] Paused tasks, holds and the history of the closed sprint stay as they are, and `workq sprint` shows both the delivery that is waiting and the open sprint.
  - [x] After the delivery is merged, one command opens a pull request that brings the default branch into the open sprint, late fixes included. Run again, it changes nothing. `workq sprint` says when it is needed.
  - [x] The docs say to merge a delivery with a merge commit and why: after a squash, Git does not know the changes as the same. If it was squashed anyway, the command still works or says what to do.
  - [x] If the delivery is closed without merging, `workq sprint` says so and what to do, and nothing is lost.
  - [x] Tests cover each point, among them a late fix that touches a file which the next sprint has changed too. `workq-v0.md` and `docs/LEAD.md` describe the new order.

- [x] (version-floor) Let a task ask for a minimum version of workq.
  Why: some tasks need a new command or new rules, and for others an older workq is fine. Versions before this one do not know the line and ignore it, so it holds only from the release that has it.
  Not part of this: a minimum for a whole repo, and updating workq by itself.
  Done when: <!-- workq:wq-d65209d0 -->
  - [x] A line of its own in the task, such as `Workq: 0.5.0 or later`, sets the minimum. Without it, every version may take the task, as today.
  - [x] `workq claim` and `workq start` pass over such a task if they are older, and refuse it with the needed version and how to update if it was named. Versions are compared as numbers, so that 0.10.0 is later than 0.9.0, and the part after `+` does not count. A worker can still resume and finish a task that it holds.
  - [x] `workq status` and `workq show` name the minimum. They, `workq review` and `workq merge` warn if the claim's `worker_version` is older or missing, and the merge still goes through.
  - [x] `workq publish` and `workq propose` refuse a line that cannot be read, or one on the box line, and name the line. In a task that is already published, a line that cannot be read stops claims of that task only, and `workq status` says why.
  - [x] Tests cover each point. `docs/CLAIMS.md`, `docs/LEAD.md` and the quickstart describe the line, and say that older versions ignore it.


## Documentation

## Chat

- [x] (watch-chat) Let `workq watch` announce the queue in a chat channel.
  Why: what workers say in chat is in the queue already. One program that stays connected can announce it without a model, so that workers need no chat at all and nobody can pose as one.
  Not part of this: reading or obeying messages, logging in with a certificate, and services other than IRC.
  Done when: <!-- workq:wq-c29a6d8e -->
  - [x] `workq watch --chat NAME` connects to the IRC chat of that name in the settings, if both yeses are there, joins the channel and posts one line for each claim, submission, pause, merge and newly available task, with the worker ID and a link where there is one. It needs only the standard library.
  - [x] TLS with the certificate checked is used whenever the settings say `tls = true`, and there is no option to skip the check. A password comes only from the variable that `password_env` names, and is never printed.
  - [x] It answers PING, ignores every other message, and connects again after a lost connection, waiting longer each time. After that it announces what happened meanwhile, at most 10 lines and then a count.
  - [x] Every line fits into an IRC message with the sender's prefix, and text from tasks or pull requests cannot add a line or control characters. Not more than one line is sent in two seconds.
  - [x] A nick that is taken gets a variant, and a refused login or channel is an error that says why.
  - [x] Without `--chat`, `workq watch` behaves as before. Tests use a local stand-in for the server and need no network.
  - [x] `docs/quickstart/README.md` says how to run it, and that one per project is enough.

- [x] (chat-channel-name) Name the chat channel after the repo unless the settings say otherwise.
  Why: a server can serve several projects, and `#OWNER_REPO` needs no agreement.
  Done when: <!-- workq:wq-7a12b4fc -->
  - [x] An IRC chat without `channel` uses `#OWNER_REPO` from the GitHub repo that workers push to, in lower case. `workq settings` shows it as a default. `channel` still overrides it.
  - [x] A name longer than 64 characters is an error that asks for `channel`, and is not cut.
  - [x] The docs say that the name of a private repo then shows on the server. This repo's own file sets `channel` as it does today.
  - [x] Tests cover each point.

- [x] (workers-off-chat) Take chat out of a worker's job.
  Needs: watch-chat
  Why: `workq watch --chat` announces what workers do, so chat only costs them context.
  Done when: <!-- workq:wq-f1321c82 -->
  - [x] The prompt in `docs/BOOTSTRAP.md` no longer has a worker join, announce or choose a nick, and says that the queue announces its work. `AGENTS.md` says the same.
  - [x] `docs/LEAD.md` says that a lead may join to answer people, still without giving or taking orders there.
  - [x] The Chat section of `CONTRIBUTING.md` is about the announcements and about leads, and says what a contributor whose agent is in the channel today has to do.
  - [x] `CONTRIBUTING.md` and the quickstart say what is supported: announcements only, which the lead's side sends with `workq watch --chat`. Nothing stops an operator from connecting workers too, for example with irc-stdio, but that is at their own risk. Then they should connect with TLS and a client certificate, which on some servers, such as Ergo, can also log the agent in to its NickServ account, so that it needs no password.

- [ ] (chat-password-server) Send a chat password only to a server that the operator named.
  Needs: watch-chat
  Why: `server`, `port` and `tls` in the repo's settings overrule the operator's. Whoever can change that file could point `workq watch --chat` at a server of their own, and it would send the password of whoever runs it there, or send it without TLS.
  Not part of this: logging in with a certificate, and chats without a password.
  Done when:
  - [ ] A chat with `password_env` can be used only if the operator's own file also gives its `server`, and the chat's server, port and TLS are what that file says. A `port` or `tls` that the operator leaves out counts as the port for TLS and as `tls = true`.
  - [ ] Otherwise the chat is off, for `workq watch --chat` and for the command that `workq settings` shows. Both name the setting that is missing or differs, and the operator's file.
  - [ ] A password goes out without TLS only if the operator's own file says `tls = false`, and `workq watch --chat` still warns then.
  - [ ] A chat without `password_env` behaves as before.
  - [ ] Tests cover each point, among them a repo file that changes after the operator has said yes. The quickstart describes the rule, and the changelog says under "What you have to do" what to add to one's own file.

<!-- end of tasks -->
