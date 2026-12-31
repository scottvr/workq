What you have to do:

- **If you use workq in your own repo:** copy `docs/BOOTSTRAP.md` and `docs/CLAIMS.md` into your repo again, because the instructions for workers changed.

What is new:

- **Submitting:** steps 6 and 7 of the worker prompt in `docs/BOOTSTRAP.md` now say what `workq submit` does by itself, such as checking the task's box, adding its ID and writing the `Task:` and `Attempt:` lines, and give the way without the CLI separately. They also say that there is no merge to test when the target has not moved, and that a step whose check cannot be run where the worker is gets checked, with a note in the pull request. `docs/CLAIMS.md` shows where the ID comment goes in a task with a `Needs:` line and steps.

Claim format: unchanged.
