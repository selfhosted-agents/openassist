---
title: Update and uninstall
description: Move a running install to the newest version without losing data, roll back a bad one, or remove OpenAssist.
---

# Update and uninstall

To update, run `./install.sh update` in the install's folder. It keeps your data, waits for running turns, and puts the
old version back by itself if the new one does not come up healthy. To remove OpenAssist, jump to [Uninstall](#uninstall).

## Update

```sh
./install.sh update          # waits up to 10 minutes for running turns and tasks
./install.sh update --now    # does not wait
./install.sh doctor          # afterwards
```

In order, the update:

1. records the running commit and keeps the running images as `:previous`;
2. pulls (`git pull --ff-only`) and builds while the old version keeps serving;
3. waits until no turn or task runs, at most 10 minutes, then goes on anyway;
4. stops the agent, then the rest, and copies the state database with SQLite's backup call;
5. starts the new version, which migrates the database, and waits for every service to report healthy.

!!! note "Chat is down only between steps 4 and 5"

    The build is outside that window. A turn that was running finishes or stops with a sentence; a run waiting on your
    card is untouched and the card is still there afterwards. A message sent during the restart says "The assistant is
    restarting for an update, so this did not start and nothing ran. Send it again in a minute."

**An install from a release** does the same with a release in place of a commit: it moves to the newest release
(never an older one; `OPENASSIST_VERSION=X.Y.Z` names one), checks the bundle against `SHA256SUMS`, and pulls its
images instead of building.

`git pull && ./install.sh` also works and keeps credentials and the vault, but it stops nothing cleanly, takes no copy
and has no way back. Prefer `update`.

## If the new version is not healthy

The update does this by itself: it stops the new version, puts back the commit, the `:previous` images and the
database copy, keeps spent every approval the new version spent, starts the old version and names the step that
failed. The failed version's logs are in `~/.openassist/logs/<project>/last/`. Rollback reaches back one update.

A new version may write only `state` (put back from the copy), `policy`, `audit` and the rooms broker's journal
(append-only, kept). An update whose compose file names a volume the installer does not know is refused before
anything stops.

**Data files that a version raised.** A broker refuses a data file newer than it knows. The rooms journal (`rooms.db` on
the rooms broker's volume) is at version 10. If an update raises a data file's version, copy the file before updating;
to roll back, stop the stack and put the copy back.

## Uninstall

!!! danger "Only one command deletes your vault"

    `docker compose down` stops the stack and keeps everything. `docker compose down -v` also deletes the volumes: your
    notes, and the vault with the only copy of its key. Use it only when you mean to remove everything.

1. **Keep what you want.** Run a [backup](../running/backup-restore.md) and copy the file off the machine, or copy the
   notes out of **Memory**.
2. **Stop it:** `docker compose down` in the install's folder (`~/openassist` for a release).
3. **Delete the data**, only if you are sure: `docker compose down -v` there.
4. **Delete the images:** `docker image rm openassist:local openassist-gateway:local openassist-smokescreen:local`
   (and the `:previous` tags after an update). A release install pulled `ghcr.io/selfhosted-agents/*` images:
   `docker image ls 'ghcr.io/selfhosted-agents/*'` lists them; remove each by image ID.
5. **Delete what the installer wrote outside that folder:** the folder `~/.openassist` holds the services'
   credentials, backups and logs. A backup in it is encrypted; delete it only when you do not need it.
6. **Delete the folder:** the checkout, or `~/openassist` for a release.

Nothing else is installed on the host: no service, no cron job, no package.
