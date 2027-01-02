---
last_reviewed: 2026-09-28
---

# Tasks

What this system does when you are not in the room. One table:

| column | what it says |
|---|---|
| name | the job, and what it does |
| schedule | when it fires, in one plain sentence |
| last run | when it last fired, and how it ended |
| next run | when it fires next |
| may do unattended | what it may do unasked |
| on | the switch, beside the evidence you are deciding on |

A missed occurrence appears exactly once, as a skip. It never becomes a burst of
catch-up runs when the machine wakes up.

Shipped jobs are declared in `config/schedule.json`. A file that will not parse shows its error in red, never
an empty list.

A typed "remind me to …" is a reminder: it starts on, runs no model and shows in Today.

A new task asks which model runs it: any you have set up, on this machine or not. A task no model can run stays off, and its
switch says why.

## when it looks wrong

- **A job says "never run" but its time has passed** — check whether it is switched off.
- **Every row is empty** — nothing has fired yet on this instance.
