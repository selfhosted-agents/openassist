# Operating

For the owner running OpenAssist on their own machine. What is proven where: [`STATUS.md`](../STATUS.md). Why the
pieces are split the way they are: [security](security.md).

## The problem

You run it yourself, so there is nobody to call. Your notes and the only copy of your keys live on your machine,
and a careless command can delete them. You need to install it, know whether it works, keep a copy you can put
back, and upgrade without losing anything.

## The approach

One Docker Compose stack, with your data on named volumes split by which service may write them. A short set of
commands covers the lifecycle: `./install.sh` to install, `./install.sh update` to upgrade, a doctor and a Health page to check it,
`make backup` and `make restore` for the four volumes that cannot be rebuilt, and `make reset` to start clean
while keeping what matters. Every command that could hit the wrong stack refuses until you name the project.

## What a host must provide

- Docker with Compose 2.20 or later, `git` and `python3`.
- 4 GiB of memory for Docker (the installer warns under 6; the containers' limits add to about 6), 4 GiB of free
  disk (warns under 10; a local model needs its own room), and port 8080 free.
- A Linux kernel that gives a container an internal network with no route off the machine, a container with no
  network at all, read-only root filesystems and separate user ids. Docker on Linux provides these; on a Mac the containers run in
  Docker Desktop's Linux VM. The security claims rest on these four properties.

## Install

```sh
git clone https://github.com/selfhosted-agents/openassist.git && cd openassist
./install.sh
```

The installer checks the machine, mints each service's own credential under `~/.openassist` (kept if it exists),
builds the images from source, writes the host's address for the vault's proxy into `.env`, starts the stack and
waits until every service reports healthy, then runs the doctor. Open <http://127.0.0.1:8080>: the first screen
makes your account. Then add a model in Settings.

The console listens on loopback only. To reach it from another device, use a tailnet or a TLS proxy you run;
plain HTTP on a LAN shows your password.

**Proof:** live on a clean Linux VM. Not tried on Windows or macOS.

## Where your data lives

```mermaid
flowchart LR
    CONSOLE[console] --> MEMORY[(memory<br/>your notes, as files)]
    CONSOLE --> MEMWRITE[(memwrite<br/>each note's undo history)]
    CONSOLE --> POLICY[(policy<br/>rules you approved, plugins)]
    VAULT[vault] --> SECRETS[(secrets<br/>keys, tokens, spend ledger:<br/>the ONLY copy)]
    CONSOLE --> STATE[(state<br/>chats, approvals, cost history, search index)]
    AGENT[agent] --> STATE
    SENTINEL[sentinel] --> AUDIT[(audit<br/>the decision ledger)]
    CONSOLE --> DERIVED[(anchor, file index,<br/>skills, documents)]
    classDef kept fill:#dff3e4,stroke:#2f7d4a,color:#000
    class MEMORY,MEMWRITE,POLICY,SECRETS kept
```

What to see: the four green volumes are what a backup carries, because nothing can rebuild them. The rest is
history (which `make reset` exists to drop) or derived from your files.

**Never run `docker compose down -v`.** The `-v` deletes the volumes, and with them the vault and its only key.
`docker compose down` alone stops the stack and keeps everything. Every volume, its owner and how long it keeps
data: the [data map](reference/data-map.md).

## Backup and restore

```mermaid
sequenceDiagram
    participant You
    participant B as make backup
    participant R as make restore
    participant S as The stack
    You->>B: project name; passphrase on standard input
    B->>S: read the four volumes, read-only, stack still up
    B-->>You: one encrypted file, owner-only, in ~/.openassist/backups
    You->>R: that file; passphrase on standard input
    R->>R: decrypt, list, check every member stays in its own volume
    R->>S: keep the logs, stop the stack
    R->>S: write the four back over what is there; clear parked calls
    R->>S: start, rebuild the search index
```

What to see: everything that can fail is checked while the stack is still running, so a wrong passphrase or a
damaged file changes nothing.

```sh
OPENASSIST_PROJECT=openassist make backup < passphrase.txt
OPENASSIST_PROJECT=openassist make restore FILE="$HOME/.openassist/backups/<name>.tar.enc" < passphrase.txt
```

- The file is encrypted with your passphrase (AES-256, the format `openssl enc` writes). Without the passphrase
  nobody can open it, including you.
- The passphrase is read from standard input, never from an argument or a variable, so no other process sees it.
- A restore writes over and never empties: a note or a key added since the backup survives.
- Two files are never backed up or restored: the client tokens and the job ledger. An older copy would revive a
  token you revoked or let a task run twice. Make new client tokens after restoring onto a new machine.
- Calls a task parked for your approval do not come back; the task parks again at its next run.

**From the browser**, Settings › Data makes the same file without the vault, because the console never
mounts it. It needs a folder you mount into the console service and name with `OPENASSIST_BACKUP_DIR`. The
browser can check a file opens with its passphrase, but the restore itself runs on the machine with the stack
down.

**Proof:** backup is live. Restore is held by tests on a throwaway stack (back up, take notes and a provider away,
restore, both come back); it has not been tried on a real install.

## Health

- **Settings › Health** shows one row per thing the assistant relies on: the main services, the scheduler, the model
  for each role, memory search, each plugin, each chat channel, free disk and the age of your last backup. Most rows
  that are not OK carry a fix. A check that
  could not run reads "Not known", never OK.
- **`./install.sh doctor`** (or `make doctor`) runs on the host and needs nothing but `python3`. It checks Docker,
  memory, disk, the port, the containers, leftover containers from an older version, the runner's key, the host
  address, the model and a local model's context window, the provider endpoints, and then prints the Health page's rows. It
  exits non-zero on any failure.
- **`openassist doctor`** inside the console container prints the Health page's rows.
- History › Full record shows the decision ledger's hash-chain check from the daily run; a break names where.

**Proof:** tests.

## Logs

- **What the assistant did** is in History: every tool call with the rule that decided it, every chat and task run,
  and the full record, exportable as CSV.
- **Container logs**: `docker compose logs --tail 50 <service>`. Docker keeps up to 30 MB per container. A
  container's log goes with it, so the installer and the restore first copy every container's log, gzipped, into
  `~/.openassist/logs/<project>/last/`, and the one before into `before/`. That folder is owner-only because logs
  can quote your notes and addresses.

**Proof:** tests.

## Upgrade

```sh
./install.sh update          # waits up to 10 minutes for running turns and tasks
./install.sh update --now    # does not wait
```

In order: it records the running commit and keeps the running images as `:previous`; pulls (`git pull --ff-only`) and
builds while the stack keeps serving; waits until no turn or task runs, at most 10 minutes, then goes on anyway (the
rows it reads are the agent's, so a compromised agent can delay an update, never stop it); stops the agent, then the
rest; copies the state database with SQLite's backup call into its own volume (`update/before-update.db`, mode 0600);
starts the new version, which migrates the database, and waits for every service to report healthy.

**An install from a release** does the same with a release in place of a commit: it finds the newest release (it
refuses one older than the one running; `OPENASSIST_VERSION=X.Y.Z ./install.sh update` names a release), checks its
bundle against `SHA256SUMS`, pulls its images, and on a failure puts back the previous release's files and `:previous`
images.

**The agent drains when it stops.** It refuses new turns, tasks and resumes with the reason `restarting` (the chat
says "The assistant is restarting for an update, so this did not start and nothing ran. Send it again in a
minute."), lets what runs finish for up to 60 s, then stops what is left as Stop does, at its next step, with
"Stopped: the assistant restarted for an update." A step that outlives that is closed when the agent next starts,
with the same sentence. A run waiting on your card is not touched: the card is still there after the update. Its
stop grace is 75 s.

**If the new version is not healthy,** the update stops it, puts back the commit, the `:previous` images and the
database copy, keeps spent every approval the new version spent (a spend only goes one way), starts the old version
and names the step that failed. A copy changed while the new version ran is refused. Rollback reaches back one update.

A new version's start may write only `state` (put back by the copy), `policy` (additive, kept), `audit` and the rooms
broker's `roomslog` (append-only, kept); an update whose new compose file names a volume the installer does not know
is refused before anything stops. The chat is down from the agent's stop until the stack is healthy; the build is
outside that window.

`git pull && ./install.sh` still works and keeps the credentials and the vault, but stops nothing cleanly, takes no
copy and has no way back.

**Proof:** tests of the drain on a fake clock and of the update's steps with stand-ins for `docker` and `git`; not yet
run on a real stack.

## Rolling back across a data-file version

A broker refuses a data file newer than it knows, so a rollback after an update that bumped one needs the pre-update copy of that file.

- **Rooms journal v10** (`rooms.db`, `core/rooms/adapters/journal.py`): adds only the `made` table, which an older broker never reads, yet a v9
  broker refuses the file ("newer than this broker's"). Before updating to a build with v10, copy `rooms.db` from the rooms broker's volume; to roll
  back, stop the stack and put that copy back (or set `PRAGMA user_version = 9` on the v10 file: the v9 broker opens it and leaves the `made`
  table alone, and the v10 migration only creates that table if it is missing, so the rows survive the round trip. They go stale meanwhile: an
  image the v9 broker pulls gets no `made` row, so the v10 broker keeps it on a remove, and a `made` row whose image the v9 broker removed is
  forgotten at the v10 broker's next list).

## Reset

`OPENASSIST_PROJECT=openassist make reset` drops conversations, approvals, cost history, the search index, tasks you wrote,
installed skills, reports and the decision ledger. It keeps the vault (with its spend ledger), your notes and their undo history, the rules you approved and the
index of your folders. **Proof:** tests on a throwaway stack.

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
   chain as `truncated` until `make reset` drops the anchor.

The check lives in the running process: after a restart, only the anchor still names the cut. **Proof:** tests.

## Not built

- **Scheduled or off-machine backups:** a backup runs only when you run it.
- **Restore from the browser**, and a restore tried on a real install.
- **Downgrade** past the last update, versioned releases and published images: you build from source what you pulled.
- **Crash resume:** a run a crash or a restart stopped stays stopped; ask again.
- **More than one user**, and passkeys.

## Why this shape

Data is split by writer so that the agent, which a page can steer, cannot reach the vault, the ledger or the undo
history. That same split is what makes backup small: four volumes are the install, and the rest can be dropped.
Scripts run on the machine rather than in the browser because a restore writes over the folders the console reads.

## What it costs you

- A heavier install: twelve long-running containers, built from source.
- Backups are manual and need a passphrase you must not lose.
- Upgrades have no rollback; a backup is your rollback for notes and keys, not for chats.
- Everything assumes one owner on one machine.
