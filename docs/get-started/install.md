---
title: Install
description: Install OpenAssist with Docker, from a release or from source.
---

# Install

OpenAssist runs on your own machine with Docker. It is a pre-release, installed from a release on macOS (Apple silicon,
Docker Desktop) and from source on a clean Linux VM; not tried on Windows.

## You need

- Docker with Compose 2.20+, `curl` and `tar`
- 4 GiB of Docker memory (6 is comfortable)
- 4 GiB of free disk (10 is comfortable, plus any local model)
- port 8080 free

## Install from a release

```sh
curl -fsSL https://github.com/selfhosted-agents/openassist/releases/latest/download/install.sh | bash
~/openassist/install.sh doctor
```

It checks the download against the release's `SHA256SUMS`, pulls the published images and starts them in
`~/openassist` (`OPENASSIST_DIR` moves it; `OPENASSIST_VERSION=X.Y.Z` picks another release). Open
<http://127.0.0.1:8080>, make the account, add a model in Settings. The doctor alone needs `python3`.

### What gets installed

Three images, run together as 12 containers:

| Image | Containers | What they are |
|---|---|---|
| `openassist` | 7 | console (the web UI), agent and its scheduler, vault, runner, plugin broker and bridge, chat channels |
| `openassist-gateway` | 2 | sentinel, which decides every tool call, and edge, which fetches and searches |
| `openassist-smokescreen` | 3 | an egress proxy per service with a route out |

Each is built from the tagged commit for amd64 and arm64, scanned for CVEs, and attested
([verifying a release](../maintainers/releasing.md#verifying-a-release)).

## Install from source

Needs `git` and `python3` as well; builds every image.

```sh
git clone https://github.com/selfhosted-agents/openassist.git && cd openassist
./install.sh
./install.sh doctor
```

## On Linux

- **Docker Engine:** `./install.sh` writes the socket's group to `.env`. By hand:
  `echo "OPENASSIST_DOCKER_GID=$(stat -c %g /var/run/docker.sock)" >> .env`.
- **Ollama:** give its service `OLLAMA_HOST=<host address install.sh printed>:11434` (the CLI needs it too; every
  container here can then reach it, the network cannot) and `OLLAMA_CONTEXT_LENGTH=32768`.

## Stop, back up, update

!!! danger "Never add `-v` to `docker compose down`"

    `docker compose down` stops it. With `-v` it deletes the vault and its only key.

- Back up: `OPENASSIST_PROJECT=openassist bash deploy/backup.sh < passphrase.txt` saves the vault and your notes,
  encrypted. A restore has not been tried live.
- Update: `./install.sh update`, from the install's folder; a release install moves to the newest release.

## Next

- [Start here](../manual/start-here.md): what the product is and its screens.
- [Operating](../operating.md): backup, upgrade and recovery, day to day.
- [Security](../security.md): what a fooled model can and cannot reach.
