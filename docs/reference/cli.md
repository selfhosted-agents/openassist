---
title: Command line
description: Every user-facing command of install.sh, make and the openassist tool, with its flags.
---

# Command line

`./install.sh` and the `deploy/` scripts run on the host, in the install's folder (`~/openassist` for a release).

## `./install.sh`

A release installs with `curl -fsSL https://github.com/selfhosted-agents/openassist/releases/latest/download/install.sh | bash`,
which unpacks the checked bundle into `~/openassist` and runs its `./install.sh`.

| Command | Does |
|---|---|
| `./install.sh` | checks Docker, Compose, memory, disk and the console's port; mints credentials; pulls the images (a checkout builds them); starts the stack, waits until it is healthy and runs the doctor. Safe to run again: it keeps credentials, vault and data. |
| `./install.sh doctor` | checks a running install and prints one fix per problem; exits 1 on any FAIL. Needs only `python3`. |
| `./install.sh logs [service]` | follows the stack's logs, the last 100 lines first. Ctrl-C stops watching, not the stack. |
| `./install.sh update [--now]` | moves a running install to the newest release (a checkout: commit), or puts it back as it was. `--now` does not wait for running turns (otherwise up to 10 minutes). |
| `./install.sh --help` | the header of the script. |

Environment: `OPENASSIST_VERSION=X.Y.Z` names the release to install or update to; `OPENASSIST_DIR` the folder;
`OPENASSIST_REPO_URL=<git url> bash install.sh` clones into `./openassist`, or `OPENASSIST_DIR`;
`OPENASSIST_PORT` the console's published port (8080; kept in `.env` for the doctor and later runs); `OPENASSIST_HOME` the
one root of `env/`, `backups/` and `logs/` (`~/.openassist`), which `OPENASSIST_BACKUP_DIR` and `OPENASSIST_LOG_DIR` still
override.

A second stack needs its own folder, home, project and port: `OPENASSIST_DIR=~/oa2 OPENASSIST_HOME=~/.oa2
COMPOSE_PROJECT_NAME=oa2 OPENASSIST_PORT=8081` for the install. Name the project in every later command
(`COMPOSE_PROJECT_NAME=oa2 ./install.sh doctor`, `docker compose -p oa2 down`, `OPENASSIST_PROJECT=oa2`).

## `deploy/` scripts and `make`

A release has no `make`; a checkout has a target for each script. They refuse until you name the stack with
`OPENASSIST_PROJECT=openassist`.

| Release or checkout | Checkout only | Does |
|---|---|---|
| `bash deploy/backup.sh` | `make backup` | one encrypted file of the four volumes into `$OPENASSIST_HOME/backups`; passphrase on standard input. [Backup and restore](../running/backup-restore.md) |
| `bash deploy/restore.sh <file>` | `make restore FILE=<path>` | puts a backup back over the four volumes; passphrase on standard input. |
| `bash deploy/reset.sh` | `make reset` | drops conversations, approvals, cost history, the search index, skills, reports and the decision ledger; keeps the vault, notes, rules, tasks (still on) and folder index. |

`make doctor` is `./install.sh doctor`; the other targets are for [contributors](../project/contributing.md).

## `openassist`

Inside the console: `docker compose exec console openassist <command>`; add `-T` when you pipe into it. Every command
takes `--help`.

| Command | Does |
|---|---|
| `doctor [--json]` | the Health page's rows, each with its fix |
| `env` | which instance this is: paths, ports, what it may do |
| `account [status\|create\|password]` | the sign-in account. `password` reads the new password from standard input; it signs out every browser. |
| `approve [id] [--deny] [-y]` | list pending approvals, or decide one. Needs `-y` to approve, and `--shown <fingerprint>` from the listing. |
| `resume <trace-id>` | continue a run that paused, hit a cap or crashed |
| `run "<task>"` | route and run one task from the terminal (`--tier`, `--dry-run`, `--explain`, `-v`) |
| `providers [list\|enrol\|test\|models\|forget\|chain] [slug]` | model providers. `test` makes one real, billed call and needs `--model`; `enrol --base-url` files an approval card for a new host. |
| `vault [status\|audit\|revoke]` | which credentials the machine holds and what touched them; `revoke` removes one |
| `connect [name] [--setup\|--disconnect]` | list, connect or disconnect an outside account, after reading what it may do |
| `plugins seed <name>` | install a checked connector (`--folder`, `--mode`, `--yes`) |
| `plugins install <source>` | install from `checked:`, `registry:` or `package:`, through the console's card |
| `plugins validate\|pack\|pin` | check, pack and pin a connector package you wrote, offline ([Extending](../extending.md)) |
| `memory search\|list\|reindex\|curate\|revert\|snapshot\|restore` | work on the notes folder: `restore` lists what it would change until you pass `--yes` |
| `memory import <folder>` | bring in notes; refuses a live instance without `--prod`; `--dry-run` writes nothing |
| `schedule [list\|status\|run <job>]` | what runs on its own, and what it did |
| `prompt-size [--json]` | a new chat's fixed prompt by section, in tokens |

The other subcommands (`serve`, `hostd`, `cell`, `runner`, `rooms`, `bridge`, `channels`, `migrate`, `update`) are the
stack's own processes.

## Exit codes

`./install.sh`, the `deploy/` scripts and `make` exit non-zero on a refusal; `openassist plugins` exits 0 done, 1 refused, 2 declined.
For scripts: [HTTP API](contracts/api.md).
