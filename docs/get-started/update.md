---
title: Update and uninstall
description: Update a running install, roll back a bad update, or remove OpenAssist.
---

# Update and uninstall

Run `./install.sh update` in the install's folder. It keeps your data and waits for running turns.

## Update

```sh
./install.sh update
./install.sh update --now    # does not wait
./install.sh doctor          # afterwards
```

In order, the update:

1. records the running commit and, once a newer one exists, keeps the running images under `:rollback-<project>` (IDs in
   `.release-previous-images`) so a prune cannot remove them;
2. pulls (`git pull --ff-only`) and builds while the old version keeps serving;
3. waits until no turn or task runs, at most 10 minutes, then goes on anyway;
4. stops the agent, then the rest, and copies the state database with SQLite's backup call;
5. starts the new version, which migrates the database, and waits for every service to report healthy.

!!! note "Chat is down only between steps 4 and 5"

    A running turn finishes or stops with a sentence; a run waiting on your card is untouched;
    a message sent during the restart is told to send it again in a minute.

**An install from a release** moves to the newest release (never an older one; `OPENASSIST_VERSION=X.Y.Z` names one),
checks the bundle against `SHA256SUMS` and pulls its images instead of building.

`git pull && ./install.sh` works but takes no copy and cannot roll back.

## If the new version is not healthy

The update does this by itself: it stops the new version, puts back the commit, the recorded images and the
database copy (every approval the new version spent stays spent), starts the old version and names the step that
failed. Its logs are in `<OPENASSIST_HOME>/logs/<project>/last/` (`~/.openassist` as shipped). Rollback reaches back one update.

A compose file naming a volume the installer does not know is refused before anything stops.
A broker refuses a data file newer than it knows: if an update raises one's version (the rooms journal, `rooms.db`, is
at 10), copy it first; to roll back, stop the stack and put the copy back.

## Uninstall

!!! danger "Only one command deletes your vault"

    `docker compose down` stops the stack and keeps everything. `docker compose down -v` also deletes your notes and the
    vault with the only copy of its key.

1. **Keep what you want.** Run a [backup](../running/backup-restore.md) and copy it off the machine.
2. **Stop it:** `docker compose down` in the install's folder (`~/openassist` for a release). If you are sure,
   delete the data too: `docker compose down -v`.
3. **Delete the images:** `docker image rm openassist:local openassist-gateway:local openassist-smokescreen:local`
   and the three `:rollback-<project>` tags (and any older `:previous`). A release install's `ghcr.io/selfhosted-agents/*` images (`docker image ls
   'ghcr.io/selfhosted-agents/*'`): remove each by ID.
4. **Delete what the installer wrote outside that folder:** `~/.openassist` holds the services' credentials, backups and
   logs. A backup in it is encrypted; delete it only when you do not need it.
5. **Delete the folder:** the checkout, or `~/openassist` for a release.

Nothing else is installed on the host: no service, no cron job, no package.
