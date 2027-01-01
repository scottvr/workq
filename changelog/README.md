# Unreleased changes

Each change that is not released yet has a file of its own here, so that two pull requests do not conflict. Add one if people who use workq will notice your change. Name it after your task, such as `wq-3f9a1c2e.md`, with these three parts in this order:

```markdown
What you have to do: nothing

What is new:

- **Short name:** what changed, for somebody who uses workq.

Claim format: unchanged.
```

If readers have to do something after updating, replace `nothing` with a list on the lines below, such as `- **If you use workq in your own repo:** copy `docs/BOOTSTRAP.md` again.` If the claim format changed, say how after `Claim format:`.

A [release](../CONTRIBUTING.md#releases) puts them into [CHANGELOG.md](../CHANGELOG.md) and removes them. To see what they make so far, run `python3 scripts/changelog.py VERSION`.
