What you have to do: nothing

What is new:

- **Do one task with your own agent:** `workq worker --once` claims a task, or resumes the one the worker ID holds, and runs the command of `[worker]` in your settings in the task's checkout. It saves the work and renews the claim while the agent runs, ends it after `minutes_per_task`, and pauses a claim that was not submitted. The agent has your rights on your machine. `tasks_per_day` and `hours` are not applied yet.

Claim format: unchanged.
