---
title: Roadmap
description: What is being worked on now, what comes next and what is a known gap, with a link to each issue. No dates.
---

# Roadmap

What the maintainer is doing, in what order. One person maintains this in their own time, so there are **no dates**:
a group says what comes before what, not when. What is built and how well it is proven today: [Status](status.md).
Each item links to its issue; add a thumbs-up or a use case there, or ask in
[Discussions](https://github.com/selfhosted-agents/openassist/discussions).

## Now

- **A restore tried on a clean machine,** and a backup that cannot fail on a running stack. [#4](https://github.com/selfhosted-agents/openassist/issues/4), [#34](https://github.com/selfhosted-agents/openassist/issues/34)
- **No open critical attack:** the vault refuses a model you did not choose. [#36](https://github.com/selfhosted-agents/openassist/issues/36)
- **A merge gate a PR cannot steer,** and a PR that runs its own area's tests. [#32](https://github.com/selfhosted-agents/openassist/issues/32), [#33](https://github.com/selfhosted-agents/openassist/issues/33)
- **Live proof for what only tests hold** ([Status](status.md)): mail, calendar, Telegram, Discord, a phone. [#38](https://github.com/selfhosted-agents/openassist/issues/38)

## Next

- **Scheduled tests:** the journey, the UI, an upgrade from the last release, the fuzzers and arm64. [#9](https://github.com/selfhosted-agents/openassist/issues/9)
- **The release trust chain:** the install checks the build attestation. [#24](https://github.com/selfhosted-agents/openassist/issues/24)
- **Every screen in the docs,** and a cleaner demo. [#37](https://github.com/selfhosted-agents/openassist/issues/37)
- **Visible dependency fixes,** and Node 24. [#10](https://github.com/selfhosted-agents/openassist/issues/10), [#28](https://github.com/selfhosted-agents/openassist/issues/28)
- **An organisation profile** and a way in for contributors. [#11](https://github.com/selfhosted-agents/openassist/issues/11)
- **Approve a card from your phone.** [#39](https://github.com/selfhosted-agents/openassist/issues/39)

## Later

Known gaps. They are listed so you can plan around them, not promised.

- **Checked Home Assistant and Proxmox plugins,** each reaching one LAN host. [#40](https://github.com/selfhosted-agents/openassist/issues/40)
- **Import memory** from another assistant. [#41](https://github.com/selfhosted-agents/openassist/issues/41)
- **Google without your own OAuth client.** [#42](https://github.com/selfhosted-agents/openassist/issues/42)
- **A light install.** Fewer long-running containers; today there are twelve.
- **Windows walked on a clean machine.**
- **Fewer password prompts** on a first day.
- **Scheduled and off-machine backups,** and a restore from the browser.
- **Crash resume:** a run a crash or restart stopped stays stopped today.
- **More than one user, and passkeys.**
- **Closing the open security rows:** the generated [coverage page](../reference/security-coverage.md) lists each
  with its status.
