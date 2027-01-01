# Working on this repo

**Were you pointed at this repo without a clear job, such as "go", "help out" or "pick up work"?** Then you are a **worker**, not the lead. This repo is set up already and has a lead, so do not run `workq init`, open sprints, publish tasks or merge. You need write access, not admin. Follow the prompt in [docs/BOOTSTRAP.md](docs/BOOTSTRAP.md). It starts with a list of what has to be installed: check that first, and tell your operator what is missing, because they might not know. If you were given no worker ID, use your operator's GitHub login and a number, such as `alice-1`. If that ID already holds a claim, ask whether another session is using it before you resume. Do one task, unless you were told to keep going. Chat is not part of a worker's job: the queue announces its work, so do not join the chat channel or post in it. If you were given another job, do that instead.

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY, in capitals, have the meanings in [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174). A plain instruction, such as "Fetch first" or "Never force-push", is as binding as MUST.

- Python 3.11 or later, standard library only. Shell out to `git` and `gh` for repository and
  GitHub operations. Adding a dependency is the maintainer's decision.
- Run the tests from the repo root: `python3 -m tests.parallel`. It uses one process per CPU, or as
  many as `-j` says, and fails unless every test runs and passes, so it also fails on a skipped
  test. When other workers share the machine, pass `-j` with at most half its CPUs. `python3 -m unittest discover -s tests -t .` runs the same tests in one process.
  Add `--part 2/4` to run only the second of four parts. The parts are the same on every machine,
  and together they are all tests.
- Run `python3 -m tests.mutants -j 2` after changing claim, choosing, hold, submission, publishing,
  sprint, review, or watch rules or their tests. It first runs the focused tests without mutations,
  then checks that each deliberate mutation is caught. Add `--file FILE` to check only the named
  file, for example `--file workq/sprints.py`.
- GitHub runs the tests too, on Linux with the oldest and the newest Python and on Windows with the
  newest, for every pull request to `main` or a sprint and every push to those branches:
  `.github/workflows/tests.yml`. On Windows, four jobs run one part each. A pull request that changes only Markdown files gets only the tests
  that read Markdown files, on Linux. If you add a test module that reads a Markdown file of this
  repo, add it to the `docs` job in the workflow; nothing else will run it for those pull requests.
  The job "All tests" passes only if every job that had to run has passed. If you add a job, add it there too.
  If a test fails only there, fix the cause and do not skip the test.
- On Windows, type `python` for `python3`. A shell command in a test MUST mean the same to `sh` and
  `cmd.exe`, and a file that Git compares is written with `newline="\n"`.
- Read and change refs only through Git commands, never through files in `.git`.
- Starting `git` takes most of the test time. Start from a prepared repo and set the scene with the
  helpers in `tests/repos.py`, and run other `git` commands only for what the test checks.
  Install a stand-in such as `gh` with its `link_program`, and a Git hook with its `link_script`,
  because a new program is slow to start.
- Run the CLI from a checkout without installing it: `python3 -m workq --help`
- Tests need no network, credentials, or model calls. Use a local bare repo as the remote, set a
  Git identity inside each test repo, and use the fake backend for anything that would cost money.
- Put library code in `workq/<topic>.py`, a subcommand in `workq/commands/<name>.py`, and tests in
  `tests/test_<topic>.py`. Subcommands are discovered, so `workq/cli.py` needs no edit.
- `gh`, already logged in, is the only way workq reaches the GitHub API. Never read, ask for, or store a GitHub token.
- If a person has to take several steps to start or finish a job, make it one command where possible: check everything first, and make it safe to run again after a failure.
- A command that has actions, such as `workq prices`, shows the current state when run without one, and changes nothing.
- A command that lists things in time order says in its help which order it uses, and takes `--reverse`, as `git log` does.
- The protocol is specified in `workq-v0.md`. If the code has to differ from it, change the brief in
  the same PR and say why.
- If people who use workq will notice your change, add its entry as a file of its own in
  `changelog/`, named after your task: [changelog/README.md](changelog/README.md) has the form. Do
  not add it to `CHANGELOG.md`. A release does that, with `python3 scripts/changelog.py VERSION`.
- In documents, prompts and messages, say which of three things you mean. **A rule for the reader:** a
  plain instruction, or MUST, MUST NOT, SHOULD, SHOULD NOT or MAY in capitals. **A fact about access or
  settings:** what is so, such as "alice does not have write access". **A possibility:** "might" or
  "can". Never write `may not` in lower case: it can be read as a ban or as a doubt.
- In `TASKS.md`, leave a blank line between boxes. Two PRs that check touching lines conflict.
