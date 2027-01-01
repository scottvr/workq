# Claims

The exact format and rules for claims, for anyone writing a worker or acting as one by hand. The reasoning is in the [v0 brief](https://github.com/scottvr/workq/blob/main/workq-v0.md).

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY, in capitals, have the meanings in [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174). A plain instruction, such as "Fetch first" or "Never force-push", is as binding as MUST.

`TASKS.md` on the [target branch](#the-target-branch), which is the default branch unless a sprint is open, says what the project wants and what it has accepted. The `work-queue` branch says who is working on what. It holds one JSON file per task that has ever been claimed, at `.workq/claims/<task>.json`.

## The record

```json
{
  "task": "wq-3f9a1c2e",
  "state": "claimed",
  "heading": ["Parser"],
  "text": "Accept CRLF input. LF and CRLF fixtures should produce identical records.",
  "base": "<full commit SHA of the target branch when claimed>",
  "worker": "alice-laptop",
  "attempt": "at-91be04d7",
  "branch": "workq/wq-3f9a1c2e/at-91be04d7",
  "expires_at": "2026-12-29T18:30:00Z",
  "deadline": "2026-12-29T21:30:00Z",
  "pr": null,
  "reason": null,
  "target": "main",
  "worker_version": "0.2.0+85d1a6d",
  "version_attempt": "at-91be04d7"
}
```

Write it as JSON with two-space indentation, the fields in this order, and a final newline. Every record has all of these fields, with `null` for a `pr` or `reason` that there is none of. Only `revise` and `continues`, described below, are there in some records and not in others.

- **task**: `wq-` and 8 random hex digits. Kept for the life of the task. In `TASKS.md` it appears as `<!-- workq:wq-3f9a1c2e -->`, normally at the end of the task's own text. It counts anywhere in the task outside code and outside its [steps](#tasks-and-steps).
- **heading**, **text**, **base**: the locator. `heading` is the list of headings above the box, outermost first, leaving out level-1 (`#`) headings. `text` is the whole list item, including any indented paragraphs and plain bullets beneath it, without its box or ID comment, with each run of whitespace, including line breaks, as one space. [Steps](#tasks-and-steps) are part of it, each where it stands, with its bullet or number and its box always written `[ ]`, even when it is checked.
- **attempt**: `at-` and 8 random hex digits, new for every claim. The result branch is `workq/<task>/<attempt>`.
- **expires_at**: when the lease runs out unless renewed, in UTC. It shows that the worker is alive. The default lease is 60 minutes. Never later than `deadline`.
- **deadline**: when the attempt can no longer renew, in UTC. It limits a worker that is alive but not finishing. Set once, when the task is claimed, by default 4 hours later.
- **pr**: the pull request number once submitted.
- **reason**: why a task was paused or released.
- **target**: the branch the task was read from, `base` belongs to, and the pull request goes to. Set once, when the task is claimed.
- **worker_version**, **version_attempt**: the output of `workq --version` when a worker changes its own claim, and the attempt that version belongs to. A maintainer changing a record leaves them alone. A worker without workq writes `0.0.0+unknown` and its attempt. A version whose `version_attempt` is a different attempt counts as unknown, as does text that is not a version label. "Behind main" is only as fresh as the last `git fetch` or `git pull` in the clone, because workq's own fetches do not move `origin/main` (or `origin/HEAD`).
- **revise**: the latest request for changes to a submitted attempt, if there is one. It is an object with `id` (`rv-` and 8 random hex digits), `reason`, `requested_at` in UTC, and `answered`, which becomes true when `workq submit --answers ID` names the request. A request arriving while one is pending puts its text below the pending text with a new `id`; asking the same reason again while it is pending changes nothing. Leave it out until changes are requested: its absence is what says that there is no request, so never put in a stand-in. A version of workq that does not know the field keeps it when it changes a record, and fields added inside `revise` by a newer version are kept too.

- **continues**: set when the maintainer [handed the task over](#handing-a-task-over), and kept by every later attempt. It is an object with `attempt` and `worker`, whose work is to be continued, `pr`, its pull request, `reason`, `by`, the maintainer's GitHub login, and `changes`, the text of the request for changes that was open, or `null`. `taken_over` is `true`, and is left out otherwise, when a worker [took the task over](#taking-over-an-unanswered-request), and `by` is then its ID. Leave `continues` out until a task is handed over or taken over.

A record can have fields that are not listed here, written by a newer version. Keep them, after the listed ones, whenever you change the record.

Generate the hex digits with `openssl rand -hex 4`, or `secrets.token_hex(4)` in Python. Never make them up. If a new task ID already has a record, generate another.

| state | meaning | who is allowed to take the task |
|---|---|---|
| `claimed` | an attempt is running | nobody until `expires_at`, then see [Choosing a task](#choosing-a-task) |
| `submitted` | a PR awaits review | nobody |
| `paused` | an attempt failed or ran out of budget | nobody until the maintainer releases it |
| `released` | the task is free again | anyone |

## Tasks and steps

A task is a box with no other box around it. Boxes nested in it are its steps, and one worker does all of them. This is two tasks, and the first has three steps:

```markdown
## Import

- [ ] Support CSV input. `import data.csv` gives the same records as the JSON fixture.
  - [ ] Read the format, with quoted fields and CRLF line endings.
  - [ ] Add the `import` command, using the reader.
  - [ ] Document the command.

- [ ] Speed up startup. `--help` answers in under 100 ms.
```

**What counts as nested.** Nesting is Markdown list nesting, as GitHub displays it.

- A box needs a list marker: `-`, `*`, `+` or a number. Without one, GitHub shows plain text, and it is not a task or a step.
- A box is nested if it is indented at least to where its parent's text starts: two spaces under `- `, three under `1. `. One space makes a sibling. Four or more spaces past that point make it part of the parent's text and not a box. The way to write steps is with `-` and two spaces.
- Headings and plain bullets do not count as parents. A box under a plain bullet is a task, unless there is a box further out. Then it is a step of that one.
- Steps go one level deep. A box nested in a step is not supported, because it is unclear whether it is a part of the step or has to come before it.
- Leave a blank line between tasks, including after the last step of one, because different workers change them. Between steps it is optional, because only one worker does.
- There is no limit on the number of steps.

**How a task with steps is worked on.**

- One claim, attempt, branch and pull request cover the whole task. Only the outer box gets an ID.
- Steps are done from top to bottom. The worker checks a step's box when it is done, commits and pushes, and then starts the next. A step that is already checked is skipped.
- The outer box is checked last, when every step is. `workq submit` refuses before that. A worker that cannot finish pauses the task, as for any other.
- The record's `text` covers the steps, so rewording, adding, removing or reordering them changes the task. Checking one does not. The text of the first task above is ``Support CSV input. `import data.csv` gives the same records as the JSON fixture. - [ ] Read the format, with quoted fields and CRLF line endings. - [ ] Add the `import` command, using the reader. - [ ] Document the command.``
- A worker's pull request changes only its own task in `TASKS.md`: the box, the boxes of its steps, and the ID. It never adds a task. Ideas for more work go in the pull request's description, and the lead decides whether to publish them.

`workq status` shows how many steps are finished on the result branch.

## Tasks that need other tasks

A task can have a name, and can list the tasks it needs:

```markdown
- [ ] (reader) Read the CSV format.

- [ ] (fixtures) Add sample files.

- [ ] Add the import command.
  Needs: reader, fixtures
```

Different workers can do the first two at the same time, unlike steps, which one worker does in order. The third is eligible when both are finished, whoever did them. Until then it waits.

- **A name** is in parentheses at the very start of the task's text, and made of letters, digits and hyphens. Capitals matter. Only a task that others need has to have one. A name that nobody needs has no effect.
- **`Needs:`** starts a line of its own in the task, after any indentation, with a capital N. After it come names or IDs, separated by commas, all on that line. A task can have several such lines, and needs everything on them. It does not count behind the box itself or behind a bullet, or in code or a comment.
- **An ID** such as `wq-3f9a1c2e` works in place of a name. It is the one in the box's comment or, if the box has none yet, in its record.
- **In a task with [steps](#tasks-and-steps)**, only the task itself can have a name. A `Needs:` line in a step counts for the whole task, because one claim covers all of it.
- Both are part of the task's `text`, so changing either changes the task.

`workq submit` puts the ID comment at the end of the last line of the task's own text, never in a step or in code. In a task with a `Needs:` line above its steps, that is the `Needs:` line. The names on it count as before, because the comment is not one of them:

```markdown
- [x] Add the import command.
  Needs: reader, fixtures <!-- workq:wq-3f9a1c2e -->
  - [x] Add the command, using the reader.
  - [x] Document the command.
```

A needed task is **finished** when its box and those of all its steps are checked on the target branch, or it is in [`COMPLETED.md`](#finished-tasks) there. A pull request in review is not enough, because the new attempt starts from the target branch and has to find the work in it. If the pull request is rejected, the task goes on waiting until another one is merged.

A name means the task in `TASKS.md` that has it, finished or not. If none does, it means the latest entry in `COMPLETED.md` that has it. So a name can be used again once the earlier task has moved there.

Needs matter only when a task is claimed. Whoever holds a task keeps it, and MAY renew and submit it, whatever happens to the tasks it needed.

## Tasks that need a newer workq

A task can ask for a minimum version of workq, when it needs a command or a rule that older ones lack:

```markdown
- [ ] Describe the new command in the guide.
  Workq: 0.5.0 or later
```

Without this line, every version MAY take the task. **Versions of workq from before this line existed do not know it and ignore it**, so it holds only for copies that are new enough to read it. What they claim anyway is shown by the warnings below.

- **`Workq:`** starts a line of its own in the task, after any indentation, with a capital W. After it come a version and `or later`, and nothing else but a comment. Like `Needs:`, it does not count behind the box itself or behind a bullet, or in code or a comment. One in a step counts for the whole task. Of several such lines, the highest version counts.
- **Versions are compared as numbers**, part by part: 0.10.0 is later than 0.9.0, and 0.5 is the same as 0.5.0. What follows `+` in the output of `workq --version` does not count, so a clone counts as the version it says even if it has newer commits.
- **An older copy** passes over the task when it picks at random. If the task was named, `workq claim` and `workq start` refuse it, and say which version it needs and how to update.
- **Whoever holds a task keeps it**, and MAY renew and submit it with any version.
- **A line that cannot be read** stops claims of its task until it is fixed, and of no other task. `workq publish` and `workq propose` refuse such a line, and one on the line of a box, where it would be ignored.
- The line is part of the task's `text`, so changing it changes the task.

`workq status` and `workq show` name the minimum. They, `workq review` and `workq merge` warn if the claim's `worker_version` is older, unknown, or left by another attempt. That is only a warning: the result can still be merged.

## Holds

A maintainer can reserve an unclaimed task for a worker without claiming it. `workq hold TASK
--for NAME` holds it for the worker IDs `NAME` and `NAME-` followed by anything, for 24 hours or for
as long as `--minutes` says. While it is held, a random `workq claim` skips it for everyone else
and gives that as the reason, while the worker it is held for gets it before any other task.
Naming the task with `workq claim TASK` also respects the hold. The task can be named for a hold by
its ID, its name in parentheses, or its text, and it need not have an ID yet.

The hold ends when the task is claimed, when its time is up, or with `workq hold TASK --end`.
`workq hold` lists the holds, and `workq status` shows them. Holding a task that is claimed,
finished, or already held is refused.

Holds live in a `holds` field of `.workq/config.json`, not in claim records, so an older copy of
workq can still read the queue, although it does not respect holds. Opening, closing, and ending a
sprint keep them, and closing a sprint does not wait for them. Worker IDs are not checked against
GitHub: a hold is an agreement between workers following these rules, not a lock.

## The target branch

New work comes from one branch, the target. `.workq/config.json` on `work-queue` names it:

```json
{"target": "sprint/first"}
```

- Without that file, the target is the remote's default branch.
- A `target` of `null` offers no work. Claim nothing. `workq sprint close` sets it to `null`, and `workq sprint end` makes the default branch the target again once that sprint has been delivered.
- `closing` names the last sprint once `workq sprint close` has set the target to `null`, so that running it again carries on. It does not affect claiming. While it is set, `workq claim` and `workq sprint close` mention `workq sprint end`. That command refuses while a sprint is open or the last one has not been delivered, and running it again changes nothing.
- `after` is there while the open sprint was started at the head of a delivery that was still open: `{"sprint": "sprint/first", "head": "<commit>"}`. It does not affect claiming. `workq sprint` and `workq sprint sync` use it, and the next change of sprint removes it.
- The file can have other fields, including `holds` (see [Holds](#holds)). Keep them when you change it.
- If the file cannot be read, has no `target`, or names a branch that does not exist, claim nothing and report it.

Read the file from the same commit of `work-queue` as the records. It decides only what can be claimed. An attempt keeps the `target` in its record, so it can still be renewed, submitted, paused or released after the file changes, and its pull request goes to the branch it started from.

## Changing a record

Every change is one commit touching one record, pushed to `work-queue` without force. The push is what makes it true.

If the push is rejected, somebody else changed the queue first. Discard your commit, fetch, and decide again from the new state. Never rebase or merge a claim and push it. When the change was to a task you already hold, deciding again means confirming that you still hold it and then making the change again.

Before renewing, submitting, pausing or releasing, fetch and confirm that the record is still `claimed` and still carries your `attempt`. If not, you have lost the task: change nothing and stop work on it. If it does, you MAY renew even after the lease has expired, but not once the deadline has passed.

Renewing sets `expires_at` to one lease from now or to `deadline`, whichever is earlier, and never changes `deadline`. Once `expires_at` equals `deadline`, there is nothing left to renew. After the deadline the task can be taken over like any other expired claim. Until that happens you still hold it, and MAY submit, pause or release it.

A new attempt on an existing record replaces `heading`, `text`, `base` and `target` with current values and sets a new `deadline`.

The maintainer MAY change any record.

## Choosing a task

A worker holds one task at a time. Before choosing, look for a record that is `claimed` and names your worker ID, on any target and whether or not its lease has expired. If there is one, you still hold that task, perhaps from before a crash. Do not claim another:

- Before its deadline, renew it and carry on with the same attempt. If its result branch already has a pull request, all that is left is to submit it.
- After its deadline, it cannot be renewed. Submit, pause or release it before claiming again.

`workq claim` does this for you: it renews the claim if it can, prints that record, and says that you already held it. If another worker has retaken the task, the record names them, you hold nothing, and you choose as usual. This is why a worker ID MUST be unique: two workers sharing one would be given the same attempt.

`workq claim` applies these rules. Read `TASKS.md` from the latest target branch, never from a pull request. Find every eligible box, then pick one at random, so that workers starting together rarely want the same one. By hand, number the eligible boxes from 1 and run `python3 -c "import secrets; print(secrets.randbelow(COUNT) + 1)"` with their count. Do not choose by preference. If your push is rejected and your task is still free, claim the same one again.

`workq claim TASK` claims one particular task instead of choosing at random. `TASK` can be a task's ID, its name in parentheses, or its whole text. If exactly one unchecked box on the target branch matches it that way, that box is the one, even when another task's text starts with `TASK`. Otherwise `TASK` can also be the start of a task's text, as long as exactly one unchecked box matches; two boxes with the same whole text are still refused. If none matches, several match, or the matching task is not eligible, the command gives the reason, claims nothing else, and exits as it does when nothing is eligible. After a lost race it tries that task again only if it is still free. The same rule chooses the task a worker already holds when it names one; if it holds a different task, the command says which one and changes nothing. A lead can use this with `--worker` to reserve a task for somebody.

When `workq claim` picks at random, it skips a task if this worker ID paused it or was rejected on an earlier attempt at it, and lists that as the reason instead. Another worker can still take it, and this worker can still get it by naming it with `workq claim TASK`, as when the maintainer has changed something and wants it tried again. An earlier attempt that only expired does not count. This is read from the history of the claim record; it stores nothing new.

`workq claim --wait MINUTES`, with or without `TASK`, applies the same rules again every 10 minutes, or as often as `--every MINUTES` says, until it has claimed a task or the time is up. While it waits, it also keeps trying if the remote or GitHub cannot be reached. It stops at once if waiting cannot help: the remote refuses the push, a record cannot be read, the worker holds a different task than `TASK`, or `TASK` needs a newer workq. After Ctrl-C it prints the record if it had just claimed a task, and the worker then holds that task.

Every eligible task can be worked on by itself, in any order. A task that depends on another says so, as described under [Tasks that need other tasks](#tasks-that-need-other-tasks), and is not eligible until that one is finished. A box is any list item GitHub would show with a checkbox. The boxes to choose from are those of tasks, never [steps](#tasks-and-steps). Ignore boxes inside code, HTML comments and block quotes.

1. A checked box is finished.
2. Find the box's record by its ID comment. If the box has no ID comment, find the record whose `heading` and `text` match exactly.
3. No record, or `released`: eligible, unless step 6 or 7 says otherwise. Reuse the ID if there is one.
4. `submitted`, `paused`, or `claimed` with time left: not eligible.
5. `claimed` and expired: look for a pull request from any `workq/<task>/` branch. An open one reserves the task. Otherwise it is eligible as a new attempt under the same ID, unless step 6 or 7 says otherwise.
6. Look for `Needs:` lines in the task. Look up each name or ID on them, in `TASKS.md` and then in `COMPLETED.md`, both from the same commit of the target branch. If any of those tasks is not finished, this one is waiting: not eligible.
7. Look for a [`Workq:` line](#tasks-that-need-a-newer-workq) in the task. If it asks for a later version than your `workq --version`, the task is not eligible for you.

Some situations need the maintainer. Report them and do not guess:

- **Two untagged boxes with the same heading and text.** Neither is eligible.
- **Several records matching one untagged box.** The box is not eligible.
- **Several boxes for one record.** Boxes that carry the same ID are not eligible. Nor is an untagged box whose matching record belongs to a box that carries its ID.
- **A checked box with an unchecked step.** The task is not finished, and cannot be claimed either.
- **A step that carries an ID, or has a claim record of its own.** The task is not eligible. A record is the step's own if its `heading` and `text` match the step as if it were a task, unless its ID is on another box or in `COMPLETED.md`.
- **A box nested in a step.** The task is not eligible.
- **Text in a task that looks like a box but is indented too far to be one.** The task is not eligible, because a step might be missing. This does not apply to fenced code blocks, so put examples in those.
- **A task that needs something unclear.** It needs a name or ID that no task has, or that several boxes in `TASKS.md` share, checked or not, or its `Needs:` line is not a list of names and IDs. The task is not eligible. The boxes that share the name are not affected.
- **A `Workq:` line that cannot be read.** The task is not eligible, for any version.
- **Tasks that need each other in a circle**, or a task that needs itself. None of those in the circle is eligible.
- **A record that cannot be read.** Claim nothing until it is fixed.
- **A record that has lost its box.** It is `claimed`, `submitted` or `paused`, no box on its own target or the current one carries its ID or matches its locator, it is not a step's own record as above, its pull request has not been merged, and its ID is not in [`COMPLETED.md`](#finished-tasks) on the current target (or on the default branch, if the target is `null`). Someone probably edited the task. Until that is settled, claim only boxes that have an ID or an existing matching record.

## Finishing

Merging the pull request checks the box and puts the ID in `TASKS.md`. The record can stay as it is. When a pull request is closed without merging, the maintainer sets the record to `released`, or to `paused` if nobody is to retry yet. The attempt never opens a second one, even if the first was closed before it was recorded.

`workq reject PR --reason WHY` does this for the maintainer: it puts the reason on the pull request, closes it, and releases the task, or pauses it with `--pause`. If the pull request was never recorded, it is recorded first, so that nobody takes an expired claim halfway through. It can be run again after a failure.

`workq submit`, run in the attempt's checkout, does everything from checking the box to recording the pull request. It can be run again after a failure.

A maintainer asks a submitted attempt for changes with `workq revise PR --reason TEXT`. That writes the request into the record's `revise` field, leaves the state `submitted`, and comments on the pull request. It refuses, changing nothing, when no claim record names the pull request, or when the pull request is merged or closed. Running it again after a failure asks only once: a pending request with the same reason keeps its id and is not commented again, and an existing comment is recognized by its `workq-revise` marker. A second request before the first is answered keeps both texts, with the new text below the pending one and a new id. The worker pushes to the same branch and answers with `workq submit TASK --attempt ATTEMPT --answers ID`, which marks the request with that `id` `answered: true`. While a request is pending, `workq submit` without its `id` prints it, changes nothing and exits with an error, and so does one that names an older request. If a newer request replaced the named one during the submit, that newer one stays pending and is printed. `workq submit` does not read a description when the pull request already exists. A second `workq revise` after an answer replaces the field with a new request. `workq watch --worker ID` shows an unanswered request with its whole text in `--once`, and in a running watch once when it starts and once for each new id until answered. `workq status` shows that changes were requested.

### Handing a task over

`workq handover PR --reason WHY` lets another attempt continue a submitted one, whose pull request MUST be open and stays open. The maintainer puts the reason on it and sets the record to `released`, with the reason and `continues`, and with no `revise`. With `--for ID` the same commit [holds](#holds) the task for that worker for 24 hours. It can be run again after a failure. It is not a rejection: a random choice still offers the task to the first worker, and `workq summary` counts the attempt as released.

The worker that claims the task next MUST merge the branch `workq/<task>/<attempt>` named in `continues` into its own, which keeps the commits, and MUST NOT rely on a step's box that was checked there without checking the step. `workq start` does the merge, and leaves a conflict for the worker. If that branch was deleted, it takes the commits from `refs/pull/N/head`, and if those cannot be had either, it says so and the attempt goes on without the earlier work. Its pull request names the earlier one, and `workq submit` closes that one once the new one is open and recorded. Until then the earlier pull request does not reserve the task when the new claim expires. Rejecting the new result removes `continues`. As long as the task is `released` and `continues` names a pull request, whether nobody has claimed it since or somebody gave it up, `workq reject` of that pull request closes it and removes `continues`.

### Taking over an unanswered request

With `takeover_after = HOURS` in a `[takeover]` table of `.workq/settings.toml` on the default branch, a submitted task is on offer once a request for changes to its open pull request has not been answered for that many hours. The time runs from `requested_at`, or from the date of the latest commit on the branch if that is later, so it starts again with each push. It does not run while the pull request waits for a review. Without the setting, nothing is offered.

Another worker takes the task over by writing a new claim over the submitted record, with `continues` as after a handover and `changes` holding the request. Until somebody does, the first worker can still answer. Both change one record, so only one of them succeeds, and the other finds that it does not hold the task. `workq claim TASK` takes a task over. A claim that names no task, and `workq worker`, do so only if the operator's own settings file has `take_over = true` in `[worker]`, which is off by default. The new attempt then goes on as after a handover.

This is a convention and not a wall: whoever can write to the repo can change a record at any time. It keeps workers that follow these rules from waiting for one that is gone, and from taking work that is not.

#### Saying until when a task is not taken over

Some work is best finished by whoever began it. A line in the task keeps it from being offered until a date:

```markdown
- [ ] Rework the parser.
  Takeover: not before 2027-01-20
```

- **`Takeover:`** starts a line of its own in the task, after any indentation, with a capital T. After it come `not before` and a date as `YYYY-MM-DD`, and nothing else but a comment. A date is required, so every such wish ends. Like `Needs:`, it does not count behind the box itself or behind a bullet, or in code or a comment. One in a step counts for the whole task. Of several such lines, the latest date counts.
- **The task is not offered** before the start of that day in UTC. After that the [rules above](#taking-over-an-unanswered-request) apply, and `on_offer_since` is not earlier than that moment. The line does not offer anything by itself.
- **A line that cannot be read** keeps the task from being offered until it is repaired. It does not stop other claims of the task. `workq status` reports it, and `workq publish` and `workq propose` refuse it, as they refuse one on the line of a box, where it would be ignored.
- **A lead can still hand the task over** with `workq handover`.
- The line is part of the task's `text`, so changing it changes the task.

## Finished tasks

Checked boxes move from `TASKS.md` to `COMPLETED.md`, so that workers do not have to read them. `workq sprint close` moves them in the sprint's pull request. In a repo without an open sprint, `workq tidy` opens a pull request that does only that. Nothing else writes `COMPLETED.md`. Workers leave it alone.

A box moves if it is checked, carries an ID, and its record's latest attempt has a merged pull request. Any other checked box stays in `TASKS.md` and is reported, as is one that:

- has an unchecked step
- shares its ID with another box
- has an ID that is already in `COMPLETED.md`
- cannot be removed without changing how another task reads

A task and its steps move together, as one entry. Everything else in `TASKS.md` stays as it was, except that where the blank lines above and below a moved box meet, only the one next to each neighbor is kept. A gap therefore never grows past two blank lines, and one can be left at the start or end of the file.

So a result in review that checks the box above or below still merges cleanly, as long as a blank line separates the boxes. The exception is a box that already had two or more blank lines above it, perhaps because the one before it moved earlier. Git cannot tell which of them stayed, and a result that checks the box below conflicts. Settle that by keeping the moved box out of `TASKS.md`.

The record on `work-queue` stays. The task is finished whether its box is in `TASKS.md` or `COMPLETED.md`.

An entry in `COMPLETED.md` looks like this:

```markdown
## sprint/first

### wq-3f9a1c2e: PR 12, 2026-12-29, alice-laptop

Section: Parser / Files

- [x] Accept CRLF input. LF and CRLF fixtures should produce identical records. <!-- workq:wq-3f9a1c2e -->
```

- The level-2 heading is the target the task was claimed from: a sprint, or the default branch. New entries go at the end of the file, under a new heading unless the last one is the same, so a target can appear more than once.
- The level-3 heading has the task ID, the number of the merged pull request, the UTC date it was merged, and the worker ID. The worker ID is everything after the date's comma, and can contain commas itself.
- `Section:` lists the headings the task was under, as in a record's `heading`, joined by ` / `. It is left out if there were none.
- The box is the whole list item as it was in `TASKS.md`, with every paragraph, its steps and its ID comment, less its own indentation. Read as `TASKS.md` is, it gives the same text and ID.
