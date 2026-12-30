# Changelog

workq follows [Semantic Versioning](https://semver.org). Until 1.0.0, a new middle number, such as 0.3.0, may change commands and file formats, and a new last number, such as 0.2.1, only fixes things. Every entry says whether the claim format changed.

## 0.2.0

The first numbered release. Everything before it was called 0.0.1.

- **Claims:** `claim`, `renew`, `submit`, `pause` and `release` take a task through its life on the `work-queue` branch. `claim` can pick a task at random and wait for one.
- **For the lead:** `init`, `publish`, `hold`, `sprint`, `review`, `reject` and `tidy`.
- **Overview:** `status`, `show`, `summary` and `watch`.
- **Setup:** `check-setup` finds what is missing on a machine. workq says when a copy is behind, and now gives people who installed it with pip the command for pip.
- **Costs:** `prices`, `ledger` and `check-backend`, for calls to Anthropic and to services with an OpenAI-compatible API.
- **Not there yet:** `workq worker`, which will run workers without an agent to start them.

Claim format: as described in [docs/CLAIMS.md](docs/CLAIMS.md). Records made by earlier copies stay valid.
