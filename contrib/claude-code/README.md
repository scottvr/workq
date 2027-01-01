# A workq dashboard for Claude Code

This optional pane shows beside your conversation how the project stands: what waits for you and the command for the next step, who works on what and for how long, how far the sprint is, and what just happened. A view for each other command that can be looked at is one click away. It changes nothing in the queue and makes no model call.

```
[overview] status  who  worker  show  more ›
up to date  [designed] plain

Sprint toward-0.5.7 sprint ›
████████████████████░░░░░░░░░░░░░░░░░░░░ 3 of 6 done
▶ 1 claimed ◆ 2 awaiting review

Waiting for you 1 status ›
✔ (takeover-pin) Let a task say until when nobody…  tests passed
  ❯ workq review 256

At work 1 who ›
▶ lead-1 (dashboard) Turn the pane for Claude Code into a…  5m

Latest show ›
5m      ◆ jmasseo-1 submitted PR 256: (takeover-pin) Let a task…
5m      ▶ lead-1 claimed (dashboard) Turn the pane for Claude…
```

You need Claude Code, and a workq whose `workq commands --json` has `glance` and `data`.

## Turn it on

Cloning this repo does not turn it on. To try it in one session, start Claude Code like this, in the clone of the project whose queue you want to see:

```sh
claude --plugin-dir PATH/TO/workq/contrib/claude-code
```

To have it in every session, install it from a shell, in a clone of workq:

```sh
claude plugin marketplace add ./contrib/claude-code
claude plugin install workq-pane@workq-contrib
```

It runs `workq`, which has to be on your path. If you run workq in another way, say so when you install it, for example with `--config "workq=python3 -m workq"`, which works in a clone of workq.

## Use it

- `/workq` opens the overview.
- `/workq LOOK`, such as `/workq prices`, opens that one.
- Click a name at the top, or one with `›` behind it, to go to another look. `more ›` lists all commands, and those that can be looked at can be clicked.
- Click `designed` and `plain` to switch the look on screen between its design and a plain table of the same facts. The main looks start designed, the others plain. Your choice is kept for each look, also for later sessions.

Only the look on screen runs, at most once a minute, and only while the pane is on screen. Until new facts are there the last ones stay, and the line under the names says how old they are. After you update workq, type `/workq` again to read its list of commands again.

## Turn it off

Close the pane, and nothing runs. To remove it:

```sh
claude plugin uninstall workq-pane@workq-contrib
claude plugin marketplace remove workq-contrib
```

`claude plugin disable workq-pane@workq-contrib` turns it off and keeps it installed.

## Change it

`hooks/register.tsx` asks `workq commands --json` which looks there are, runs the one on screen with the arguments in `data`, and keeps what it found. `hooks/views.tsx` draws the facts, with one function for each look. Keep to these rules, so that it stays one dashboard:

- A view MUST NOT change anything. Show the command for the next step, and let the person run it.
- What needs the person comes first, then what is going on, then the past.
- A state always has the same mark and color, those in `MARKS`. Color MUST NOT be the only difference.
- Marks are plain characters, one cell wide. Do not use emoji.
- One line for each thing, cut to the width of the pane. Details are dim and on a second line.
- Show a task by its name and first sentence, not by its ID.
- Say when there is nothing to show.
- Every field that a design reads is listed in `tests/fields.ts`. The dashboard's tests check that the list is complete, and `tests/test_dashboard.py`, which GitHub runs, checks that workq still gives each of them. If it fails for your change of a command, keep the field or change the design with it.
- If a fact is missing, add it to the command's `--json` in workq first. Then everyone has it, not only those who use this dashboard.

Plain is the same code for every look. A look without a function is always drawn that way, and one without `data` as the text it prints, so a new command of workq appears without a change here.

The tests need Claude Code, so GitHub does not run them. They use neither a model nor your queue. Run them after a change, and look at the result in a narrow and in a wide pane:

```sh
claude plugin test contrib/claude-code
```

It depends on a feature of Claude Code that might change: plugins that draw with a hooks module. It was written for Claude Code 2.1.358. Nothing else in this repo needs this folder.
