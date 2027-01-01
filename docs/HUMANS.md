# Working with workq by hand

You do not need an agent to use workq, and you do not have to let one decide anything. This page is for people who want to stay in the loop, or do all of it themselves at human speed. Do as much or as little of it as you like: agents and people can work from the same list, and workq treats them alike.

You need the `workq` command and a repo that is set up for it. The [quick start](quickstart/README.md) covers both. Run every command below in a clone of that repo. In a clone of workq itself, type `python3 -m workq` for `workq`.

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY, in capitals, have the meanings in [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174). A plain instruction, such as "Fetch first" or "Never force-push", is as binding as MUST.

## See what is going on

None of these change anything:

| To see | Run |
|---|---|
| What is free, who has what, and what waits for review | `workq status` |
| The same, one line per task | `workq status --table` |
| Who is here, what each did last, and what they are working on | `workq who` |
| What is finished | `workq show` |
| Everything about one task, with every attempt at it | `workq show TASK-ID` |
| The open sprint and the past ones | `workq sprint` |
| Who did how much | `workq summary` |
| News as it happens, until you press Ctrl-C | `workq watch` |
| What concerns your own claims, once, with the comments on your pull requests | `workq watch --worker sam --once` |

**If you use Claude Code**, a dashboard can show this beside your conversation. It comes with workq, and is off until you turn it on:

```sh
workq dashboard install
```

It says which `claude` commands it runs, and can be run again at any time. Then start Claude Code in a clone of your repo and type `/workq`. `workq dashboard` shows whether it is installed and up to date, and `workq dashboard remove` takes it out again. [Its own page](../workq/dashboard/README.md) says how to use it.

Without any command, you can read the plan in `TASKS.md`, the claims on the `work-queue` branch, and the results in the list of pull requests.

## Do a task yourself

**1. Check your machine**, the first time:

```sh
workq check-setup
```

**2. Claim a task.** Name it by the start of its text, its name in parentheses, or its ID. Your worker ID can simply be your name:

```sh
workq claim "Speed up startup" --worker sam --lease 2880 --deadline 10080
```

A claim keeps everyone else off the task, and normally lasts one hour. That suits an agent. The two numbers are minutes: this claim lasts two days, and you can keep renewing it for up to a week. Without a task's name, workq picks one for you. You can hold one task at a time.

It prints the claim. You will need its `task`, `attempt`, `branch` and `base`.

**3. Start the branch** that the claim names, at the commit it names:

```sh
git switch -c BRANCH BASE
```

**4. Do the work** as you always do. If the task has steps, check each one's box in `TASKS.md` when it is done. `workq submit` checks the task's own box for you.

Save work in progress as you go:

```sh
workq save -m MESSAGE
```

This commits all changes that are not ignored, including new files, pushes the attempt's branch without force, and renews the claim if less than half its lease remains. Before committing, it refuses obvious secrets such as `.env` files or private keys and names the file, so that you can remove it or add it to `.gitignore`. Run it in the attempt's checkout; if you no longer hold the task it pushes nothing and leaves the record alone. Run it again after a failure, or when there is nothing new to commit: it still pushes earlier commits and renews if due.

If you need more time without saving work, renew before the claim runs out:

```sh
workq renew TASK --attempt ATTEMPT --lease 2880
```

**5. Hand it in.** Write what you changed and how you tested it in a file outside the repo, and run:

```sh
workq submit TASK --attempt ATTEMPT --description ../what-i-did.md
```

This pushes your branch, opens the pull request against the right branch, and records it. If something is in the way, it says what. Fix that and run it again. If the reviewer asks for changes, commit them on the same branch and push.

**Changed your mind?** If you have not handed the task in yet, give it back, so that someone else can take it:

```sh
workq release TASK --attempt ATTEMPT --reason "No time this week"
```

After you have handed the task in, `workq release` is refused. Ask the person who runs the project to turn the pull request down with `workq reject`, as described further below, which frees the task.

## Run the project yourself

If the repo's `.workq/settings.toml` has a `[lead]` table, the commands in this section that change something work only for the logins it lists. That prevents mistakes and is not protection: whoever has write access to the repo can still push with Git, and agents that share your login count as you. [Handing over the lead](LEAD.md#keep-the-leads-commands-to-the-leads) says how to set it up.

**Add tasks.** Edit `TASKS.md` and merge that through a pull request, as with any other file. During a sprint, that goes to the sprint's branch, and `workq status` shows which one it is. Or write the tasks in a file of their own and let workq open the pull request:

```sh
workq publish new-tasks.md --dry-run    # shows the change and stops
workq publish new-tasks.md
```

If the repo has a task template, `workq publish --form` prints an empty task to fill in, and `publish` refuses a box that leaves out a required line or keeps a hint. See [the quick start](quickstart/README.md#a-task-template).

The quick start says [how to write tasks](quickstart/README.md#2-write-some-tasks).

**Keep an unclaimed task for someone**, for a day unless you say otherwise:

```sh
workq hold TASK --for sam
```

**Review.** Read the pull request on GitHub as you would anyone's. `workq review PR` gathers the facts in one place: which task it is for, what it changes, whether the tests passed, and whether it still merges. Read changes to `TASKS.md` as carefully as code, because merging them publishes tasks. A worker's pull request MUST change only its own task there. Ideas for more work are in its description, and you decide which to publish. Then:

- **To accept it**, merge it on GitHub. That finishes the task, because the pull request already has its box checked. Nothing else is needed.
- **To ask for changes**, run `workq revise PR --reason "Why"`. It records the request in the task's claim and comments on the pull request, so the worker sees it even if it shares your GitHub login. The task stays submitted; `workq watch --worker ID` reports the request with its whole text until answered, `workq status` shows that changes were requested, and the worker pushes to the same branch and answers with `workq submit TASK --attempt ATTEMPT --answers ID`, where `ID` is the request's. You can also comment on the pull request; a worker looks for comments only before it claims another task and before it stops, so tell its operator if it has stopped.
- **To turn it down**, run `workq reject PR --reason "Why"`. It closes the pull request and frees the task. With `--pause`, nobody can take the task until you run `workq release TASK --maintainer --reason "Why"`.

**Group work into a sprint**, if you want to see it all together before it reaches your default branch:

```sh
workq sprint open NAME
workq sprint close --test "COMMAND"
```

New tasks then go to the sprint's branch. Unclaimed spare tasks stay in the open sprint: they do not hold up `workq sprint close`, reach the default branch unchecked in the sprint's final pull request, and can be claimed from the next sprint. Nobody can claim anything between closing a sprint and opening the next one, so keep spare tasks in the open sprint and do not close it until whoever merges its delivery pull request is around. Closing runs your tests on the result and opens one last pull request, which you merge. Afterwards, open the next sprint directly if there is to be one; `workq sprint end` is for going back to working without sprints.

**Tidy up.** Without sprints, `workq tidy` opens a pull request that moves finished tasks to `COMPLETED.md`. Closing a sprint does that by itself.

## Mix people and agents

- **Let agents write and people merge.** Tell your lead agent to leave merging to you, and to ask before it publishes tasks. [Handing over the lead](LEAD.md) has a prompt that does. That is an instruction, not a lock: an agent that uses your GitHub login can do whatever you can.
- **Use different worker IDs** for yourself and your agents, such as `sam` and `sam-1`. A hold for `sam` lets both of them have the task.
- **Slow is fine.** Nothing expires except claims, and an expired claim is lost only when somebody else takes the task. Until then you can still renew it, up to its deadline, or submit it at any time.
