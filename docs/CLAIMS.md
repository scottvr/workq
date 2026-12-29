# Claims

The exact format and rules for claims, for anyone writing a worker or acting as one by hand. The reasoning is in the [v0 brief](https://github.com/scottvr/workq/blob/main/workq-v0.md).

`TASKS.md` on the default branch says what the project wants and what it has accepted. The `work-queue` branch says who is working on what. It holds one JSON file per task that has ever been claimed, at `.workq/claims/<task>.json`.

## The record

```json
{
  "task": "wq-3f9a1c2e",
  "state": "claimed",
  "heading": ["Parser"],
  "text": "Accept CRLF input. LF and CRLF fixtures should produce identical records.",
  "base": "<full commit SHA of the default branch when claimed>",
  "worker": "alice-laptop",
  "attempt": "at-91be04d7",
  "branch": "workq/wq-3f9a1c2e/at-91be04d7",
  "expires_at": "2026-12-29T18:30:00Z",
  "pr": null,
  "reason": null
}
```

- **task**: `wq-` and 8 random hex digits. Kept for the life of the task. In `TASKS.md` it appears at the end of the task as `<!-- workq:wq-3f9a1c2e -->`.
- **heading**, **text**, **base**: the locator. `heading` is the list of headings above the box, outermost first, leaving out level-1 (`#`) headings. `text` is the task without its box or ID comment, with each run of whitespace, including line breaks, as one space.
- **attempt**: `at-` and 8 random hex digits, new for every claim. The result branch is `workq/<task>/<attempt>`.
- **expires_at**: UTC. The default lease is 60 minutes.
- **pr**: the pull request number once submitted.
- **reason**: why a task was paused or released.

Generate the hex digits with `openssl rand -hex 4`, or `secrets.token_hex(4)` in Python. Never make them up. If a new task ID already has a record, generate another.

| state | meaning | who may take the task |
|---|---|---|
| `claimed` | an attempt is running | nobody until `expires_at`, then see below |
| `submitted` | a PR awaits review | nobody |
| `paused` | an attempt failed or ran out of budget | nobody until the maintainer releases it |
| `released` | the task is free again | anyone |

## Changing a record

Every change is one commit touching one record, pushed to `work-queue` without force. The push is what makes it true.

If the push is rejected, somebody else changed the queue first. Discard your commit, fetch, and decide again from the new state. Never rebase or merge a claim and push it.

Before renewing, submitting, pausing or releasing, fetch and confirm that the record still carries your `attempt`. If it does not, you have lost the task: change nothing and stop work on it. If it does, you may renew even after the lease has expired.

The maintainer may change any record.

## Choosing a task

Read `TASKS.md` from the latest default branch, never from a pull request. Take the first eligible box in document order. Ignore boxes inside code fences and HTML comments.

1. A checked box is finished.
2. Find the box's record by its ID comment. If it has none, find the record whose `heading` and `text` match exactly.
3. No record, or `released`: eligible. Reuse the ID if there is one.
4. `submitted`, `paused`, or `claimed` with time left: not eligible.
5. `claimed` and expired: look for a pull request from any `workq/<task>/` branch. An open one reserves the task. Otherwise it is eligible as a new attempt under the same ID.

Two situations need the maintainer. Report them and do not guess:

- **Two untagged boxes with the same heading and text.** Neither is eligible.
- **A record that has lost its box.** It is `claimed`, `submitted` or `paused`, no box carries its ID or matches its locator, and its pull request has not been merged. Someone probably edited the task. Until that is settled, claim only boxes that have an ID or an existing matching record.

## Finishing

Merging the pull request checks the box and puts the ID in `TASKS.md`. The record can stay as it is. When a pull request is closed without merging, the maintainer sets the record to `released`, or to `paused` if nobody should retry yet.
