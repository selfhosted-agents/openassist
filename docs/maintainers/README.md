# The maintainer's process

How a change reaches `master`, for the maintainers. A contributor needs none of this:
[`CONTRIBUTING.md`](../../CONTRIBUTING.md) is their page. `make check`, `make openapi` and the fork check run `gen_openapi.py`, `gen_docs.py`,
`check_scope.py` and `repo_sets.py` from `tools/`.

## Rules that bind the repository

**The tree is the published artifact, so the tree is what is guarded.** No account slugs, no private
repository URLs, no personal or home-lab values in committed files (`deploy/no-identity.py`). Write the fact in;
never cite a private ledger.

**Commit identity has one home:** [`AGENTS.md`](../../AGENTS.md), "Commits keep the existing register".

**Production runs a package, not a checkout.** `dev_root()` is where the repository is (`.env`,
`.venv`, `frontend/src`, the git working tree); none of it exists on an installed instance.
`shipped_root()` is where the data the product reads at runtime lives.

**Use industry-standard tooling** to measure the repository, and install no new instrument on a session's own
authority. Not done on purpose: load testing (single user) and dependency source review (identity and CVE feed
only).

## Where the work is

Open work is the repository's GitHub issues; a PR that finishes one says `Closes #N`. Repository settings and rulesets
are managed as code outside this tree, so a setting changed in the GitHub UI is drift and is put back.

## Review

The reviewer reads [`REVIEW.md`](REVIEW.md) and the PR, including the critical set (`tools/repo_sets.py`), and
leaves each finding as an inline comment on its line.

**A security path** (every path in `.github/CODEOWNERS`) gets a second pass at the same head: a separate reviewer, a
different model where one is available, given the PR and `REVIEW.md` but not the first review. Two review rounds at
most. Every thread and every review with findings gets a one-line reply (`Fixed in <sha>` or why declined) and is
resolved before the merge.

## Merging

