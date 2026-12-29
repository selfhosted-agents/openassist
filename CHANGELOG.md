# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning 2.0](https://semver.org/spec/v2.0.0.html). When a release is cut and what each kind of change
bumps is in [`docs/maintainers/releasing.md`](docs/maintainers/releasing.md). Earlier history is in git.

## [Unreleased]

### Changed
- The runner's `node` and `npm`, and the UI build, are on Node 24 LTS (24.24.0, npm 11.21.3). The image scan's accepted
  findings drop from 35 to the 22 in the `tar` that every npm release still bundles.

### Fixed
- `make backup` of a running stack no longer fails when the vault's spend database checkpoints during the copy
  (`File removed before we read it`): each SQLite database goes into the file as SQLite's own copy. A restore drops a
  leftover journal beside a database it puts back, which SQLite would otherwise replay onto the restored copy.

## [0.1.1] - 2026-12-29

### Fixed
- The health check (`./install.sh doctor`, Settings › Health) names each job the vault refuses: with refusing on, a job
  whose model is not on your list of models, such as the page reader on the local model a new install picks, is a FAIL
  that says to choose it in Settings › Models. In 0.1.0 those calls were refused with no row saying why.

## [0.1.0] - 2026-12-29

The first public cut. What it holds, from [`README.md`](README.md) and [`STATUS.md`](STATUS.md):

### Added
- A self-hosted assistant for one person, run with Docker Compose: a console, an agent with no keys and no route
  out, a Go sentinel that decides every tool call, a vault that holds the keys, a runner with no network and an
  edge for web fetch and search.
- Chat in a web UI with OpenAI, Anthropic, Ollama or an OpenAI-compatible endpoint; approval cards; each tool set
  to Allow, Ask or Off; memory as Markdown notes.
- Plugins (community MCP servers), each in its own container with only the hosts, secrets and folders it declared;
  six checked plugins (filesystem, documents, Obsidian, GitHub, browser, Google Workspace); Discord and Telegram
  channels (tested, not yet used live).
- `./install.sh` with a doctor, update, backup and restore; an attack catalogue with a generated coverage page.
- Installing from a release: one `curl -fsSL https://github.com/selfhosted-agents/openassist/releases/latest/download/install.sh | bash`
  downloads the release's bundle, checks it against `SHA256SUMS` and starts the published images, without cloning the
  repository or building. A tag `vX.Y.Z` publishes multi-arch images to `ghcr.io/selfhosted-agents/` (`openassist`,
  `openassist-gateway`, `openassist-smokescreen`), the bundle, `install.sh` and `SHA256SUMS`, each with a build attestation.
- A documentation site: install and first run, the manual, backup, remote access, configuration, troubleshooting, a
  FAQ and a roadmap.
- Each release scans its images before pushing them: a fixable HIGH or CRITICAL CVE stops the release unless
  `deploy/trivyignore.yaml` accepts it, with a reason and an expiry date.

### Changed
- A `config/policy.json` carrying a `cedar` key now stops the gateway from starting: delete the `cedar` key, since the policy loader refuses any key it does not define.
- A `config/policy.json` carrying a `services.vault.tcp` block now stops the vault from starting: delete the `services.vault.tcp` block, since the vault's grants name callers, not listeners.
- The egress proxy is smokescreen v1.0.1 (from v0.1.0), built with a patched `golang.org/x/net`. It also refuses the
  proxy's own addresses on every port, not only its listening one.
- The image ships no `pip`: install Python packages in the runner with `uv pip`. A `pip` the shell cannot find is told
  the `uv pip` line that works.
- The health check (`./install.sh doctor`, Settings › Health) shows the roles no model is chosen for as one row, not
  one FAIL per role: a fresh install has one step to take.
- The vault refuses a model call for a model you did not choose (rt-75, now closed), so a model name cannot turn on a
  search on the provider's side. A new install starts that way. An install made before this release keeps its switch
  as it was: turn it on in Settings › Models.

[Unreleased]: https://github.com/selfhosted-agents/openassist/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/selfhosted-agents/openassist/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/selfhosted-agents/openassist/releases/tag/v0.1.0
