---
title: FAQ
description: Short answers about models, GPUs, cost, your data, your network and how OpenAssist differs from a plain chat UI.
---

# FAQ

Short answers to what people ask first. Each links to the page that holds the detail.

## What is it, and how is it different from a plain chat UI?

A plain chat UI sends your messages to a model and shows the reply. OpenAssist also acts: it reads folders you grant,
searches the web, keeps memory as Markdown notes, runs plugins and runs tasks on a schedule. Because that means
reading text written by strangers, it is built on the assumption that the model will sometimes be steered by it, and
takes away what a fooled model would need ([the approach](../how-it-works.md#the-approach)). The price is a heavier
install and more approval cards.

## Which models can I use?

You bring the model; nothing picks one for you. Supported: Anthropic and OpenAI with your own API key, Ollama running
on the same machine, and any OpenAI-compatible endpoint you run or rent (a gateway, a router, a local server). A
subscription bridge you run yourself works as one of those, at your own risk under the provider's terms. Pick and
test one in [First run](../get-started/first-run.md#3-add-a-model).

## Does it need a GPU?

No. OpenAssist itself needs none; only a model you run yourself does. A model on this machine works, but was too
slow for daily use. On a Mac, Docker cannot use the Apple GPU, so Ollama runs on the host and the
containers reach it.

## What does it cost to run?

The software is free (MIT). You pay your model provider on your own key, and a **daily ceiling** (5 USD as shipped)
refuses spend past it. A model on your own machine costs nothing but electricity. The host needs 4 GiB of Docker memory
(6 is comfortable) and 4 GiB of disk. [The numbers](../manual/the-numbers.md) explains the cost figures.

## Where is my data, and what leaves the machine?

On your machine, in Docker volumes: your notes as plain Markdown, their undo history, the rules you approved, chats
and the vault. The services' credentials, backups and logs are under `~/.openassist`. What leaves goes through a proxy,
bar the console's two scheduled calls (a notification and a vulnerability feed; rt-36). Your model provider and the
hosts of plugins you install pass a host list; web search (DuckDuckGo's HTML page) and the pages you ask it to fetch
pass any public address. There is no account with us. [Backup and restore](../running/backup-restore.md),
[Data map](../reference/data-map.md).

## Can it reach my home network?

Not by default. The proxies refuse private addresses. A plugin may reach a service on your own network only if its
entry declares that host pinned to one address, as an opt-in; this build ships none. Ollama on the same machine is the
exception, reached through the vault's proxy. [Plugins](../manual/plugins.md).

## Does it read my mail?

It can, through the Google Workspace plugin: Gmail search, read and drafts, and Calendar. Draft and send start at Ask. It is
tested but **not yet used live**, and this build ships no Google client, so you register your own once
([Connectors](../manual/connectors.md)). Nothing is read until you connect.

## Can I use it from my phone?

Yes, over Tailscale, an SSH tunnel or a TLS proxy you run. The console never listens beyond the machine by itself.
[Remote access](../running/remote-access.md).

## Which systems does it run on?

Docker with Compose 2.20 or later. It was installed from source on a clean Linux VM and from a release on macOS (Apple
silicon, Docker Desktop); Windows is not tried. On a Mac the containers run in Docker Desktop's VM.

## Can several people share one?

No. It is for one owner on one machine. There is one account, and passkeys are not built.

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