The `master` ruleset requires a PR, the `check` (or `check-fork`), `gitleaks`, `pr-text` and `dependency-review` checks, a clean
CodeQL result and every thread resolved, and has Copilot review each PR once when it opens (its threads
count like anyone's). Only a maintainer or the builder app merges one; any other app or account opens PRs.
It asks for no approving review (the maintainers' choice: either may merge their own PR once the gates pass); history stays linear and nothing force-pushes or
deletes `master`. No workflow merges from a label and none pushes to `master` with the workflow token.

**A maintainer lands a PR with `make merge PR=<n>`:** it runs from a clean `master`, sweeps the PR at its head commit
with the local private term list (files, title, body, commits; `make premerge PR=<n>` does only this), lands only a head
that holds the current master (else: merge master into the branch, which re-runs CI), and reads that same head:
`check` (`check-fork` for a fork) passed and every other check green or skipped by design, a Copilot review of that
commit, no change a person still requests, and every thread resolved with an answer in it. With no Copilot review it
requests one and stops; a head pushed after the review lands only with `WITHOUT_COPILOT='<what changed since>'`, posted
on the PR with the commit Copilot did review. Then GitHub squashes it (`gh pr merge --squash`, bound to that head):
one commit per PR on `master`, the PR shown as merged, the PR's author as author and every `Co-authored-by` in its
commits kept. The ruleset asks for no approval, so GitHub's own gate (checks, threads, CodeQL) applies to a branch PR's merge. A fork's PR fails `pr-text` by
design (no secret, so no private list); there `make merge` applies the list itself and passes `--admin`.

- **A fork's PR** runs its workflows only after a maintainer approves the run; its code runs with a read-only token
  and no secret (`ci.yml`). GitHub withholds the private term list from it too, so its `pr-text` fails saying so;
  `make merge` applies the list instead and accepts that one failure for a fork only.
- **The private term list never meets a PR's code.** `pr-text.yml` sweeps a PR's files and text with the base
  branch's script, which never reads through a symlink and prints a category and a place, never a value; `ci.yml`
  gives the list to runs on `master` itself only.
- **Release tags** (`v*`) are created with `make release`; a ruleset decides who may push one: [`releasing.md`](releasing.md).

## Dependencies

- **An open advisory turns `deps-scan` red**, in a dev tool too, on the Monday run, a lockfile change on master and a
  dispatch (a PR's run only reports), and so does a scanner that did not finish. Clear it with a bump in a PR: `uv lock --upgrade-package <name>` for Python, `npm --prefix frontend
  update <name>` for the UI (an `overrides` entry in `frontend/package.json` for a transitive one), `go get
  <module>@<version>` in `gateway/`. Dependabot's security update does the same when it can; when it cannot, the red
  run is the only signal.
- **A date in `exclude-newer-package` (`pyproject.toml`) is moved only on purpose,** in its own PR: it holds a
  dependency at a release that was at least two weeks old, since a release from the last few days is the one a
  hijacked account ships. Set the package's date just after the release you want, once that release is two weeks
  old (sooner only for a security fix, and the PR says so), run `uv lock --upgrade-package <name>`, and check that
  only that package moved in `uv.lock`.
- **Dependabot opens one PR a month each for Python (`uv`), npm and Go:** grouped, minor and patch only, held back 14 days. A
  major is a deliberate PR, and a security update is separate and immediate.
- **A licence outside `dependency-review.yml`'s list is decided in the PR that adds it;** the file says why each exemption
  stands. **`scorecard.yml`** (Tuesday, and a push to master) uploads to code scanning. Triaged 2026-12-31, file checks
  only, 9.4 of 10: accepted are `FROM ${BASE}` in `config/plugins/*.Dockerfile` (a digest from `bases.json`), the previous
  release's `install.sh` piped to bash in `weekly.yml` (the upgrade under test) and `contents: write` on release `publish`.
  Branch-Protection, Code-Review, Maintained, Signed-Releases and CII need the first run: read them in the Security tab.

## Where checks run

Every job runs on a GitHub-hosted runner.

- **A PR** runs `ci.yml` `check`: lint, import layering, the identity sweep, the API contract, the frontend build and
  vitest, `tests/architecture`, `tests/repo`, `tests/settings`, `tests/contract`, the test folder of each area it
  changes, each test file elsewhere that imports or names a module it changes (a `from`, an `import` or a patch string;
  not a module reached only through another), the whole Python suite when a path has no area or more than
  `IMPORTER_LIMIT` such files name what changed, and the Go suite when it changes the gateway. The map is
  `tools/repo_sets.py` (`AREA_TESTS`), and the base branch's copy decides, so a PR cannot switch its own tests off.
  Dependabot's PRs run it too. **A fork's PR** runs `check-fork`: the same lanes plus the unit suites, read-only token,
  no secret. `security-scan.yml` runs gitleaks (blocking), CodeQL (report-only) and zizmor on the workflows (fails on a high
  finding only). `dependency-review.yml` is required: a PR that adds a package with a high advisory, or a licence outside its list, fails.
- **`install.sh` under Git Bash** runs in `install-windows.yml` (hosted `windows-latest`) for a PR that changes `install.sh`
  or that file, and is not a required check: it asserts that the installer stops, names WSL2 and changes nothing.
- **The full check** is the nightly's on master, `check-full.yml` on a dispatch, or a maintainer's own `make check`.
- **The nightly** runs `make check` on master if anything landed in 25 hours; red opens the one
  `ci-nightly` issue, which means master is red: fix it first.
- **The weekly** (`weekly.yml`, Monday and by dispatch) runs on master what a PR cannot: the journey, the real-engine
  tests, the UI journeys, ten minutes of each Go fuzz target, gitleaks over every commit and the tree, an upgrade (the
  previous release installed, given data, moved by its own `./install.sh update` to this commit's images, and the data
  found again) and this commit's images started on GitHub's arm64 runner. Red opens the `ci-nightly` issue titled
  "Weekly proof on master is red". gitleaks reads the one `.gitleaksignore` (exact fingerprints of the reviewed fixtures), as a PR's scan does.
- **A public repository never registers self-hosted runners** (`tests/repo/test_workflow_hygiene.py`).

## The local lanes

- **`make journey`** brings a stack up and asserts the walls. CI runs it on a PR that changes a Dockerfile, compose,
  the journey, the wire or a lockfile (`repo_sets.JOURNEY_PATHS`), and `make merge` requires it there; run it locally
  to see a failure sooner. `make gate` is check plus journey.
- **`make ui-journeys`** runs before the full check on a UI story: Playwright at two viewports on a throwaway
  local Docker stack that it builds, seeds and tears down itself. The browser installs inside the checkout
  (`PLAYWRIGHT_BROWSERS_PATH=0`).
- **A walk, a test or a bench against a stack that holds real memory marks its chats as a machine's**, or it writes
  fixtures into the owner's notes and curation promotes them as the owner's own facts. A driven
  browser does it by itself (`navigator.webdriver`, `frontend/src/kernel/lib/attribution.ts`); a script sends
  `"attribution": "test_poke"` in its `POST /api/v1/sessions` body (`tools/bench`, `tools/longchat`). Such a chat
  keeps and forgets nothing in memory and feeds no extraction or curation (`core/sessions/automation.py`,
  `tests/memory/test_automation_writes_no_memory.py`). Its calls to the memory pages' routes carry `X-OpenAssist-Automation: test_poke`
  (a driven browser sends it on every call; a script sets it), and those routes then write nothing. A script that writes memory on purpose
  or a journey that tests memory runs against a throwaway stack.

## Tools outside `make check`

`tools/` checks claims about the product; the running stack never imports it. Each script's header is its contract
(knobs, exit codes). None of these is a step of `make check`; each has one smoke test in `tests/tools/`, plus the
walls that guard a secret, a privacy property or a gate.

| tool | what it measures |
|---|---|
| `make soak-memory` (`tools/soak_memory.py`) | a scripted week through the real memory door and curation |
| `make bench-memory` (`tools/bench/memory_bench.py`) | recall per retrieval arm on `tests/fixtures/memory-bench/`; its floors are held by `tests/memory/test_memory_bench*.py` |
| `tools/bench/turn_bench.py` | a chat turn's timing on a stack you name, from each run's trace |
| `tools/longchat/run.py` | compaction on one long scripted chat (`docs/specs/compaction-v2.md`, "Tests") |
| `tools/journey-sweep.sh` | removes what a journey leaves in the runner's Docker |
