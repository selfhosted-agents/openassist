# ONE IMAGE, FOUR ENTRYPOINTS (R5).
#
# `web`, `credentials`, `cell` and `runner` are the same build run with different commands.
# They share a codebase, a lockfile and a Python; what differs is which process starts and
# which bearers and volumes the deployment hands it. Four images would have to be kept
# in step by hand, and the first time they drifted the symptom would be a container
# importing a module at a version no other container had.
#
# DEBIAN SLIM, NOT ALPINE. `cryptography` and `sqlite-vec` publish manylinux wheels and
# no musllinux ones, so on alpine both build from source — a Rust toolchain for the
# first and a C compiler for the second, in an image whose whole point is to be small.
#
# THE UI BUNDLE IS BUILT IN THE `ui` STAGE AND NEVER COMMITTED. Only its output reaches the
# final image: no node_modules, no `frontend/` source. The node and npm binaries are copied over
# for the runner's shell (below); the product itself never runs `npm`.

FROM node:24.24.0-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS ui

# vite's `outDir` is `../core/ui/static/dist`, so the output lands in /ui/core/ui/static/dist.
WORKDIR /ui/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/build.mjs frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
RUN npm run build

# Tag python:3.13-slim-bookworm, pinned by digest (rt-32): a moved tag cannot change what this builds.
# The digest is the tag's multi-arch index, read with `docker buildx imagetools inspect`; a bump is a reviewed PR.
FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7

# uv as a static binary copied out of its own published image — never curl-piped into a
# shell. Same move the retired core.Dockerfile made, and the reason is unchanged: a
# build step that downloads and executes a script is a build step with no fixed input.
# Tag 0.13.8, the version `latest` served when it was pinned (rt-32); bumped by digest like the bases.
COPY --from=ghcr.io/astral-sh/uv:0.13.8@sha256:5cc1805e2426484abca4ad46ea783bab281fdb225fd82d8ce6d66a81254bac85 /uv /uvx /usr/local/bin/

WORKDIR /app

# NO .pyc ANYWHERE. The three containers share the state and memory volumes but not a
# writable code tree, and a bytecode cache written into the image layer at runtime is
# both dead weight and a difference between two containers running the same build.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# The base image's GPG_KEY is the CPython release key's fingerprint, used only while that image was built. It is public, but a
# variable named *KEY* in a service's environment trips the no-secret walls, and ENV cannot unset it, so it is emptied.
ENV GPG_KEY=

# THE VENV ON PATH, which is what makes the rest of this file's promises true. `uv sync`
# builds `/app/.venv`, and without this line bare `python` is the system interpreter with
# none of the dependencies and the `openassist` console script is not on PATH at all —
# so `docker run <image> openassist --help` fails on an image that is otherwise correct.
ENV PATH="/app/.venv/bin:$PATH"

# ---------------------------------------------------------------- dependency layer --
#
# Copied in TWO instructions, not one. `COPY a b c dest/` flattens every source into the
# destination directory, so a single line ending in `core/__init__.py` lands it at
# `/app/__init__.py` and never at `/app/core/__init__.py`. That failure is silent here:
# this sync passes `--no-install-project`, so hatchling is not invoked, the version
# source is never read, and the build goes green while shipping a stray file and an
# unsatisfied `[tool.hatch.version] path`.
#
# `core/__init__.py` is in this layer because hatchling reads `__version__` out of it,
# and `LICENSE` because `license-files` names it — the retired `deploy/core.Dockerfile`
# died three lines short of both.
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY core/__init__.py ./core/__init__.py

# Resolution only. A source edit below must not invalidate this layer.
RUN uv sync --frozen --no-dev --no-install-project

# --------------------------------------------------------------------- source layer --
#
# `config/` is DATA THE PRODUCT READS AT RUNTIME and is not inside the `core` package.
# This is a source tree rather than a wheel, so `core/_shipped/` does not exist and
# `datadir.shipped_root()` falls back to `dev_root()` — `/app`, where it sits. `config/policy.json` is the load-bearing one: the
# gateway refuses to start without it.
COPY core/ ./core/
COPY hostd/ ./hostd/
COPY config/ ./config/
COPY gateway/vocabulary/words.json ./gateway/vocabulary/words.json
# First-party plugin source (`plugins/<name>/<package>`): the rooms broker reads it to build a `bundled` image (`core/rooms/adapters/sources.py`).
COPY plugins/ ./plugins/

RUN uv sync --frozen --no-dev

