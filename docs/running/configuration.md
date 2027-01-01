---
title: Configuration
description: Where each setting lives (Settings screens, config/policy.json, the environment), what you may change in the policy file, and how a change takes effect.
---

# Configuration

Most of what you will change is in **Settings**. A few limits are numbers in `config/policy.json`, listed here. The rest
is security rails.

## Where a setting lives

| Layer | What it holds | Change it |
|---|---|---|
| **Settings and Models** (the web UI) | models and their order, the daily ceiling, chat mode, time zone, per-tool Allow/Ask/Off, channels | in the UI; most changes apply at once |
| **`config/policy.json`** (a source install) | rails and limits the sentinel and the services enforce | edit the file, then `./install.sh` |
| **Environment** | where things sit: `OPENASSIST_HOME` (default `~/.openassist`), `OPENASSIST_PORT` and `OPENASSIST_DOCKER_GID` in the install folder's `.env`; a variable such as `OPENASSIST_TRUSTED_HOSTS` ([Remote access](remote-access.md)) or `OPENASSIST_BACKUP_DIR` ([Backup](backup-restore.md)) under a service's `environment:` in `docker-compose.override.yml` | those files, then `docker compose up -d` |

The services' own credentials are minted by the installer under `~/.openassist/env`. Do not edit them. Which values
are in force right now: **Settings > Limits** (read-only) and
`docker compose exec console openassist env`.

## Changing the policy file

A release install has no `config/policy.json`: the file is inside the images, so limits and rails change only in a
source install. An edit takes effect when the images are rebuilt:

```sh
$EDITOR config/policy.json
./install.sh          # rebuilds, recreates what changed, keeps your data; then runs the doctor
```

- **An unknown key, or a value outside its bounds, stops the service from starting.** The format is
  `contracts/policy.schema.json`; the gateway's own reader is the authority. Undo the edit and run `./install.sh` again.
- **Check with** `./install.sh doctor` and **Settings > Limits**.
- **An update** of a source install (`./install.sh update`) pulls with `--ff-only`. If a release changes the file you
  edited, the pull stops and says so: put your lines on the new file.

## Limits you may move

Each moves inside its range. A row marked "ceiling" is the most the running service may be given; its environment
picks the value under it, and **Settings > Limits** says which.

| Key | Shipped | Range | What it limits |
|---|---|---|---|
| `max_subagent_slots` | 2 | 1 to 8 | background helpers working at once |
| `max_subagent_depth` | 1 | 1 to 4 | helpers that may start their own helpers |
| `turn_ttl_secs_max` | 3600 | 60 to 86400 | the longest one answer may take |
| `max_bash_seconds` | 3600 (ceiling) | 60 to 86400 | the longest one shell command may run |
| `agent.max_answer_tokens` | 2048 | 256 to 32768 | the longest answer |
| `agent.local_window_tokens` | 32768 | 4096 to 131072 | what a model on this machine reads at once, when it does not say |
| `agent.max_task_tokens` | 120000 | | reading budget for one background task (its tool calls and time have their own keys) |
| `agent.max_memory_snapshots` | 14 | 1 to 100 | memory snapshots kept |
| `agent.approval_card_ttl_secs` | 21600 | | how long a card waits for you before it closes as a refusal |
| `approval_max_age_secs` | 3600 | | how long a yes you gave stays usable |
| `run_grant_ttl_secs` | 1200 | | the longest an "Allow for this task" lasts in a chat |

Two daily caps hold spend on endpoints that bill you, each 5 USD as shipped. **Activity > Usage > Daily cap** can lower
the vault's own, never raise it. To raise both, set `OPENASSIST_METERED_BUDGET_USD_PER_DAY` in
`~/.openassist/env/vault.env`, run `docker compose up -d --force-recreate vault` in the install folder, then
**Daily cap**.

## Rails: change only with the design open

These decide what a fooled model can reach. Loosening one widens the walls ([Security](../security.md)).

| Key | Shipped | Meaning |
|---|---|---|
| `pause_irreversible` | `true` | an irreversible action stops and asks. Fixed on the Limits page: it always asks. |
| `allow`, `deny` | lists | the tools a run may call, and the tools no run may call |
| `irreversible_tools`, `irreversible_bash_patterns` | lists | what counts as irreversible, matched per tool and per shell command |
| `network_tools`, `tool_hosts`, `network_bash_patterns` | lists | which tools reach the network, and the one host each reaches |
| `egress_allowlist`, `model_provider_hosts` | host lists | the hosts any run may reach, and the subset that may receive your content |
| `private_check.mode` | `decide` | `decide` stops a request that would carry private data; `observe` only records it on the audit row |
| `read_check.mode` | `observe` | `observe` records text read earlier that leaves in a request; `decide` stops it |
| `recipient_from_outside` | `ask` | a send to an address you did not type, after outside text was read: `ask` (a card naming it) or `deny` |
| `shell_reader` | `shadow` | the strict shell reader: `shadow` records what it would decide; `off` disables it |
| `services`, `scopes`, `jobs`, `skills` | tables | which service may call which gateway route, what a scheduled job may do, which skills load |

To add a model provider's host, follow [Extending](../extending.md#model-providers): a host added to
`egress_allowlist` alone does not reach the vault's proxy. Every key: `contracts/policy.schema.json` and the
[gateway spec](../specs/3-gateway.md).
