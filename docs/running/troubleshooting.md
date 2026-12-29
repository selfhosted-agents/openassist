---
title: Doctor and troubleshooting
description: Find out what is wrong with a running install, fix the common failures, and ask for help with the right facts.
---

# Doctor and troubleshooting

When something does not work, run `./install.sh doctor` first. It checks the machine and the stack, prints OK, WARN or
FAIL for each check, and gives one line to run or change for anything short of OK.

## Check health

- **`./install.sh doctor`** (`make doctor` in a checkout) runs on the host and needs nothing but `python3`. It checks
  Docker, memory, disk, the port, the containers, the runner's key, the host address, the model and a local model's
  context window, and the provider endpoints, then prints the Health page's rows. It exits non-zero on any FAIL, so a script can gate on it.
- **Settings > Health** shows one row per thing the assistant relies on: the main services, the scheduler, the model
  for each role, memory search, each plugin, each chat channel, free disk and the age of your last backup. Most rows
  that are not OK carry a fix. A check that could not run reads "Not known", never OK.
- **`docker compose exec console openassist doctor`** prints the same rows from inside the console.
- **History > Full record** shows the decision ledger's hash-chain check from the daily run; a break names where.

## Common problems

| You see | Fix |
|---|---|
| Docker "is not running" | Mac: start Docker Desktop or OrbStack and wait until it says running. Linux: `sudo systemctl start docker`. |
| "this user cannot reach Docker" | Linux: `sudo usermod -aG docker $USER`, then log out and in. |
| Something else holds port 8080 | Stop whatever uses it. The published port is fixed at 8080 and a second stack needs it free too. |
| Memory or disk FAIL | Give Docker 6 GiB (Docker Desktop settings); `docker system prune` frees disk. Never add `--volumes`. |
| Plugins will not start (Linux) | Set `OPENASSIST_DOCKER_GID` in `.env` to the Docker socket's group: `echo "OPENASSIST_DOCKER_GID=$(stat -c %g /var/run/docker.sock)" >> .env`, then `docker compose up -d rooms`. |
| "no key enrolled and no Ollama" | Add a model: [First run](../get-started/first-run.md#3-add-a-model). |
| Ollama is not reached | The doctor prints the exact fix for your platform. On Linux it must listen on the Docker bridge: [Install](../get-started/install.md#on-linux). |
| Chat is refused: "less room than a chat turn needs" | Give Ollama a larger context (`OLLAMA_CONTEXT_LENGTH=32768`, as in [Install](../get-started/install.md#on-linux)); the doctor prints its own fix. |
| The runner holds another key than `.env`, or none | `docker compose up -d --wait runner`, then run the doctor again. |
| A page answers `400 foreign_host` | You reached the console by a name it was not told: [Remote access](remote-access.md). |
| Forgot the password | [Forgotten password](../operating.md#forgotten-password). |
| An update failed | It rolled itself back; read [Update](../get-started/update.md#if-the-new-version-is-not-healthy). |
| A card you wanted has gone | It closed unanswered (six hours as shipped) and counts as a refusal. Ask again. |

## Logs

- **What the assistant did** is in History: every tool call with the rule that decided it, every chat and task run,
  and the full record, exportable as CSV.
- **Container logs:** `docker compose logs --tail 50 <service>`. Docker keeps up to 30 MB per container. A container's
  log goes with it, so the installer and the restore first copy every container's log, gzipped, into
  `~/.openassist/logs/<project>/last/`, and the one before into `before/`. That folder is owner-only because logs can
  quote your notes and addresses.

## Start over, or recover

- **Start clean, keep what matters:** `cd ~/openassist && OPENASSIST_PROJECT=openassist bash deploy/reset.sh`
  ([Operating](../operating.md#reset)).
- **Restore:** [Backup and restore](backup-restore.md).
- **A cut custody trail** (`vault-audit-unavailable`): [Operating](../operating.md#a-cut-custody-trail).

## Ask for help

Ask in [Discussions](https://github.com/selfhosted-agents/openassist/discussions); file a bug on the issue form
([`SUPPORT.md`](../../SUPPORT.md) says which). Include the doctor's output, `cat ~/openassist/VERSION` (a release
install) and `docker compose exec console openassist env`. Read a log before you paste it: it can quote your notes. Never paste a key, a passphrase or a backup file.

**Proof:** tests.
