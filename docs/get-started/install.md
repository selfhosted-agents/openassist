---
title: Install
description: Install OpenAssist with Docker, from a release or from source.
---

# Install

OpenAssist runs on your own machine with Docker. It is a pre-release, installed from a release on macOS (Apple silicon,
Docker Desktop) and from source on a clean Linux VM; on Windows only [through WSL2](#on-windows-community-tested).

## You need

- Docker with Compose 2.20+, `curl` and `tar`
- 4 GiB of Docker memory (6 is comfortable)
- 4 GiB of free disk (10 is comfortable, plus any local model)
- port 8080 free (or set `OPENASSIST_PORT`)

## Install from a release

```sh
curl -fsSL https://github.com/selfhosted-agents/openassist/releases/latest/download/install.sh | bash
~/openassist/install.sh doctor
```

It checks the download against `SHA256SUMS`, pulls the published images and starts them in `~/openassist`
(`OPENASSIST_DIR` moves it; `OPENASSIST_VERSION=X.Y.Z` picks another release). Open <http://127.0.0.1:8080>. Only the
doctor needs `python3`.

### What gets installed

Three images run as 14 containers, 2 one-shot
([what each does](../how-it-works.md#the-containers)); each is built from the tagged commit for amd64 and arm64,
CVE-scanned and attested. Two installs on one Docker engine share its images and the `:local` names backup, restore and the
doctor use; their volumes and rollback records are separate.

### Verify a release

`install.sh` refuses a bundle that fails `SHA256SUMS`: that catches a damaged or swapped download, not someone else's
release. `gh` checks where the files were built:

```sh
sha256sum -c SHA256SUMS        # macOS: shasum -a 256 -c SHA256SUMS
gh attestation verify openassist-X.Y.Z.tar.gz --repo selfhosted-agents/openassist
gh attestation verify oci://ghcr.io/selfhosted-agents/openassist:X.Y.Z --repo selfhosted-agents/openassist
```

## Install from source

Needs `git` and `python3`; builds every image.

```sh
git clone https://github.com/selfhosted-agents/openassist.git && cd openassist
./install.sh
./install.sh doctor
```

## On Linux

- **Docker Engine:** `./install.sh` writes the socket's group to `.env`. By hand:
  `echo "OPENASSIST_DOCKER_GID=$(stat -c %g /var/run/docker.sock)" >> .env`.
- **Ollama:** `install.sh` says whether it found one running; it never installs or starts one. Ollama listens on
  127.0.0.1 by default, which the containers cannot reach: set `OLLAMA_HOST=<address>:11434` for the service and the
  `ollama` command, with the Docker bridge address `install.sh` printed, so only the containers reach it, and `OLLAMA_CONTEXT_LENGTH=32768`.

## On Windows (community-tested)

OpenAssist runs on Windows inside WSL2, not PowerShell or Git Bash. One tester has walked it; the maintainers have not.

1. In PowerShell as administrator, run `wsl --install` and restart. It installs WSL2 and Ubuntu.
2. In Ubuntu, install [Docker Engine](https://docs.docker.com/engine/install/ubuntu/), or enable Ubuntu in Docker
   Desktop's **Settings > Resources > WSL integration**.
3. Run the [release one-liner](#install-from-a-release) in the Ubuntu terminal, not PowerShell (no `bash` there).

Put these in `%UserProfile%\.wslconfig`, then run `wsl --shutdown`:

```ini
[general]
instanceIdleTimeout=-1
```

- **WSL stops an idle distro after 15 seconds, and OpenAssist with it.** This needs a current WSL (`wsl --version`).
- **Ollama:** with Docker Engine in Ubuntu, run Ollama in Ubuntu on the Docker bridge ([On Linux](#on-linux)); the
  containers cannot reach one on Windows. With Docker Desktop, one on Windows works, as on a Mac. `./install.sh doctor` checks.

## Check, watch, stop, update

- **Check it:** `./install.sh doctor`
- **Watch its logs:** `./install.sh logs [service]` (Ctrl-C stops only the watching).
- **Stop it:** `docker compose down`

!!! danger "Never add `-v` to `docker compose down`"

    `-v` deletes the vault and its only key. To [back up](../running/backup-restore.md), [update](update.md) or
    [reset](../running/README.md#reset), read [Running it](../running/README.md).

## Next

[First run](first-run.md): make the account and add a model. Then [Your first ten minutes](first-ten-minutes.md).
