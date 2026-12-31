# Contributing

This page is for anyone outside the project. The words follow the [glossary](docs/glossary.md); `AGENTS.md` holds the
hard rules every change keeps and is the guide for a coding agent. Conduct: [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).
Questions: [`SUPPORT.md`](SUPPORT.md).

## What goes where

Features belong in connectors, not core: a connector ships from your own repository without a review.
[`docs/extending.md`](docs/extending.md) has a guide for each path.

- **Tools** (an MCP server): a connector package, in your own repository.
- **A page for one part of the owner's life**, with no code: a space package, in your own repository.
- **Instructions the model reads for a task**: a skill, inside a connector package.
- **A chat app the owner talks from**: a channel adapter, in this repository.
- **A model endpoint**: a provider row in `config/providers.json`.
- **Anything else is core**: agree the approach in an issue before you write code.

A small fix (a typo, a docs fix, a one-file bug fix) needs no issue: open the PR with the reproduction.

## Where things live

```
core/cell/, core/agent/   the agent: the model's loop
hostd/                    the vault: holds the keys
gateway/                  the sentinel (Go): decides every tool call
core/                     the console and its services
frontend/                 the web UI
contracts/                schemas and test vectors
security/                 the attack catalogue
deploy/                   Dockerfiles, scripts
./                        docker-compose.yml, install.sh
examples/                 a connector, skill and space to copy
tests/                    Python tests (Go's sit beside their code)
docs/                     the design, manual and specs
```

Directory names differ from product names; the glossary maps them.

## Setup

Python 3.13 with uv, Go 1.26+ and Node 24:

```sh
uv sync && npm --prefix frontend ci && uv run openassist migrate
make build && make serve   # :8000, state under ~/.openassist/data
```

`make serve` (the host lane) makes none of the container lane's trust claims.

## The gate

- **`make check`** runs every step: ruff, the import contract, the identity sweep, the build, the Python and Go
  suites, and the frontend lint and tests. Run it once, after your last commit, and paste its tail and exit code in
  the PR. `make test FOCUS=<paths>` runs one area.
- **`make openapi`** after a route change: `contracts/openapi.json` is drift-tested.
- **The PR check.** A fork's PR runs `check-fork` on a GitHub-hosted runner with a read-only token and no secrets.
  gitleaks scans every PR's commits and blocks on a secret.
- **Merging.** Anyone can open an issue or a PR; only the maintainer merges, after green checks and review, every thread
  resolved, squashed, crediting you as author. There is no promised time.

## What a PR needs

- **One change**, against `master`, with `Closes #N` (`Part of #N` when part stays open), or "small fix" if it needs
  no issue. Comment on an issue before you start, so no one builds it twice.
- **Tests that fail without it.** Break the fix on purpose and watch the test go red. Never assert a wall-clock
  value or a live count.
- **No personal data.** Fixtures are synthetic: no real names, addresses, notes, logs, databases or keys.
  `make identity` refuses some of it; the rest is on you.
- **The PR template**, filled in. Migrations in `core/db/schema/` are append-only: add a numbered one.
- Bring master in with a merge, not a rebase; answer review with new commits and never force-push a branch under
  review.

## Review

[`REVIEW.md`](docs/maintainers/REVIEW.md) is the rubric. Each finding is blocking, suggestion or nit, with `file:line`;
answer each where it was raised, fixed with the commit or declined with the reason.

Most changes get one review. **Security paths** (every path in `.github/CODEOWNERS`: the sentinel, the vault, rooms,
approvals and tokens, the runner and sandbox, connector code, policy files, compose, Dockerfiles, `security/`, `.github/`,
`contracts/`) get a second pass (`GOVERNANCE.md`) and a rollback note: how to undo the change, and what a user loses.

## AI-assisted contributions

- AI use is welcome. Say so in the PR and name the tool.
- A human is accountable for every line: run the code and tests yourself, and be able to answer for any line.
- Unreviewed agent-generated PRs are closed, as are untested bulk refactors, drive-by dependency bumps (Dependabot
  opens those) and a new core feature with no agreed issue.
- A bug report describes the behaviour you observed, not a model's guess at the cause.

## Licence and security

Contributions are under the MIT licence (`LICENSE`), there is no CLA. Report a vulnerability
privately, never in an issue: [`SECURITY.md`](SECURITY.md).
