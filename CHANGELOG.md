# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/). This project cuts no version
tags yet, so changes stay under Unreleased. Earlier history is in git.

## [Unreleased]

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
- A documentation site: install and first run, the manual, backup, remote access, configuration, troubleshooting, a
  FAQ and a roadmap.

### Changed
- A `config/policy.json` carrying a `cedar` key now stops the gateway from starting: delete the `cedar` key, since the policy loader refuses any key it does not define.
- A `config/policy.json` carrying a `services.vault.tcp` block now stops the vault from starting: delete the `services.vault.tcp` block, since the vault's grants name callers, not listeners.
