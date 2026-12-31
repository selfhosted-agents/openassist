---
title: First run
description: Make the owner account, walk the setup steps and add a model.
---

# First run

You have the stack running and <http://127.0.0.1:8080> open. If the page does not load, run
`./install.sh doctor` and read [Doctor and troubleshooting](../running/troubleshooting.md).

## 1. Make the owner account

The first screen says **Make your account**: a username and a password of 8 characters or more, twice. It is the
only account, and whoever reaches the console first can make it, so do this before you open the console to
another device ([Remote access](../running/remote-access.md)). The form is gone afterwards.

Forgotten the password? [Running it](../running/README.md#forgotten-password) sets a new one from the machine that runs it.

## 2. Walk the five steps

Five setup steps open on a fresh instance. **Skip** on the first leaves them all, **Continue** on step 2 keeps its
default, and **Settings > Setup and data** runs them again, deleting nothing.

1. **What will you use it for?** Suggests spaces and connectors; Start empty brings none.
2. **How chatty should it be?** Whether it speaks up unasked; it never contacts anyone for you.
3. **Choose a model.** See below.
4. **Connect something, or nothing.** Each connector you pick starts an install card that waits for you.
5. **Ready.** Your first question; without a chat model it reads **Almost ready**.

## 3. Add a model

OpenAssist ships no model and never installs Ollama or downloads one: it finds a running Ollama and lists the models you pulled.

| You have | Pick | You enter |
|---|---|---|
| An Anthropic or OpenAI API key ([Console](https://console.anthropic.com), [Platform](https://platform.openai.com)) | **Anthropic** or **OpenAI** | the key |
| An Ollama already running on this machine ([ollama.com](https://ollama.com)) | **Ollama on this machine** | nothing (Linux: [Install](install.md#on-linux)) |
| A router or server you run or rent: FreeLLMAPI ([project](https://github.com/tashfeenahmed/freellmapi)) or any OpenAI-compatible one | **FreeLLMAPI** or **Custom OpenAI-compatible endpoint** | its address and key, finished on **Models** (**Skip for now** goes on) |

Tested: Ollama and FreeLLMAPI walked live, Anthropic and OpenAI by automated tests ([FAQ](../project/faq.md#which-models-can-i-use)).

- **The key goes to the vault, and a new address files a card first.** The screen says *configured*, never the key;
  nothing reaches the address until you press **Allow this endpoint** ([Settings](../manual/settings.md) has the rest).
- **A server on this machine is `host.docker.internal`, not localhost.** If it answers only localhost, give it a key
  and paste that on **Models**.
- **Test before it counts.** You pick one of the provider's models; it gets a short test message and one tool that
  does nothing. Only an answer makes it your main chat model; one that calls no tool is told *chats, but cannot use tools*.

Change models later in **Settings > Models and providers**. Cloud models bill your own key, up to the
[daily ceiling](../manual/settings.md) (5 USD a day as shipped).

## Next

- [Your first ten minutes](first-ten-minutes.md): a first chat, a connector and an approval card.
- [Using OpenAssist](../manual/README.md): one page per screen.
- [Backup and restore](../running/backup-restore.md): make the first backup before you put real notes in.
- [FAQ](../project/faq.md): models, cost, where your data lives.
