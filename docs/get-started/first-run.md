---
title: First run
description: Make the owner account, add a model key, send a first chat and answer a first approval card.
---

# First run

You have the stack running and <http://127.0.0.1:8080> open. This page takes you from a blank screen to a chat that
used a model and a card you approved. Allow ten minutes. If the page does not load, run `./install.sh doctor` and read
[Doctor and troubleshooting](../running/troubleshooting.md).

## 1. Make the owner account

The first screen says **Make your account**: a username, a password of 8 characters or more, and the password again.
This is the only account. Whoever can reach the console before it exists can make it, so do this before you open the
console to another device ([Remote access](../running/remote-access.md)). The form is gone for good afterwards.

Forgotten the password? Set a new one from the machine that runs OpenAssist:
[Running it](../running/README.md#forgotten-password).

## 2. Walk the five steps

A fresh instance opens five setup steps. Each can be skipped, and **Settings > Setup and data** runs them again;
nothing is deleted when you do.

1. **What will you use it for?** Picks the spaces and plugins it suggests. Start empty brings none.
2. **How chatty should it be?** Whether it speaks up unasked. It never contacts anyone for you.
3. **Choose a model.** See below.
4. **Connect something, or nothing.** Each plugin you pick starts an install card that waits for you; nothing is
   accepted for you.
5. **Ready.** Your first question; without a chat model it reads **Almost ready**.

## 3. Add a model

OpenAssist ships no model. You bring one, and nothing picks one for you.

| You have | Pick | You enter |
|---|---|---|
| An Anthropic or OpenAI API key | **Anthropic** or **OpenAI** | the key |
| Ollama running on this machine | **Ollama on this machine** | nothing (Linux: [Install](install.md#on-linux)) |
| Any OpenAI-compatible server or gateway | **Skip for now**, then finish on **Models** | its address and key on **Models**: approve the endpoint's card, then pick it as the chat model |

- **The key goes to the vault.** The screen can say *configured*, never what the key is. It is not kept in your
  browser, a log or the model's context.
- **A new address files a card first.** It changes where your words may go, so the card shows the exact host and
  nothing reaches it until you approve.
- **Test before it counts.** The step lists the provider's models, you pick one, and it sends a short test message.
  Only an answer makes that model your main chat model.

Add or change models later in **Settings > Models and providers**. Cloud models bill your own key; the
[daily ceiling](../manual/settings.md) (5 USD a day as shipped) stops a runaway bill.

## 4. Send a first chat

Open **Chat** and ask something small, such as "What can you do for me here?". Under the answer is one line: the
model that ran, seconds, tokens and cost. Tap it to see each step. A model on this machine reads $0.00 because the
hardware is yours ([the numbers](../manual/the-numbers.md)).

## 5. Answer a first approval

By default, the assistant changes files in its own scratch folder (the sandbox) without asking, and asks before it
sends any of your data out. A web search, or a page from an allowed site, needs no card: the private-data check first
reads what would leave. To see a card now, set the chat's **Mode** control (in the composer) to **Manual**, which asks before every edit and command,
then send:

> Create a file called hello.txt that says hello.

The turn pauses and a card shows the exact action. **Allow once** runs that call and nothing else. **Deny** closes the
run and the action never happens. A card that waits too long closes as a refusal. What each button covers, and the
Allow, Ask and Off setting on every plugin tool: [Approvals and tool settings](../manual/approvals.md).

## Next

- [Using OpenAssist](../manual/README.md): one page per screen.
- [Backup and restore](../running/backup-restore.md): make the first backup before you put real notes in.
- [FAQ](../project/faq.md): models, cost, where your data lives.
