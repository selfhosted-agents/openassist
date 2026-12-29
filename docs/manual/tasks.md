---
last_reviewed: 2026-09-28
---

# Tasks

What this system does when you are not in the room. One table:

| column | what it says |
|---|---|
| name | the job, and what it does |
| schedule | when it fires — one plain sentence in your timezone, like "every day at 06:05 UTC" |
| last run | when it last fired, and whether it ran, failed, or was skipped |
| next run | when it fires next |
| may do unattended | what the job may do without asking you first |
| on | the switch — beside the schedule, the last firing and what it did, which is the evidence you are deciding on |

A missed occurrence appears exactly once, as a skip. It never becomes a burst of
catch-up runs when the machine wakes up.

Shipped jobs are declared in `config/schedule.json`. A file that will not parse shows its parse error in red, never
an empty list.

## when it looks wrong

- **A job says "never run" but its time has passed** — check whether it is switched off.
- **Every row is empty** — nothing has fired yet on this instance.
- Approvals raised by these jobs appear in the approval sheet above the composer in Chat, not here.
