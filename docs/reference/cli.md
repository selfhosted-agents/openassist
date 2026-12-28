---
title: Command line
description: Every user-facing command of install.sh, make and the openassist tool, with its flags.
---

# Command line

What you type to install, check, update, back up and drive an instance. Three tools: `./install.sh` and `make` on the
host, in your checkout, and `openassist` inside the console container.

## `./install.sh`

| Command | Does |
|---|---|
| `./install.sh` | checks Docker, Compose, memory, disk and port 8080; mints the services' credentials under `~/.openassist`; builds the images; starts the stack and waits until it is healthy; runs the doctor. Safe to run again: it keeps credentials, vault and data. |
| `./install.sh doctor` | checks a running install and prints one fix per problem; exits 1 on any FAIL. Needs only `python3`. |
| `./install.sh update [--now]` | moves a running install to the newest commit, or puts it back as it was. `--now` does not wait for running turns (it waits up to 10 minutes otherwise). |
| `./install.sh --help` | the header of the script. |

Environment: `OPENASSIST_REPO_URL=<git url> bash install.sh` clones into `./openassist` when run outside a checkout
(`OPENASSIST_DIR` names another folder); `COMPOSE_PROJECT_NAME=<name>` makes a second stack (it still needs port 8080
free); `OPENASSIST_HOME` moves the credentials folder from `~/.openassist`.

## `make`

Run in the checkout. The commands that touch data refuse until you name the stack with `OPENASSIST_PROJECT=openassist`
(`docker compose ls` lists projects).

| Command | Does |
|---|---|
| `make doctor` | the same as `./install.sh doctor`; `PROJECT=<name>` picks a Compose project. |
| `make backup` | one encrypted file of the four volumes into `~/.openassist/backups`; passphrase on standard input. [Backup and restore](../running/backup-restore.md) |
| `make restore FILE=<path>` | puts a backup back over the four volumes; passphrase on standard input. |
| `make reset` | drops conversations, approvals, cost history, the search index, tasks you wrote, skills, reports and the decision ledger; keeps the vault, notes, rules and folder index. |

`make serve`, `make build`, `make check`, `make test` and the rest are for [contributors](../project/contributing.md).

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
| `plugins seed <name>` | install a checked plugin (`--folder`, `--mode`, `--yes`) |
| `plugins install <source>` | install from `checked:`, `registry:` or `package:`, through the console's card |
| `plugins validate\|pack\|pin` | check, pack and pin a plugin package you wrote, offline ([Extending](../extending.md)) |
| `memory search\|list\|reindex\|curate\|revert\|snapshot\|restore` | work on the notes folder: `restore` lists what it would change until you pass `--yes` |
| `memory import <folder>` | bring in notes; refuses a live instance without `--prod`; `--dry-run` writes nothing |
| `schedule [list\|status\|run <job>]` | what runs on its own, and what it did |
| `prompt-size [--json]` | a new chat's fixed prompt by section, in tokens |

The other subcommands (`serve`, `hostd`, `cell`, `runner`, `rooms`, `bridge`, `channels`, `migrate`, `update`) start
or serve the stack's own processes. The compose file runs them; you do not.

## Exit codes

`./install.sh` and `make` targets exit non-zero on a refusal. `openassist plugins` exits 0 done, 1 refused, 2 declined.
The HTTP API a script may call: [HTTP API](contracts/api.md).
