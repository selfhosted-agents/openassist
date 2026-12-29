# Operating

For the owner running OpenAssist on their own machine: every command that keeps it alive, where each is explained, and
the recovery steps that have no page of their own. What is proven where: [`STATUS.md`](../STATUS.md). Why the pieces
are split the way they are: [security](security.md).

You run it yourself, so there is nobody to call. Your notes and the only copy of your keys live on your machine, and a
careless command can delete them. Every command that could hit the wrong stack refuses until you name the project
(`OPENASSIST_PROJECT=openassist`).

## The lifecycle

| To | Run | Read |
|---|---|---|
| Install | the `curl` line (a release), or `./install.sh` (a checkout) | [Install](get-started/install.md) |
| Check it | `./install.sh doctor` | [Doctor and troubleshooting](running/troubleshooting.md) |
| Update, roll back | `./install.sh update` | [Update and uninstall](get-started/update.md) |
| Back up, restore | `bash deploy/backup.sh`, `bash deploy/restore.sh` | [Backup and restore](running/backup-restore.md) |
| Reach it from a phone | `tailscale serve`, an SSH tunnel | [Remote access](running/remote-access.md) |
| Change a limit | edit `config/policy.json` in a source checkout, then `./install.sh` | [Configuration](running/configuration.md) |
| Start clean | `bash deploy/reset.sh` | [Reset](#reset) |
| Stop | `docker compose down` (never `-v`) | [Uninstall](get-started/update.md#uninstall) |

Run these from the install's folder (`~/openassist` for a release). Every command and flag:
[Command line](reference/cli.md).

## What a host must provide

- Docker with Compose 2.20 or later, `curl` and `tar` (`git` for a source install, `python3` for the doctor); 4 GiB of
  memory for Docker (the installer warns under 6), 4 GiB of free disk (warns under 10), and port 8080 free.
- A Linux kernel that gives a container an internal network with no route off the machine, a container with no
  network at all, read-only root filesystems and separate user ids. Docker on Linux provides these; on a Mac the
  containers run in Docker Desktop's Linux VM. The security claims rest on these four properties.

**Proof:** a source install is live on a clean Linux VM and a release install on macOS (Apple silicon, Docker
Desktop). Not tried on Windows.

## Reset

`OPENASSIST_PROJECT=openassist bash deploy/reset.sh` (`make reset` in a source checkout) drops conversations,
approvals, cost history, the search index, tasks you wrote, installed skills, reports and the decision ledger. It keeps
the vault (with its spend ledger), your notes and their undo history, the rules you approved and the index of your
folders. **Proof:** tests on a throwaway stack.

## Forgotten password

Prove you own the machine:

```sh
printf %s "$NEW_PASSWORD" | docker compose exec -T console openassist account password
```

It signs out every browser. **Proof:** tests.

## A cut custody trail

The vault writes a hash-chained line for every read and write of a key. If that trail is deleted or emptied while
the vault runs, the vault refuses every call that would add a line, answering `vault-audit-unavailable`, rather
than start a fresh chain that hides the cut. To recover, in order:

1. Leave what is left of the trail where it is; delete nothing.
2. If you hold a copy, put it back as `vault.jsonl` in the vault's audit folder (`/secrets/vault.jsonl` in the
   container). The next line chains onto its end.
3. With no copy, `docker compose restart vault` begins a new chain on purpose. The console's anchor reports the old
   chain as `truncated` until a reset drops the anchor.

The check lives in the running process: after a restart, only the anchor still names the cut. **Proof:** tests.

## Not built

- **Scheduled or off-machine backups:** a backup runs only when you run it.
- **Restore from the browser**, and a restore tried on a real install.
- **Downgrade** past the last update: a rollback reaches back one.
- **Crash resume:** a run a crash or a restart stopped stays stopped; ask again.
- **More than one user**, and passkeys.

## Why this shape

Data is split by writer so that the agent, which a page can steer, cannot reach the vault, the ledger or the undo
history. That same split is what makes backup small: four volumes are the install, and the rest can be dropped.
Scripts run on the machine rather than in the browser because a restore writes over the folders the console reads.

## What it costs you

- A heavier install: twelve long-running containers.
- Backups are manual and need a passphrase you must not lose.
- Upgrades roll back one update; a backup is your rollback for notes and keys, not for chats.
- Everything assumes one owner on one machine.
