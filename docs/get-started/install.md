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
- port 8080 free (or set `OPENASSIST_PORT`)

## Install from a release

```sh
curl -fsSL https://github.com/selfhosted-agents/openassist/releases/latest/download/install.sh | bash
~/openassist/install.sh doctor
```

It checks the download against `SHA256SUMS`, pulls the published images and starts them in `~/openassist`
(`OPENASSIST_DIR` moves it; `OPENASSIST_VERSION=X.Y.Z` picks another release). Open <http://127.0.0.1:8080>, make the
account, add a model. Only the doctor needs `python3`.

### What gets installed

Three images (`openassist`, `openassist-gateway`, `openassist-smokescreen`) run as 14 containers, 2 one-shot
([what each does](../how-it-works.md#the-containers)); each is built from the tagged commit for amd64 and arm64,
CVE-scanned and attested.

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
- **Ollama:** `install.sh` says whether it found one running here; it never installs or starts one. By default Ollama
  listens on 127.0.0.1, which the containers cannot reach: set `OLLAMA_HOST=<address>:11434` for the service and the
  `ollama` command, with the Docker bridge address `install.sh` printed, so only the containers reach it. Also set `OLLAMA_CONTEXT_LENGTH=32768`.

## Check, watch, stop, update

- **Check it:** `./install.sh doctor`
- **Watch its logs:** `./install.sh logs [service]` (Ctrl-C stops only the watching).
- **Stop it:** `docker compose down`

!!! danger "Never add `-v` to `docker compose down`"

    `-v` deletes the vault and its only key. To [back up](../running/backup-restore.md), [update](update.md) or
    [reset](../running/README.md#reset), read [Running it](../running/README.md).

## Next

[First run](first-run.md): make the account and add a model. Then [Your first ten minutes](first-ten-minutes.md).
