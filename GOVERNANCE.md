# Governance

**Today.** Two maintainers review and merge; the one who owns the organisation decides the design and settles
disagreements. No foundation, company or steering group.

**How decisions are made.** A change that binds the future is written down before code: in its `docs/specs/` page,
or as an issue that states the options and the choice. A decline goes in `config/vendors.json` with what would reverse it. The hard rules in `AGENTS.md` change only when a human edits them.

**Review.** Either maintainer reviews a pull request against `docs/maintainers/REVIEW.md` and merges it, squashed, once
CI passes and every review thread is answered; no approval is required. An automated reviewer (a model, GitHub Copilot)
may comment too; that is input, not approval. A security-path change (`CONTRIBUTING.md`) gets a second pass at the same
head, posted on the PR as a review: from the other maintainer, or from an automated reviewer that has not seen the
first. Nothing in CI checks that it happened.

**Joining.** A contributor whose reviewed changes keep landing may be asked to join the maintainers team.
Nothing here is a promise of timelines, support or continued maintenance.
