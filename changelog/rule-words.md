What you have to do:

- **If you use workq in your own repo:** copy `docs/BOOTSTRAP.md` and `docs/CLAIMS.md` again, to get the clearer rules.
- **If a script reads what workq prints:** some words have changed, see below. The `--json` output has the same fields, but the messages in it can differ.

What is new:

- **Clear rule words:** the documents and the prompts of `workq worker` now say at the start that MUST, MUST NOT, SHOULD, SHOULD NOT and MAY, in capitals, have the meanings in RFC 2119 and RFC 8174, and that a plain instruction is as binding as MUST. What is only possible says "might" or "can".
- **Clear messages:** workq no longer prints "may not", which can be read as a ban or as a doubt. `workq watch` and `workq propose` say `has write access` and `no write access` for `may write` and `may not write`.

Claim format: unchanged.
