---
last_reviewed: 2027-01-02
---

# Settings

The levers you go looking for on purpose. One long page with a section list beside it (**You**, **Appearance**,
**Assistant**, **Safety**, **Notifications**, **Setup and data**), and four pages behind it: **Privacy and asking**,
**Data**, **Use from other apps** and **Health**. Each change saves at once, with an Undo where it can.

## you and appearance

- **Persona** opens the Persona tab of [Memory](memory.md).
- **Time zone**: your days, quiet hours and task times follow it. Unset, it is `OPENASSIST_TZ` (set by the installer),
  else the overnight tidy-up's zone, else UTC. "Use this browser's zone" saves it in one tap.
- **Sign out** signs this browser out and clears what it kept; other devices stay signed in.
- **Appearance**: **Theme** (system, light or dark) is kept in this browser only; **Text size** and **Motion** are
  saved with your layout.

## assistant

- **Main model**: new chats ask it first, then your fallbacks in order; picking one moves it to the top of your order.
  A chat can pick its own from the message box.
- **New chats start in**: **Manual**, **Accept edits**, **Plan** or **Auto**; each chat can still switch in the
  composer ([Chat](chat.md#the-mode)).
- **Background tasks at once**: a stepper up to the machine's cap (`max_subagent_slots` in the policy file).
- **Proactivity**: proactive items arrive as cards set to Ask; it never messages anyone for you.
- Links to Models, [Memory](memory.md), [Tasks](tasks.md), Spaces and Usage.

## models and providers

The **Models** page leads with the main model. **More model jobs** holds background tasks, the utility and summary jobs,
the page reader, the second safety check and the memory embedder; each row names its model and the default, and any
model may do any job but the memory embedder, which takes only embedding models on this machine. Below are the providers.

- A key goes to the vault at once. It is never returned, logged or kept in your browser: the screen can say
  *configured*, never *what*.
- An address files a card naming the exact host, and nothing reaches it until you press **Allow this endpoint**. That
  stands until you revoke it under **Activity > Permissions** or forget it here (which drops the key too).
- A server on this machine is `host.docker.internal`, not localhost. If it only answers to localhost, give it an API
  key and paste that key here. A refused call shows the endpoint's own first line.
- **Test** makes one real call and bills it. **Forget** asks, then drops the key and the approved host together.

The **daily cap** is on Activity > Usage: the most your key may cost a day. It can lower the vault's own cap, never
[raise it](../running/configuration.md#limits-you-may-move).

## safety

**How it keeps you safe** is [How it works](security-screen.md); **Vault** holds every key and token; **Things you've
allowed** is Activity > Permissions. **When to ask me** opens **Privacy and asking**: which kinds of call run, ask first
or are off for every connector, and, under Advanced, when a card asks for your password and each connector's risk
level. **Limits** shows how long, how far and how much it may run. Here too: the model for the second safety check, how
long an "Allow" lasts and single-key shortcuts for cards (this browser only).

## notifications

**Phone alerts (ntfy)**: a topic for criticals and chain breaks. **Chat channels**: [Discord](discord.md) and
[Telegram](telegram.md).

## setup and data

**Starter setup** and **Run setup again** (the first-run steps; nothing is deleted). **Account and connected accounts**:
the password (changing it ends every other session), the push topic and Google ([Accounts](connectors.md)).
**Data**: Export, Backup, Restore check and how long Activity is kept. **Use from other apps**: the address and tokens
for Raycast, Open WebUI and the like. **Health**: what works and what does not, each with its fix.

## what this screen cannot reach

Security rails are not preferences. The no-network runner, the keys' custody, the approval step and the loopback binding
live in code and `config/policy.json`, are reviewed in a diff and pinned by tests.
