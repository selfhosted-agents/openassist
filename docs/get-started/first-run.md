---
title: First run
description: Make the owner account, add a model key, send a first chat and answer a first approval card.
---

# First run

You have the stack running and <http://127.0.0.1:8080> open. If the page does not load, run
`./install.sh doctor` and read [Doctor and troubleshooting](../running/troubleshooting.md).

## 1. Make the owner account

The first screen says **Make your account**: a username and a password of 8 characters or more, twice. This is the
only account, and whoever reaches the console before it exists can make it, so do this before you open the console to
another device ([Remote access](../running/remote-access.md)). The form is gone afterwards.

Forgotten the password? Set a new one from the machine that runs OpenAssist:
[Running it](../running/README.md#forgotten-password).

## 2. Walk the five steps

A fresh instance opens five setup steps. **Skip** on the first leaves them all, **Continue** on step 2 keeps its
default, and **Settings > Setup and data** runs them again without deleting anything.

1. **What will you use it for?** Picks the spaces and plugins it suggests. Start empty brings none.
2. **How chatty should it be?** Whether it speaks up unasked. It never contacts anyone for you.
3. **Choose a model.** See below.
4. **Connect something, or nothing.** Each plugin you pick starts an install card that waits for you.
5. **Ready.** Your first question; without a chat model it reads **Almost ready**.

## 3. Add a model

OpenAssist ships no model and picks none for you.

| You have | Pick | You enter |
|---|---|---|
| An Anthropic or OpenAI API key | **Anthropic** or **OpenAI** | the key |
| Ollama running on this machine | **Ollama on this machine** | nothing (Linux: [Install](install.md#on-linux)) |
| A gateway or server you run: FreeLLMAPI, a subscription bridge, or any OpenAI-compatible one | **FreeLLMAPI**, **Subscription bridge** or **Custom OpenAI-compatible endpoint** | its address and key, finished on **Models** (**Skip for now** goes on) |

- **The key goes to the vault.** The screen says *configured*, never the key, and it is not kept in your browser, a
  log or the model's context.
- **A new address files a card first.** The card shows the exact host, and nothing reaches it until you press **Allow
  this endpoint**. That is not Allow once: it stands until you revoke it under **Activity > Permissions**.
- **A server on this machine is `host.docker.internal`, not localhost.** If it only answers to localhost, give it an
  API key and paste it on **Models**.
- **Test before it counts.** The step lists the provider's models, you pick one, and it sends a short test message and
  offers one tool that does nothing. Only an answer makes that model your main chat model; one that calls no tool is
  told *chats, but cannot use tools*.

Add or change models later in **Settings > Models and providers**. Cloud models bill your own key; the
[daily ceiling](../manual/settings.md) (5 USD a day as shipped) stops a runaway bill.

## 4. Send a first chat

Open **Chat** and ask something small, such as "What can you do for me here?". Under the answer, one line: the
model that ran, seconds, tokens and cost. Tap it to see each step. A model on this machine reads $0.00 because the
hardware is yours ([the numbers](../manual/the-numbers.md)).

## 5. Answer a first approval

By default the assistant edits its scratch folder (the sandbox) without asking, and asks before any of your data
leaves; a web search or an allowed site's page needs no card, since the private-data check reads what would leave
first. To see a card now, set the composer's **Mode** to **Manual**, which asks before every edit and command, then
send:

> Create a file called hello.txt that says hello.

The turn pauses and a card shows the exact action. **Allow once** runs that call and nothing else. **Deny** closes the
run and the action never happens. A card that waits too long closes as a refusal. [Approvals and tool settings](../manual/approvals.md)
covers each button and the Allow, Ask and Off setting on every plugin tool.

## Next

- [Using OpenAssist](../manual/README.md): one page per screen.
- [Backup and restore](../running/backup-restore.md): make the first backup before you put real notes in.
- [FAQ](../project/faq.md): models, cost, where your data lives.
