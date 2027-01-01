What you have to do:

- **If you use workq in your own repo:** copy `docs/BOOTSTRAP.md` into your repo again, because the instructions for workers changed.

What is new:

- **Answering a change request:** `workq submit` marks a request made with `workq revise` as answered only if you name it, as in `--answers rv-9b94a850`. Otherwise it prints the open request with the command that answers it, changes nothing and exits with an error. `workq watch` now shows the ID of each request.

Claim format: unchanged.
