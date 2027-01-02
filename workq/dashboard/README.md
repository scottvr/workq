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

You need Claude Code. The dashboard comes with workq, however you installed that.

## Turn it on

```sh
workq dashboard install
```

In a clone of workq, type `python3 -m workq` for `workq`. It shows the `claude` commands that are needed and runs them, so that you have the dashboard in every new session of Claude Code. It replaces the earlier `workq-pane@workq-contrib`. If it fails, run it again.

`workq dashboard` shows whether the dashboard is installed and whether it is the version that came with this workq. It changes nothing.

Claude Code reads the dashboard from the folder of the workq that installed it, and the dashboard runs that workq. So both are updated together, and if you delete or move that workq, run `workq dashboard install` with another one. If you had set yourself how the dashboard runs workq, `install` sets it again.

To try a change in one session without installing it, start Claude Code like this, in the clone of the project whose queue you want to see. This runs the `workq` on your path, unless you have set another:

```sh
claude --plugin-dir PATH/TO/workq/workq/dashboard
```

## Use it

- `/workq` opens the overview.
- `/workq LOOK`, such as `/workq prices`, opens that one.
- Click a name at the top, or one with `›` behind it, to go to another look. `more ›` lists all commands with their actions, such as `sprint open`. A name there with `›` behind it opens a look.
- In that list, `all` shows every command and marks what only the repo's [leads](../../docs/LEAD.md) may use, and `worker` leaves that out. It starts with `all` for a lead, in a repo without a list of leads, and if it cannot find out who you are, and with `worker` for everyone else. Your choice is kept. This only changes what is listed, not who may run what. With a workq that does not say who a command is for, all are shown and there are no such buttons.
- Click a name in the row under the looks, such as `table` in `[board] cards  bars  checklist  table  plain`, to see the same facts in that way. The first is how the look was designed, and `plain` shows every fact. Only those that fit the look are there, and the overview has one design. The main looks start as designed, the others plain. Your choice is kept for each look, also for later sessions.

Only the look on screen runs, at most once a minute, and only while the pane is on screen. Until new facts are there the last ones stay, and the line under the names says how old they are. After you update workq, type `/workq` again to read its list of commands again.

## Turn it off

Close the pane, and nothing runs. To remove it:

```sh
workq dashboard remove
```

`claude plugin disable workq-pane@workq` turns it off and keeps it installed.

## Change it

`hooks/register.tsx` asks `workq commands --json` which looks there are, runs the one on screen with the arguments in `data`, and keeps what it found. `hooks/looks.ts` describes what each look shows, and `hooks/views.tsx` draws it. Only `overview` is a function of its own.

A description names an archetype and says which field is the title, the state, the value and the details. The top of `hooks/looks.ts` explains how to write one. To try another look for a view, change the word in `as`:

| archetype | shows | fits if the look has |
|---|---|---|
| `board` | things grouped by state | a list whose records differ in state |
| `cards` | a title with a line of details | details |
| `bars` | one value compared | a value |
| `checklist` | a mark, a name and a detail | a state or details |
| `table` | a column for each | details |

If a look has several parts, those that an archetype does not fit stay as they are. Keep to these rules, so that it stays one dashboard:

- A view MUST NOT change anything. Show the command for the next step, and let the person run it.
- What needs the person comes first, then what is going on, then the past.
- A state always has the same mark and color, those in `MARKS`. Color MUST NOT be the only difference.
- Marks are plain characters, one cell wide. Do not use emoji.
- One line for each thing, cut to the width of the pane. Details are dim and on a second line.
- Show a task by its name and first sentence, not by its ID.
- Say when there is nothing to show.
- Every field that a design reads is listed in `tests/fields.ts`. Do not write it yourself: if it does not match the descriptions, the dashboard's tests print what it should be. `tests/test_dashboard.py`, which GitHub runs, checks that workq still gives each of them. If it fails for your change of a command, keep the field or change the design with it.
- If a fact is missing, add it to the command's `--json` in workq first. Then everyone has it, not only those who use this dashboard.

Plain is the same code for every look. A look without a description is always drawn that way, and one without `data` as the text it prints, so a new command of workq appears without a change here.

The tests need Claude Code, so GitHub does not run them. They use neither a model nor your queue. Run them after a change, and look at the result in a narrow and in a wide pane:

```sh
claude plugin test workq/dashboard
```

It depends on a feature of Claude Code that might change: plugins that draw with a hooks module. It was written for Claude Code 2.1.358. Only `workq dashboard` needs this folder.
