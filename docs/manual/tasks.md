---
last_reviewed: 2027-01-01
---

# Tasks

What this system does when you are not in the room. Your tasks come first, then the shipped jobs in four folding groups.
The header counts what is on and links to a failure.

A row is a name, one line on what it does, when it runs, and a switch. Tap the name for its page, the time to change it. A
grey dot means the last run finished, a hollow one that it has not run yet, red that it failed (the line says why), amber
that a step waits for your OK. A job you run by tap says "On tap" and has a play button.

A missed occurrence appears exactly once, as a skip. It never becomes a burst of catch-up runs when the machine wakes up.

Shipped jobs are declared in `config/schedule.json`; a file that will not parse shows its error in red, never an empty list.

A typed "remind me to …" is a reminder: it starts on, runs no model and shows in Today.

A new task asks which model runs it: any you have set up, on this machine or not. A task no model can run stays off, and its
switch says why.

## when it looks wrong

- **A hollow dot, but its time has passed** — check whether it is switched off.
