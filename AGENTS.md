# OpenAssist — the rules in force

A self-hosted assistant; `STATUS.md` says what is built. This file is for any coding agent working on this repository
for a contributor; `CONTRIBUTING.md` is the same rules for the person. **"Owner" means the person running their own
instance**, never the maintainer.

**`docs/how-it-works.md` is the design in force** (the shape, the walls; the decisions are `docs/decisions.md`).
Read it and your issue before anything outside your brief. Before touching the wire (`frontend/src/contract/wire.ts`,
a route a UI calls), read "The contract" in `docs/specs/6-interface.md`.

## How a change goes

1. **Branch** `<kind>/<issue>-<slug>` (`fix`, `feat`, `chore`, `docs`) from `master`, in your fork or a worktree.
2. **Tests first:** write the failing test, then build until it passes. **A key belongs in
   `config/policy.json` only if the owner would change it and code enforces it;** internal tuning is a named constant.
3. **Run `make check`** once at the tip, on a clean tree; use `make test FOCUS=<paths>` while working. CI adds the full
   journey when compose, a Dockerfile, `deploy/journey.py`, the wire or a lockfile moved; `make journey` runs it locally.
4. **Open a PR** against `master` with `Closes #<issue>` (`Part of #<issue>` if part stays undone), the commands you
   ran with the tail of their output, and what you did not run. Name the tool that wrote it. **One issue per PR;** a
   security-path change (`.github/CODEOWNERS`) never rides in a batch.
5. **CI is the gate.** The `check` job (`check-fork` for a fork) must pass.
6. **Answer every review comment**, bots' included, with one line (`Fixed in <sha>`, or why declined) and resolve the thread. The
   rubric is [`docs/maintainers/REVIEW.md`](docs/maintainers/REVIEW.md).
7. **A maintainer merges**, squashed; a security-path PR first gets a second pass posted as a PR review. Fix a gap in
   a shared rule in its home, never beside it; anything else you find becomes an issue.

If it cannot go green, open a draft PR with the failing output and ask for no review.

- **No one-off scripts.** A file lands only if the product, its build or its tests use it: a script under `tools/` or
  `deploy/` needs a make target or a test that runs it (`tests/repo/test_every_script_has_a_caller.py`). A script
  for this one task, an investigation or a migration you ran once stays in your scratch space.
- **Commits keep the existing register.** `[chore] <a sentence about the product>` (`[fix]`, `[feat]`, `[docs]`), a
  body of at most a short paragraph. **The subject carries no ticket id:** the PR description carries `Closes #N`. Co-author
  and sign-off lines name their author as the author chooses; agents end with `Co-Authored-By: <model>` at the provider's noreply mailbox.
- **Only merged PRs reach `master`; only the org owner cuts tags; nobody force-pushes a branch under review.** Behind master:
  `git merge origin/master`, never a rebase; review fixes are new commits. A bad conflict or a wrong premise is said
  on the issue, not forced through. An open `ci-nightly` issue means master is red: fix it first.

## Prose: keep the rule, cut the log

Keep a sentence only if it changes what the next editor does: it states the rule this code holds to
now, names the trap a plausible edit falls into, or points at the test, migration, sibling module or
platform footgun that enforces it. Cut a sentence whose subject is the past; where a rule and a history
are welded, keep the rule (the unit of edit is the sentence). An `ADR-nnn` citation is a pointer and is
never cut; `docs/decisions.md` maps them.

## How we build

**Adopt before build.** Provider calls use the official SDKs; MCP, Google, Docker and the browser use
their maintained libraries; egress control is smokescreen. Never hand-write an HTTP client a library
provides, and never port working code to another language in either direction: a trust boundary is a
separate process, and the Go sentinel is one.
A feature is a package of `domain/`, `app/`, `ports.py` and `adapters/`, one concept per file; each
milestone's spec in `docs/specs/` opens with its adopt-before-build table and is agreed before code.
`pyproject.toml` and `tests/architecture/` enforce the layering.

## The invariants that still bind

1. **A provider key or account token lives in hostd's vault and is injected at the boundary, or lent to a room
   whose accepted spec names it, for its life;** the agent holds a per-turn bearer that buys one turn of forwarding.
   Never in the agent's process or environment, a log, the model's context or the repository. A room holds exactly
   what its spec names.
2. **Only hostd, edge, channels and a room reach out, each through its smokescreen's host list;** private
   addresses are refused; agent and room networks are internal. The console keeps a route for its published
   port; its two scheduler calls are the recorded exception (rt-36).
3. **A wildcard bind only inside a container; on a host, loopback plus a bearer on any port that can spend.**
4. An approval shows the exact action, on the real path — never a category.
5. An irreversible action pauses for a human.
6. The user picks the model; nothing silently picks one for them.
7. Files are the memory medium; the index is derived and rebuildable.
8. **Untrusted code runs only in the runner;**
   every tool call carries a sentinel ticket, and the sentinel decides fail-closed in its own process. The harness never shells out to an agent
   binary; tool execution stays in a room, behind approvals and the trace. Models come only through API keys or OpenAI-compatible
   endpoints the owner runs: this product stores no subscription credential and runs no agent binary (`docs/decisions.md`, decision 12).
9. Nothing outside this repository is written, and **nothing outside it is ever deleted**: move it to a quarantine
   folder instead.
10. An instance's data is read-only to a coding session: `./data`, and the paths `uv run openassist env` prints.
11. An event column arrives only by a numbered migration (`tests/db/test_migrations.EVENT_COLUMNS`).
12. **A load-bearing name keeps its shape.** The connector mount is `openassist.connector`: a grep for
    it enforces credential custody (`tests/repo/test_connector_custody.py`).
13. Check the code before trusting this file.
