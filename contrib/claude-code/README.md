# A workq pane for Claude Code

This optional pane shows the queue beside your conversation. It shows what workq prints, and nothing else: it asks `workq commands --json` which commands it may look at, and runs those. It changes nothing in the queue and makes no model call.

You need Claude Code, and a workq whose `workq commands --json` has `glance`.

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

- `/workq` shows the overview: the few commands that say how the queue stands, each open.
- `/workq --all` adds the other commands that can be looked at, closed.
- Click a heading to open or close it. Your choice is kept, also for later sessions.

Under each heading is the time of the last look and what the command printed, cut to the width of the pane. Only open commands run, one after another, each at most once a minute in a session, and only while the pane is on screen. After you update workq, type `/workq` again to read its list of commands again.

## Turn it off

Close the pane, and nothing runs. To remove it:

```sh
claude plugin uninstall workq-pane@workq-contrib
claude plugin marketplace remove workq-contrib
```

`claude plugin disable workq-pane@workq-contrib` turns it off and keeps it installed.

## If it breaks

It depends on a feature of Claude Code that may change: plugins that draw with a hooks module. It was written for Claude Code 2.1.358. Nothing else in this repo needs this folder, so if a change breaks the pane and nobody repairs it, the folder can go.

Its test needs Claude Code, so GitHub does not run it. It uses neither a model nor your queue:

```sh
claude plugin test contrib/claude-code
```

If the pane lacks something, propose it as output of workq first. Then everyone has it, not only those who use this pane.
