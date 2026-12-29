# Reviewing a pull request in this repository

OpenAssist is a self-hosted assistant built on the assumption that the model will sometimes be steered by what it
reads. The rubric is `docs/maintainers/REVIEW.md`; the rules every change keeps are in `AGENTS.md`. Mark each finding
**blocking**, **suggestion** or **nit**, give `file:line` and the evidence, and skip what `ruff`, `tsc` and the
linters already enforce. A finding you cannot show is a question, so ask it as one.

Flag as **blocking**:

- **Scope.** A change that the PR description and its issue do not cover: an unrelated refactor, a drive-by rename,
  a feature nobody asked for. Ask for it as its own PR.
- **One-off files.** A script, a notebook, a generated report or a data dump that the product, its build or its tests
  never use. Under `tools/` or `deploy/` a script needs a make target or a test that runs it
  (`tests/repo/test_every_script_has_a_caller.py`). A script that ran once for this change belongs outside the repository.
- **Personal data.** A real person's name, email, phone, address, employer, host name, IP address, home path or
  account id, anywhere: code, fixtures, tests, docs, comments, commit text. Fixtures use the repository's fictional
  people and `example.com` / `.test` addresses.
- **The walls.** A provider key or connector token outside the vault (in the agent's process or environment, a log,
  the model's context or the repository); a new route out of the agent's or a room's network; a wildcard bind on a
  host; an approval that shows a category instead of the exact action; an irreversible action that does not pause for
  a human; untrusted code run anywhere but the runner. Name the rule in `AGENTS.md` it breaks.
- **Unproved fixes.** A bug fix with no test that fails without it, or a test that asserts nothing the change affects.
- **Drift.** A number, count or claim in prose (README, docs, CHANGELOG) that disagrees with the code or another page.
- **Workflows.** An action not pinned by full commit SHA, a job with broader `permissions` than it uses, a checkout
  that keeps credentials, a cache restored into a job that holds a secret, or `pull_request_target`.

Do not flag prose style beyond the repository's rule ("keep the rule, cut the log" in `AGENTS.md`), and do not ask for
docstrings, comments or abstractions the change does not need.
