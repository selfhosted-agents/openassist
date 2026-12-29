---
description: A self-hosted personal assistant built for the day the model gets fooled.
hide:
  - navigation
  - toc
---

<div class="oa-hero" markdown>

# OpenAssist

**A self-hosted personal assistant built for the day the model gets fooled.**

It chats, reads folders you grant, searches the web, remembers what you tell it and runs community plugins, on your
own machine, with the model you choose. It assumes a model that reads strangers' text can be steered by it, so a
fooled model still cannot do much.

[Get started](get-started/install.md){ .md-button .md-button--primary }
[Using it](manual/README.md){ .md-button }
[GitHub](https://github.com/selfhosted-agents/openassist){ .md-button }

Pre-release. One maintainer. MIT licence.

</div>

![A web page tells the assistant to delete the workspace; a card shows the exact command, the owner says no, and nothing runs.](assets/demo.gif)

## Ask it things like

- "Read `~/notes/trip.md` and summarise it." (a folder you granted)
- "Search the web for the opening hours of the city library and tell me where you found them."
- "Remember that my passport expires in March." Then, in a new chat: "When does my passport expire?"
- "Plan a weekend in Lisbon in three steps, and research each step on the web."

Anything that cannot be undone waits for your tap first.

Used live: files, web search, memory, plans and approval cards. [Status](project/status.md) says how well each feature
is proven.

## Find your way

<div class="grid cards" markdown>

-   :material-rocket-launch-outline:{ .lg .middle } **[Getting started](get-started/install.md)**

    ---

    Requirements, install, [first run](get-started/first-run.md), [update and uninstall](get-started/update.md).

-   :material-chat-processing-outline:{ .lg .middle } **[Using OpenAssist](manual/README.md)**

    ---

    [Chat](manual/chat.md), [approvals](manual/approvals.md), [memory](manual/data.md),
    [plugins](manual/plugins.md), [Discord and Telegram](manual/discord.md).

-   :material-server-outline:{ .lg .middle } **[Running it](running/backup-restore.md)**

    ---

    [Backup](running/backup-restore.md), [remote access](running/remote-access.md),
    [configuration](running/configuration.md), [troubleshooting](running/troubleshooting.md).

-   :material-shield-lock-outline:{ .lg .middle } **[Concepts](how-it-works.md)**

    ---

    [How it works](how-it-works.md), the [security model](security.md), the [glossary](glossary.md).

-   :material-book-open-variant:{ .lg .middle } **[Reference](reference/cli.md)**

    ---

    [Command line](reference/cli.md), [contracts](reference/contracts/README.md), [data map](reference/data-map.md).

-   :material-source-branch:{ .lg .middle } **[Developers](extending.md)**

    ---

    [Extending](extending.md), [contributing](project/contributing.md), [decisions](decisions.md), design specs.

</div>

## The approach

OpenAssist assumes the model can be fooled and takes away what a fooled model would need
([how it works](how-it-works.md#the-approach)):

<div class="grid cards" markdown>

-   :material-safe-square-outline:{ .lg .middle } **No keys**

    ---

    The model's process holds no API key; the vault adds it on the way out.

-   :material-router-network:{ .lg .middle } **No way out**

    ---

    Model calls, plugins and page fetches leave through a proxy that reaches only listed hosts; the console's notification and vulnerability-feed calls are the one exception (rt-36).

-   :material-gavel:{ .lg .middle } **A separate decider**

    ---

    Every tool call is ruled on by another process. If it cannot be reached, the answer is no.

-   :material-gesture-tap-button:{ .lg .middle } **You see the exact action**

    ---

    A risky call becomes a card with the exact command, URL or message; your tap approves that action alone.

-   :material-package-variant-closed:{ .lg .middle } **Nothing to steal where code runs**

    ---

    Shell commands run with no network and no keys; each plugin in its own container.

</div>

!!! warning "Honest limits"

    The boundary is Docker containers on a shared kernel, and a kernel or Docker escape defeats it. Some controls are
    heuristics. Installed from source on a clean Linux VM and from a release on macOS; not tried on Windows. Read
    [the security model](security.md) and [Status](project/status.md) before you trust it with anything. Questions: the
    [FAQ](project/faq.md).