# EVERY PYTHON PROCESS IN A SERVICE CONTAINER SPEAKS THE HOP TABLE, not only the services' own
# entrypoints: a healthcheck and a journey probe are fresh interpreters, and one that dialled a
# port the callee no longer has would fail for a reason that says nothing about the callee.
# Inert unless OPENASSIST_HOP_DIR is set. Named `zz-` so it runs after the editable install's
# own `.pth` has put /app on the path.
RUN printf '%s\n' "import os; os.environ.get('OPENASSIST_HOP_DIR') and __import__('core.util.hops', fromlist=['_']).install_from_env()" \
    > "$(python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')/zz-openassist-hops.pth"

# ------------------------------------------------------------------------- identity --
#
# THE VERSION MUST BE BAKED, because `core/version.py` resolves it from `git describe`
# and there is no `.git` in this image — without this the health endpoint reports
# `unknown` to anything that asks which build is running, which is the one question a
# stale-process bug turns on. `version()` reads `OPENASSIST_VERSION` first, and an unset
# build arg leaves it empty, which that function treats as no answer and falls through.
ARG VERSION=""
ENV OPENASSIST_VERSION=${VERSION}

# ------------------------------------------------------------------------- procps (C5) --
#
# `ps` NAMES THE PROCESS TABLE THE GATEWAY NOW ADMITS READING. This image shipped with none —
# `python:3.13-slim-bookworm` carries no procps — so the one rule that used to deny `ps aux`
# from the cell was denying a command that would also have exited 127. `--no-install-recommends`
# and the apt cache dropped in the same layer, so the smallest package this image has ever
# added is still the smallest layer it could be.
RUN apt-get update \
 && apt-get install -y --no-install-recommends procps \
 && rm -rf /var/lib/apt/lists/*

# ------------------------------------------------------- the shell's toolchain (runner) --
#
# THE RUNNER'S SHELL CAN WORK ON CODE, OFFLINE. git, jq and unzip from Debian (no build-essential: a wheel needs
# no compiler, and an sdist is never fetched), uv and python above, and node with npm copied out of the pinned `ui`
# stage rather than Debian's npm and its hundreds of packages. The runner keeps `network_mode: none`: code and packages
# arrive through `fetch_source`, which the gateway performs (core/agent/fetchsource.py), and install from those files.
# One image serves every service (R5), so the other containers carry these too and never run them.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git jq unzip \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ui /usr/local/bin/node /usr/local/bin/node
COPY --from=ui /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
# NO PIP: uv installs everything here, and the base image's pip carries its own copies of urllib3, msgpack and setuptools
# for a scanner to find. A failed `pip` in the runner is told uv's line (core/agent/bash.py `_FAILURE_NOTES`).
RUN /usr/local/bin/python3 -m pip uninstall --yes --quiet pip \
 && rm -f /usr/local/lib/python3.13/ensurepip/_bundled/*.whl /usr/local/bin/pip /usr/local/bin/pip3*

# ----------------------------------------------------------------------- the mounts --
#
# THE IMAGE HAS NO DIRECTORY AT ANY VOLUME'S MOUNT POINT, ON PURPOSE. When a container is
# created, Docker copies the image's directory at a mount point (its owner, mode and
# content) onto the named volume IF THE VOLUME IS EMPTY — every time, not only the first.
# A `/policy` baked here as 65532 would turn a still-empty `policy` volume back into 65532
# the moment any container mounting it was created, undoing what `volume-init-*` applied from
# `deploy/uids.table`. With no such directory there is nothing to copy; Docker makes the
# mount point itself, and the volume keeps the owner the table gave it.
RUN chown -R 65532:65532 /app

# NO SETUID OR SETGID FILE ANYWHERE IN THE IMAGE, as in the plugin templates: every service runs under no-new-privileges and
# cap_drop ALL, and a derived image or a bare `docker run` that drops those finds no su, mount or passwd to try. The last RUN of the image
# (`tests/deploy/test_attack_walls_static.py`): a package installed after it would bring its bits back.
RUN find / -xdev \( -perm -4000 -o -perm -2000 \) -type f -exec chmod ug-s {} +

# Last, so a UI-only change rebuilds this one layer. `.dockerignore` keeps a local `dist` out of
# `COPY core/` above: its stale chunks would sit beside the built ones and change `build_hash`.
COPY --from=ui --chown=65532:65532 /ui/core/ui/static/dist /app/core/ui/static/dist

# The default user when nothing names one (a `docker run` of this image). Compose always
# does: `user:` on every service, from `deploy/uids.table`.
USER 65532:65532

# No EXPOSE and no CMD. Four services run this image and each names its own command in
# the compose file; a default here would be one of them wearing the others' clothes.
