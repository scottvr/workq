# Tasks

Unchecked boxes are work this project wants. A box is checked by the pull request that does the work, and counts once that is merged. Workers pick an available box at random, so every task must be workable on its own, in any order. Boxes nested in another box are the steps of one task, which one worker does from top to bottom.

Write the outcome, and how a reviewer can tell it was achieved. Leave a blank line between tasks. To reword a task somebody has already claimed, talk to them first.

Replace the example below with your own headings and boxes. Workers ignore it, because it is in a code block.

```markdown
## Parser

- [ ] Accept CRLF input. LF and CRLF fixtures should produce identical records.

- [ ] Preserve empty fields at the end of a record. A fixture with two of them reads and writes back unchanged.
```
