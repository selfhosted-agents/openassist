---
title: Roadmap
description: What is being worked on now, what comes next and what is a known gap, with a link to each issue. No dates.
---

# Roadmap

One person maintains this in their own time, so there are **no dates**. What is proven today: [Status](status.md).
Add a thumbs-up or a use case on an item's issue, or ask in
[Discussions](https://github.com/selfhosted-agents/openassist/discussions).

## Now

- **A restore tried on a clean machine.** [#4](https://github.com/selfhosted-agents/openassist/issues/4)
- **The phone app** ([design](../specs/phone.md)): phone layout, card push, passkeys. Try it now:
  [remote access](../running/remote-access.md#tailscale), then Add to Home Screen.
  [#74](https://github.com/selfhosted-agents/openassist/issues/74), [#39](https://github.com/selfhosted-agents/openassist/issues/39)
- **Live proof for what only tests hold:** mail, calendar, Telegram, Discord, a phone. [#38](https://github.com/selfhosted-agents/openassist/issues/38)

## Next

- **Scheduled tests:** an upgrade from the last release, and arm64 (the weekly run on master has the rest). [#9](https://github.com/selfhosted-agents/openassist/issues/9)
- **The release trust chain:** the install checks the build attestation. [#24](https://github.com/selfhosted-agents/openassist/issues/24)
- **Every screen in the docs,** and a cleaner demo. [#37](https://github.com/selfhosted-agents/openassist/issues/37)
- **An organisation profile** and a way in for contributors. [#11](https://github.com/selfhosted-agents/openassist/issues/11)

## Later

Known gaps. They are listed so you can plan around them, not promised.

- **Checked Home Assistant and Proxmox connectors,** each reaching one LAN host. [#40](https://github.com/selfhosted-agents/openassist/issues/40)
- **Import memory** from another assistant. [#41](https://github.com/selfhosted-agents/openassist/issues/41)
- **Google without your own OAuth client.** [#42](https://github.com/selfhosted-agents/openassist/issues/42)
- **A light install.** Fewer long-running containers; today there are twelve.
- **Windows walked on a clean machine.**
- **Fewer password prompts** on a first day.
- **Scheduled and off-machine backups,** and a restore from the browser.
- **Crash resume:** a run a crash or restart stopped stays stopped today.
- **More than one user.**
- **Closing the open security rows:** the generated [coverage page](../reference/security-coverage.md) lists each
  with its status.
