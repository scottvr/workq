# Working on this repo

- Python 3.11 or later, standard library only. Shell out to `git` and `gh` for repository and
  GitHub operations. Adding a dependency is the maintainer's decision.
- Run the tests from the repo root: `python3 -m tests.parallel`. It uses one process per CPU, or as
  many as `-j` says, and fails unless every test runs and passes, so it also fails on a skipped
  test. When other workers share the machine, pass `-j` with at most half its CPUs. `python3 -m unittest discover -s tests -t .` runs the same tests in one process.
- Starting `git` takes most of the test time. Start from a prepared repo and set the scene with the
  helpers in `tests/repos.py`, and run other `git` commands only for what the test checks.
  Install a stand-in such as `gh` with its `link_script`, because a new program is slow to start.
- Run the CLI from a checkout without installing it: `python3 -m workq --help`
- Tests need no network, credentials, or model calls. Use a local bare repo as the remote, set a
  Git identity inside each test repo, and use the fake backend for anything that would cost money.
- Put library code in `workq/<topic>.py`, a subcommand in `workq/commands/<name>.py`, and tests in
  `tests/test_<topic>.py`. Subcommands are discovered, so `workq/cli.py` needs no edit.
- `gh`, already logged in, is the only way workq reaches the GitHub API. Never read, ask for, or store a GitHub token.
- If a person must take several steps to start or finish a job, make it one command where possible: check everything first, and make it safe to run again after a failure.
- A command that has actions, such as `workq prices`, shows the current state when run without one, and changes nothing.
- A command that lists things in time order says in its help which order it uses, and takes `--reverse`, as `git log` does.
- The protocol is specified in `workq-v0.md`. If the code has to differ from it, change the brief in
  the same PR and say why.
- In `TASKS.md`, leave a blank line between boxes. Two PRs that check touching lines conflict.
