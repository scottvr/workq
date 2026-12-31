What you have to do: nothing

What is new:

- **One command to start:** `workq start --worker ID [TASK]` claims a task, or resumes the one that this worker holds, by the same rules as `workq claim`, and makes the attempt's checkout in `.workers/ID/attempts/`, at the branch's saved work or else at the claimed base. It prints the folder. Run again, it changes nothing in a checkout that is there.

Claim format: unchanged.
