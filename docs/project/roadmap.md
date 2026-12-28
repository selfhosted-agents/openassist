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

- **A first release with a one-line install.** A tagged `v0.1.0`, with published images and a `curl` install, so you
  download OpenAssist instead of building twelve containers from source.
  [#3](https://github.com/selfhosted-agents/openassist/issues/3),
  [#14](https://github.com/selfhosted-agents/openassist/issues/14)
- **A restore tried on a clean machine.** Backup is used live; restore is held by tests only.
  [#4](https://github.com/selfhosted-agents/openassist/issues/4)
- **A demo GIF and screenshots** on the README and the docs home.
  [#1](https://github.com/selfhosted-agents/openassist/issues/1),
  [#7](https://github.com/selfhosted-agents/openassist/issues/7)

## Next

- **Scheduled journey tests,** so a break in the install or the walls shows up without anyone running them.
  [#9](https://github.com/selfhosted-agents/openassist/issues/9)
- **Visible dependency fixes:** dependency updates that show up in the open.
  [#10](https://github.com/selfhosted-agents/openassist/issues/10)
- **An organisation profile** on GitHub.
  [#11](https://github.com/selfhosted-agents/openassist/issues/11)
- **Remote access walked on a real tailnet and phone,** so [that guide](../running/remote-access.md) moves from
  tests to live.
  [#5](https://github.com/selfhosted-agents/openassist/issues/5)
- **Live proof for the features that only tests hold:** plugins, the Discord and Telegram channels, and mail and
  calendar through the Google Workspace plugin. Each row of [Status](status.md) that says *tests* is an item here.

## Later

Known gaps. They are listed so you can plan around them, not promised.

- **A light install.** Fewer long-running containers; today there are twelve.
- **Windows and macOS walked on a clean machine.** Only a clean Linux VM has been.
- **Fewer password prompts** on a first day.
- **Scheduled and off-machine backups,** and a restore from the browser.
- **Crash resume:** a run a crash or restart stopped stays stopped today.
- **More than one user, and passkeys.**
- **Closing the open security rows:** the generated [coverage page](../reference/security-coverage.md) lists each
  with its status.
