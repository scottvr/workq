# Working on this repo

- Python 3.11 or later, standard library only. Shell out to `git` and `gh` for repository and
  GitHub operations. Adding a dependency is the maintainer's decision.
- Run the tests from the repo root: `python3 -m unittest discover -s tests -t .`
- Run the CLI from a checkout without installing it: `python3 -m workq --help`
- Tests need no network, credentials, or model calls. Use a local bare repo as the remote, set a
  Git identity inside each test repo, and use the fake backend for anything that would cost money.
- Put library code in `workq/<topic>.py`, a subcommand in `workq/commands/<name>.py`, and tests in
  `tests/test_<topic>.py`. Subcommands are discovered, so `workq/cli.py` needs no edit.
- The protocol is specified in `workq-v0.md`. If the code has to differ from it, change the brief in
  the same PR and say why.
- In `TASKS.md`, leave a blank line between boxes. Two PRs that check touching lines conflict.
