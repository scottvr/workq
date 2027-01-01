# The release exercise, step by step

Two people run `workq worker` on two machines, one of them with Windows, and check that the queue recovers when a worker dies. [The brief](../workq-v0.md#release-exercise) says what has to happen. This says who types what, and what you should then see. Where you see something else, write it down with the time: that is what the exercise is for.

The two are **Alice**, who also owns the repo and leads, and **Bob**. Either can be the one on Windows.

**It takes about two hours.** Most of one hour is a single wait in [step 5](#5-another-worker-takes-the-task-over), for the claim of a dead worker to run out. No option shortens that for `workq worker`. Each of you runs an agent on four small tasks at most, which costs whatever your provider charges for that.

Commands are the same in `sh` and PowerShell unless two are given. On Windows, type `python` for `python3`.

## 1. Set up

**Both:** install the version of workq that is being released, and log in `gh` and your agent, as the [quick start](quickstart/README.md#install-workq) and [its section on `workq worker`](quickstart/README.md#with-workq-worker) say. On Windows the agent also needs Git Bash or another shell that the quick start names.

```sh
workq --version
```

You should both see the same version.

**Alice:** make the repo, set it up and let Bob in.

```sh
gh repo create workq-exercise --private --add-readme --clone
cd workq-exercise
workq init
git pull
gh api -X PUT repos/ALICE/workq-exercise/collaborators/BOB
```

Put your GitHub logins in place of `ALICE` and `BOB`. `workq init` lists what it will do, and asks before it does it. It ends with `This repo is set up`. On a free plan GitHub might refuse to protect a private repo; it says so, and you can go on.

**Bob:** accept the invitation at `https://github.com/ALICE/workq-exercise/invitations`, then:

```sh
gh repo clone ALICE/workq-exercise
cd workq-exercise
workq check-setup
```

Every line should begin with `ok`.

**Both:** write `~/.config/workq/settings.toml`. On Windows it is the file `settings.toml` in the folder `.config\workq` of your user folder. Take `command` from the quick start, which also says what its options refuse, and set these limits:

```toml
[worker]
command = ["claude", "-p"]   # with the options that the quick start gives for your agent
tasks_per_day = 10
save_every = 1
```

Then check, each on your own machine:

```sh
workq worker --status
```

You should see `runs today: 0 of 10`, `running now: nothing`, `workers up: none` and `next run: may start now`. If you have used `workq worker` today, the first count is higher, since it counts every repo on your computer.

## 2. Compete for one task

**Alice:** publish one task.

```sh
echo "- [ ] Add greet.py, which prints hello." | workq publish --section Exercise --merge -
```

**Both, at the same moment:** count down, and run your own line.

```sh
workq worker --once --worker alice-1
```

```sh
workq worker --once --worker bob-1
```

**One of you** sees a line that names a directory the agent works in, and later `submitted as PR` with a number. Call it **pull request A**.

**The other** sees `nothing to claim`, with the reason that the task is claimed by the first one, or already submitted, and the command ends with status 3. If you started close enough together, `lost a race` comes before it. Both of you never get the task.

## 3. Stop a worker in the middle of a task

**Alice:** publish a task that takes a while.

```sh
echo "- [ ] Add notes.md with one line about this repo. Then run a command that waits for five minutes, and add a second line." | workq publish --section Exercise --merge -
```

**Alice:** start a worker, and leave it running.

```sh
workq worker --once --worker alice-1
```

**Alice, in a second terminal,** after two or three minutes:

```sh
workq worker --status
```

You should see the run under `running now`, and under `workers up` that `alice-1` runs an agent on the task. Write down the task ID, which starts with `wq-`. Then:

```sh
workq status
```

Under the task it says `result branch last changed`, which shows that work was saved.

**Alice:** now kill the worker and its agent, so that neither can say goodbye. Closing the terminal or pressing Ctrl-C is not the same: workq then stops the agent and pauses the claim.

On macOS and Linux the agent runs on when only the worker is killed, so kill both. The second line ends every program whose command contains `claude -p`, so close your other ones first, or restart the computer instead:

```sh
pkill -9 -f "worker --once --worker alice-1"
pkill -9 -f "claude -p"
```

On Windows the agent ends with the worker:

```powershell
Get-CimInstance Win32_Process | Where-Object CommandLine -like "*worker --once --worker alice-1*" | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

Then:

```sh
workq worker --status
workq status
```

`--status` should show `running now: nothing` and `workers up: none`, while the run still counts under `runs today`. `workq status` still shows the task as `claimed` by `alice-1`, with a `lease` that has less than an hour left. Write down the time at which it ends, and the attempt ID, which starts with `at-`.

**Alice:** start nothing until step 6. A worker that is started again with the same ID takes the task up again, even after the claim has run out, as long as nobody else has taken it.

## 4. While you wait: a limit, one merge and one rejection

**Alice:** publish one more small task.

```sh
echo "- [ ] Add bye.py, which prints bye." | workq publish --section Exercise --merge -
```

**Bob:**

```sh
workq worker --once --worker bob-1
```

It takes `bye.py`, not the task that Alice's dead worker holds, and submits **pull request C**.

**Bob:** now reach your limit. Run `workq worker --status`, set `tasks_per_day` to the number of runs today, and run:

```sh
workq worker --once --worker bob-1
```

You should see that `tasks_per_day` is reached, and when the next run may start. No task is claimed. Then set `tasks_per_day` back to 10.

**Alice:** merge A. In place of `A` put its number, and in place of `SHA` what the first command prints.

```sh
gh pr view A --json headRefOid --jq .headRefOid
workq review A
workq merge A --commit SHA
```

It ends with a line that begins `Merged PR`.

**Alice:** reject C, and pause its task, so that nobody takes it again.

```sh
workq reject C --pause --reason "The release exercise rejects one result."
```

It prints the task's record with `"state": "paused"`, and pull request C is closed on GitHub.

## 5. Another worker takes the task over

**Both:** wait until the time that you wrote down in step 3 has passed.

**Bob:**

```sh
workq status
```

The task is now `available`, because `the claim by alice-1 has expired`.

```sh
workq worker --once --worker bob-1
```

Bob's worker takes the task, with a new attempt ID, and submits **pull request B**. It does not start from Alice's unfinished work.

## 6. The first one comes back

**Alice:**

```sh
workq worker --once --worker alice-1
```

It says `nothing to claim`, because Bob's result is submitted, and does not touch it. Then try to act for the old attempt. Put the task ID and the old attempt ID in place of `TASK` and `OLD`:

```sh
workq renew TASK --attempt OLD
```

It is refused, with a message that says the task belongs to Bob's attempt, and nothing changes.

**Alice:** merge B, with the three commands from step 4.

## 7. Compare

**Both:** `git pull` first. Then check each of these against what you wrote down.

- **Boxes.** `TASKS.md` on the default branch: the boxes for `greet.py` and `notes.md` are checked, and the one for `bye.py` is not.
- **Pull requests.** `gh pr list --state all`: A and B are merged, C is closed and not merged, and the pull requests that published tasks are merged. There is no other one for `notes.md`.
- **Claims.** `workq status` shows `bye.py` paused and nothing claimed. `workq show TASK` for the `notes.md` task shows two attempts: Alice's, which was replaced, and Bob's, which was merged. Alice's branch is still there, with what was saved.
- **Each machine.** `workq worker --status`: the runs of today are the ones you started there, with their task and worker, nothing runs, and no worker is up.

Then write down how long it took, every time one of you had to step in where workq should have carried on, and anything that you saw and this page did not say. [DOGFOOD.md](DOGFOOD.md) is where such interruptions are kept.

When you are done, delete the repo on GitHub, and remove your two clones.
