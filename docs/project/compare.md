---
title: Compared with other projects
description: What Open WebUI, LibreChat, Hermes Agent and OpenClaw say about themselves, beside OpenAssist, so you can pick the one that fits.
---

# Compared with other projects

Which one should you run? Each project below does something OpenAssist does not. This page repeats only what each project
says about itself in its own README, read on 2026-12-28, with the link; projects change, so check the link before you
decide. It does not say how well any of them works: none was benchmarked or audited here.

## OpenAssist

A self-hosted assistant for one person, built on the assumption that the model can be fooled by what it reads: keys in a
vault, every way out a proxy (a host list for models and plugins), shell commands in a sandbox with no network, and a separate decider on
every tool call. Models: Anthropic, OpenAI, Ollama or an OpenAI-compatible endpoint. Channels: web UI, Discord and
Telegram. Install: one `curl` line; three published images run as twelve containers. MIT. Pre-release, one maintainer, one
user.

## Open WebUI

[README](https://github.com/open-webui/open-webui)

- "an extensible, easy-to-use, self-hosted platform built to run entirely offline".
- "Connect local models through Ollama, use OpenAI-compatible APIs for local and cloud models."
- Runs from `pip`, `uvx`, a Docker image, or a desktop app for macOS, Windows and Linux.
- "Includes code under the Open WebUI License, which requires preserving the Open WebUI branding."
- Open Terminal is described as "The action layer that turns Open WebUI into a full agent harness."

## LibreChat

[README](https://github.com/danny-avila/LibreChat)

- "The open-source, self-hosted AI platform. Unified access to OpenAI, Claude, Gemini, DeepSeek, local models & more."
- "Bundled with the Docker Compose stacks for one-command setup"; MIT licence.
- "Model Context Protocol (MCP) Support for Tools", web search, and a code interpreter with "Secure, Sandboxed Execution
  in Python, Node.js (JS/TS), Go, C/C++, Java, PHP, Rust, and Fortran".
- "Multi-User, Secure Authentication with OAuth2, LDAP, & Email Login Support."

## Hermes Agent

[README](https://github.com/NousResearch/hermes-agent)

- "The self-improving AI agent from Nous Research"; MIT.
- A one-line install script for Linux, macOS and WSL2, a PowerShell command for Windows, and desktop and mobile apps.
- "Use any model you want"; "40+ tools"; "Connect any MCP server for extended capabilities"; a "Built-in cron scheduler".
- "Telegram, Discord, Slack, WhatsApp, Signal, and CLI — all from a single gateway process."
- Its docs table lists "Command approval, DM pairing, container isolation"; "Six built-in terminal backends — local,
  Docker, SSH, Modal, Daytona, and Vercel Sandbox."

## OpenClaw

[README](https://github.com/openclaw/openclaw)

- "an open-source AI assistant that runs on your own computer and meets you in the channels you already use"; MIT.
- Installs with a script for macOS, Linux and Windows, or `npm`.
- Channels: "Discord, iMessage, Slack, Teams, Telegram, WhatsApp, and 20+ more."
- "Tools run on the host for the main session unless you configure sandboxing." "DM-capable channels pair unknown
  senders by default."
- The README says one Gateway can run as a personal install on a laptop or as a shared one.

## Choosing

- **A chat front end for many models, or for several users:** Open WebUI or LibreChat. LibreChat names multi-user login.
- **An assistant inside the messaging apps you already use:** Hermes Agent or OpenClaw list many more channels than
  OpenAssist's two, and install with a script.
- **Mostly worried about a fooled model holding your keys and your files:** that is the one thing OpenAssist is built
  around, at the price of a heavy, pre-release install, more approval cards and one user. Read the
  [security model](../security.md) and its [limits](../reference/security-coverage.md) first.
