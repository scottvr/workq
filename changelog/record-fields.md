What you have to do: nothing

What is new:

- **Every claim record has every field:** `docs/CLAIMS.md` no longer speaks of records that lack `deadline`, `target`, `worker_version` or `version_attempt`, so that nobody takes it as leave to omit them. Only `revise` is left out, until changes are requested. A worker without workq writes `0.0.0+unknown` as its version.
- **When a task was submitted:** `workq show` now gives the time it was submitted, also if its record changed later, for example because changes were requested. The same goes for `changed_at` in `workq show TASK --json`.

Claim format: unchanged. An incomplete record can still be read.
