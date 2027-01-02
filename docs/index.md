---
description: A self-hosted personal assistant built for the day the model gets fooled.
hide:
  - toc
---

<div class="oa-hero" markdown>

# OpenAssist

**A self-hosted personal assistant built for the day the model gets fooled.**

It chats, reads folders you grant, searches the web, remembers what you tell it and runs community connectors, on your
own machine, with the model you choose. Any text it reads can try to steer the model, so the agent process has no
direct internet route and no provider keys, and every tool call goes through the sentinel, a separate process.

[Install in 10 minutes](get-started/install.md){ .md-button .md-button--primary }
[Is it safe?](security.md){ .md-button }
[FAQ](project/faq.md){ .md-button }

Pre-release. Two maintainers. MIT licence. [GitHub](https://github.com/selfhosted-agents/openassist).

</div>

<div class="grid cards" markdown>

-   :material-rocket-launch-outline:{ .lg .middle } **[Start](get-started/install.md)**

    ---

    [Install](get-started/install.md), [first run](get-started/first-run.md), the [FAQ](project/faq.md), how it
    [compares](project/compare.md), [what is proven](project/status.md).

-   :material-chat-processing-outline:{ .lg .middle } **[Using it](manual/README.md)**

    ---

    [Chat](manual/chat.md), [approvals](manual/approvals.md), [memory](manual/memory.md),
    [connectors](manual/plugins.md), [Discord and Telegram](manual/discord.md).

-   :material-server-outline:{ .lg .middle } **[Running it](running/README.md)**

    ---

    [Update](get-started/update.md), [backup](running/backup-restore.md), [remote access](running/remote-access.md),
    [troubleshooting](running/troubleshooting.md).

-   :material-shield-lock-outline:{ .lg .middle } **[Security](security.md)**

    ---

    The [security model](security.md), every attack and its [status](reference/security-coverage.md), and how to
    [report one](project/security.md).

-   :material-book-open-variant:{ .lg .middle } **[Reference](reference/cli.md)**

    ---

    [Command line](reference/cli.md), [data map](reference/data-map.md), [glossary](glossary.md).

-   :material-source-branch:{ .lg .middle } **[Developers](how-it-works.md)**

    ---

    [How it works](how-it-works.md), [extending](extending.md), [contributing](project/contributing.md),
    [decisions](decisions.md), [design specs](design-specs.md).

</div>

![A web page tells the assistant to delete the workspace; a card shows the exact command, the owner says no, and nothing runs.](assets/demo.gif)

## Ask it things like

- "Read `~/notes/trip.md` and summarise it." (a folder you granted)
- "Search the web for the opening hours of the city library and tell me where you found them."
- "Remember that my passport expires in March." Then, in a new chat: "When does my passport expire?"
- "Plan a weekend in Lisbon in three steps, and research each step on the web."

Used live: files, web search, memory, plans and approval cards. [Status](project/status.md) says how well each feature
is proven.

## The approach

OpenAssist assumes the model can be fooled and takes away what a fooled model would need
([how it works](how-it-works.md#the-approach)):

<div class="grid cards" markdown>

-   :material-safe-square-outline:{ .lg .middle } **No keys**

    ---

    The model's process holds no API key; the vault adds it on the way out.

-   :material-router-network:{ .lg .middle } **No way out**

    ---

    Model calls, connectors and page fetches leave through a proxy that reaches only listed hosts; the console's notification and vulnerability-feed calls are the one exception (rt-36).

-   :material-gavel:{ .lg .middle } **A separate decider**

    ---

    A separate process rules on every tool call. If it cannot be reached, the answer is no.

-   :material-gesture-tap-button:{ .lg .middle } **You see the exact action**

    ---

    A risky call becomes a card with the exact command, URL or message; your tap approves that action alone.

-   :material-package-variant-closed:{ .lg .middle } **Untrusted code runs where there is nothing to steal**

    ---

    Shell has no network and no keys; each connector has its own container.

</div>

!!! warning "Honest limits"

    The boundary is Docker containers on a shared kernel, and a kernel or Docker escape defeats it. Some controls are
    heuristics. Installed from source on a clean Linux VM and from a release on macOS; community-tested through
    [WSL2](get-started/install.md#on-windows-community-tested) on Windows. Read
    [the security model](security.md) and [Status](project/status.md) before you trust it with anything.
