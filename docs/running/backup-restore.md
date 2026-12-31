---
title: Backup and restore
description: What a backup holds, how to make one and put it back, and where your data lives.
---

# Backup and restore

A backup is one encrypted file holding the four things that cannot be rebuilt: your notes, each note's undo history,
the rules you approved and the vault with its only key. Make one before anything risky and after setting up. Copy it
off the machine: a backup on the disk that fails is not one.

!!! warning "A restore has not been tried on a real install"

    Backup is used live. Restore is held by tests on a throwaway stack (back up, take notes and a provider away,
    restore, both come back). A restore on a clean machine is on the [roadmap](../project/roadmap.md). Try yours on a
    spare machine first.

## Where your data lives

```mermaid
flowchart LR
    CONSOLE[console] --> MEMORY[(memory<br/>your notes, as files)]
    CONSOLE --> MEMWRITE[(memwrite<br/>each note's undo history)]
    CONSOLE --> POLICY[(policy<br/>rules you approved, connectors)]
    VAULT[vault] --> SECRETS[(secrets<br/>keys, tokens, spend ledger:<br/>the ONLY copy)]
    CONSOLE --> STATE[(state<br/>chats, approvals, cost history, search index)]
    AGENT[agent] --> STATE
    SENTINEL[sentinel] --> AUDIT[(audit<br/>the decision ledger)]
    CONSOLE --> DERIVED[(anchor, file index,<br/>skills, documents)]
    classDef kept stroke:#2e56e0,stroke-width:3px
    class MEMORY,MEMWRITE,POLICY,SECRETS kept
```

The four volumes drawn with a thick blue edge are what a backup carries, because nothing can rebuild them. The rest is history (a
[reset](README.md#reset) drops it) or derived from your files. Every volume, its owner and how long it keeps data:
the [data map](../reference/data-map.md).

Never run `docker compose down -v`: it deletes the volumes, the vault and its only key with them
([Running it](README.md)).

## Make a backup

```sh
cd ~/openassist
OPENASSIST_PROJECT=openassist bash deploy/backup.sh < passphrase.txt
```

- `passphrase.txt` holds your passphrase on one line. Make it `chmod 600` and delete it after. The script reads the
  passphrase from standard input, never an argument or variable.
- The file lands in `$OPENASSIST_HOME/backups` (`~/.openassist` as shipped; `OPENASSIST_BACKUP_DIR` names another), owner-only, encrypted with your passphrase (AES-256, the format
  `openssl enc` writes). **Without the passphrase nobody can open it, including you.**
- `OPENASSIST_PROJECT` is the Compose project, `openassist` unless you changed it (`docker compose ls`). The command
  refuses to run without it, so it cannot hit the wrong stack.
- In a source checkout, `make backup` and `make restore FILE=<path>` run the same scripts.
- The stack keeps running: the backup reads the volumes read-only and copies each database through SQLite.

**From the browser**, Settings > Data makes the same file without the vault, because the console never mounts it. It
writes to the same folder, so browser and script backups land together. The browser can check that a file opens with
its passphrase; the restore itself runs on the machine (the page gives the command).

## Restore

```sh
cd ~/openassist
OPENASSIST_PROJECT=openassist bash deploy/restore.sh "$HOME/.openassist/backups/<name>.tar.enc" < passphrase.txt
```

```mermaid
sequenceDiagram
    participant You
    participant R as restore.sh
    participant S as The stack
    You->>R: that file; passphrase on standard input
    R->>R: decrypt, list, check every member stays in its own volume
    R->>S: keep the logs, stop the stack
    R->>S: write the four back over what is there; clear parked calls
    R->>S: start, rebuild the search index
```

Everything that can fail is checked while the stack is still running, so a wrong passphrase or a damaged file changes
nothing. The script prints each phase; the start waits for every service to be healthy and can take minutes.

- **If the start fails**, the files are already back, and the script names each unhealthy service and the command to read its
  logs. Fix it, then run `docker compose -p <project> up -d --remove-orphans --wait`. If it says the index was not rebuilt, run
  `docker compose -p <project> exec -T console openassist memory reindex`, or notes are on disk but not in search. Running the
  restore again is safe.

- **To a new machine:** [install](../get-started/install.md) first, then restore into that stack.
- **A restore writes over and never empties:** a note or a key added since the backup survives.
- **Two files are never backed up:** the client tokens and the job ledger. An older copy would revive a token you
  revoked or let a task run twice. Make new client tokens after restoring onto a new machine.
- **Calls a task parked for your approval do not come back.** The task parks again at its next run.
- **Conversations are not in a backup.** They are history; a backup is your rollback for notes and keys, not chats.
