---
title: FAQ
description: Short answers about models, cost, telemetry, your data, verifying a release and how OpenAssist differs from a plain chat UI.
---

# FAQ

Short answers to what people ask first, each linked to its detail.

## What is it, and how is it different from a plain chat UI?

A plain chat UI sends your messages to a model and shows the reply. OpenAssist also acts: it reads folders you grant,
searches the web, keeps memory as Markdown notes, runs connectors and runs tasks on a schedule. It reads text
strangers wrote, which will sometimes steer the model, so it takes away what a fooled model would need ([the approach](../how-it-works.md#the-approach)). The price is a heavier
install and more approval cards.

## Which models can I use?

You bring the model; nothing picks one for you. Pick and test one in [First run](../get-started/first-run.md#3-add-a-model).

- **Anthropic and OpenAI**, on your own API key: [Anthropic Console](https://console.anthropic.com), [OpenAI Platform](https://platform.openai.com). Tested by automated tests only.
- **Ollama** on the same machine ([ollama.com](https://ollama.com)) and **FreeLLMAPI**, a router over free tiers you run ([project](https://github.com/tashfeenahmed/freellmapi)): a local and a free model are walked live ([Status](status.md)).
- **Any OpenAI-compatible endpoint** you run or rent, added as Custom. CI runs the whole stack against a stub one.

**Which to start with:** a capable hosted model on a key you already have. A small model on your own machine works,
but was too slow for daily use.

## Does it need a GPU?

No. OpenAssist itself needs none; only a model you run yourself does. On a Mac, Docker cannot use the Apple GPU, so
Ollama runs on the host and the containers reach it.

## What does it cost to run?

The software is free (MIT). You pay your model provider on your own key. The **daily ceiling** (5 USD as shipped) is
a nominal budget of about 150 USD over 30 days, not a hard cap: the agent reports its own usage
([rt-37](../security.md#the-boundaries)). A typical month has not been
measured: it depends on your model and how much you ask. Every answer shows its cost, and
[the numbers](../manual/the-numbers.md) add them up. A model on your own machine costs nothing but electricity.

## Where is my data, and what leaves the machine?

On your machine, in Docker volumes: your notes as plain Markdown, their undo history, the rules you approved, chats
and the vault. The services' credentials, backups and logs are under `~/.openassist`. **There is no telemetry and no
account with us.** Unasked, it sends only a weekly check of its own dependency versions to `api.osv.dev` and, if you
set an ntfy topic, alerts to `ntfy.sh`. Your model provider and your connectors' hosts pass a host list; web search
(DuckDuckGo) and pages you ask for pass any public address ([what leaves](../security.md#what-leaves-the-machine)). [Backup and restore](../running/backup-restore.md),
[Data map](../reference/data-map.md).

## Can it reach my home network?

Not by default. The proxies refuse private addresses. A connector may reach a service on your own network only if its
entry declares that host pinned to one address, as an opt-in; this build ships none. Ollama on the same machine is the
exception, reached through the vault's proxy. [Connectors](../manual/plugins.md).

## Does it read my mail?

It can, through the Google Workspace connector: Gmail search, read and drafts, and Calendar. Draft and send start at Ask. It is
tested but **not yet used live**, and this build ships no Google client, so you register your own once
([Accounts](../manual/connectors.md)). Nothing is read until you connect.

## Can I use it from my phone?

Yes: over Tailscale, an SSH tunnel or a TLS proxy you run ([Remote access](../running/remote-access.md)), added to
your home screen. Push and passkeys are on the [roadmap](roadmap.md).

## Which systems does it run on?

Linux and macOS, with Docker; Windows through WSL2, community-tested ([Install](../get-started/install.md#on-windows-community-tested)).

## How do I check a release is genuine?

`install.sh` refuses a download that does not match `SHA256SUMS`; `gh attestation verify` proves GitHub built it
from the tagged commit: [Verify a release](../get-started/install.md#verify-a-release).

## Can several people share one?

No: one owner, one account, one machine. Passkeys are not built.

## Is it safe to trust with real accounts?

It is pre-release. The boundary is Docker containers on a shared kernel, some controls are heuristics, and it has not
been tested against a determined attacker with a capable model. Read [Security](../security.md), the
[coverage page](../reference/security-coverage.md) and [Status](status.md) before you decide.

## Why did it ask me to approve something?

A card appears when an action cannot be undone, sends your data out, or uses a tool set to Ask; not for a search. The card shows the exact
action. [Approvals and tool settings](../manual/approvals.md).

## Something broke, or I want a feature

Run `./install.sh doctor` and read [Doctor and troubleshooting](../running/troubleshooting.md). Questions and ideas go
to [Discussions](https://github.com/selfhosted-agents/openassist/discussions), bugs to the issue form. One person
maintains it, so there is no promised response time. Security reports go privately: [Security policy](security.md).
