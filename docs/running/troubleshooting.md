---
title: Doctor and troubleshooting
description: Find out what is wrong with a running install, fix the common failures, and ask for help with the right facts.
---

# Doctor and troubleshooting

When something does not work, run `./install.sh doctor` first. It checks the machine and the stack, prints OK, WARN or
FAIL for each check, and gives one line to run or change for anything short of OK.

## Check health

- **`./install.sh doctor`** (`make doctor` in a checkout) runs on the host and needs only `python3`. It checks Docker,
  memory, disk, the port, the containers, the runner's key, the host address, the model and its context window, and the
  provider endpoints, then prints the Health page's rows. It exits non-zero on any FAIL.
- **Settings > Health** shows one row per thing the assistant relies on: the main services, the scheduler, the model
  for each role, memory search, each connector, each chat channel, free disk and the age of your last backup. Most rows
  that are not OK carry a fix. A check that could not run reads "Not known", never OK.
- **`docker compose exec console openassist doctor`** prints the same rows from inside the console.
- **Activity > Full record** shows the decision ledger's hash-chain check from the daily run; a break names where.

## Common problems

| You see | Fix |
|---|---|
| Docker "is not running" | Mac: start Docker Desktop or OrbStack and wait until it says running. Linux: `sudo systemctl start docker`. |
| "this user cannot reach Docker" | Linux: `sudo usermod -aG docker $USER`, then log out and in. |
| Something else holds port 8080 | Stop it, or publish the console on another port: `OPENASSIST_PORT=8081 ./install.sh` (kept in `.env`). A second stack needs a port of its own. |
| Memory or disk FAIL | Give Docker 6 GiB (Docker Desktop settings); `docker system prune` frees disk. Never add `--volumes`. |
| Connectors will not start (Linux) | `OPENASSIST_DOCKER_GID` is missing from `.env` ([Install](../get-started/install.md#on-linux)); then `docker compose up -d rooms`. |
| "no key enrolled and no Ollama" | Add a model: [First run](../get-started/first-run.md#3-add-a-model). |
| Ollama is not reached | The doctor prints the exact fix for your platform. On Linux it must listen on the Docker bridge: [Install](../get-started/install.md#on-linux). |
| Chat is refused: "less room than a chat turn needs" | Give Ollama a larger context (`OLLAMA_CONTEXT_LENGTH=32768`, as in [Install](../get-started/install.md#on-linux)); the doctor prints its own fix. |
| The runner holds another key than `.env`, or none | `docker compose up -d --wait runner`, then run the doctor again. |
| A page answers `400 foreign_host` | You reached the console by a name it was not told: [Remote access](remote-access.md). |
| Forgot the password | [Forgotten password](README.md#forgotten-password). |
| An update failed | It rolled itself back; read [Update](../get-started/update.md#if-the-new-version-is-not-healthy). |
| A card you wanted has gone | It closed unanswered (six hours as shipped) and counts as a refusal. Ask again. |

## Logs

- **What the assistant did** is in Activity: every tool call with the rule that decided it, every chat and task run,
  and the full record, exportable as CSV.
- **Container logs:** `./install.sh logs [service]` follows them (`docker compose logs --tail 50 <service>` prints the
  last 50). Docker keeps up to 30 MB per container. A container's log goes with it, so the installer and the restore
  first copy every container's log, gzipped, into `<OPENASSIST_HOME>/logs/<project>/last/` (`~/.openassist` as shipped),
  and the one before into `before/`. That folder is owner-only because logs can quote your notes and addresses.
  Docker's logging drivers can ship logs to your own system (Loki, syslog); that is out of scope here.

## Start over, or recover

- **Start clean, keep what matters:** `cd ~/openassist && OPENASSIST_PROJECT=openassist bash deploy/reset.sh`
  ([Running it](README.md#reset)).
- **Restore:** [Backup and restore](backup-restore.md).
- **A cut custody trail** (`vault-audit-unavailable`): [Running it](README.md#a-cut-custody-trail).

## Ask for help

Ask in [Discussions](https://github.com/selfhosted-agents/openassist/discussions); file a bug on the issue form
([`SUPPORT.md`](../../SUPPORT.md) says which). Include the doctor's output, `cat ~/openassist/VERSION` (a release
install) and `docker compose exec console openassist env`. Read a log before you paste it: it can quote your notes. Never paste a key, a passphrase or a backup file.

**Proof:** tests.
