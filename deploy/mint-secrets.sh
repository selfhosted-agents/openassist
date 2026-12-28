#!/usr/bin/env bash
#
# Mint the bearers the four containers are handed, ONE FILE PER SERVICE, under
# `~/.openassist/env/` — the repo folder is source only (ruling 9, step 2b).
#
# WHY NOT ONE SHARED .env. Compose's `env_file:` hands a service every line of the file
# it names, so a single shared file gives every container every bearer — and the whole
# point of the split is that it does not. The cell must not hold OPENASSIST_API_TOKEN:
# `core/api/v1/_base.py` returns it first on every request and both routers carry
# `Depends(require_token)` at router level, so a cell holding it can decide approvals,
# enrol providers and read every note, with the gate green and nothing in an audit log
# looking unusual. Four files is the mechanism that makes the bearer table real.
#
# WHY ~/.openassist AND NOT THE REPO FOLDER. A checkout is something `git clean` and a
# fresh clone both have to be free to touch, and a bearer file sitting in it is exactly
# the state that must survive either. `~/.openassist/{env,data,backups,review}` is the
# one tree every checkout of this program shares and no build step ever walks over.
#
# WHAT THIS IS NOT. It does not mint the vault's master key — that is `.vault-key`,
# created once with O_EXCL by the process that first opens the vault, living on the
# `secrets` volume, and there is no export command for it. Losing it loses every
# credential. This script only writes bearers, which are cheap to rotate: delete the
# files, run it again, recreate the containers.
#
# IDEMPOTENT BY REFUSAL, not by overwrite. An existing file is left exactly as it is and
# reported, because rewriting one bearer while three containers still run the old one is
# a broken deployment that looks like a successful command. `--force` is the way to say
# you meant it. The repo-folder `.env` this script writes (below) follows the same rule
# for the same reason: a caller may have hand-set `OPENASSIST_HOME` there already.
#
# THE SERVICES WERE RENAMED (web/gateway/credentials/cell -> console/sentinel/vault/agent):
# NONE OF THAT MOVED A VALUE. `keep_or_mint` below reads the OLD filenames beside
# the new ones, so an install that still has `web.env`/`cell.env`/`credentials.env`/
# `gateway.env` on disk carries every bearer forward into the new names byte for byte, and
# the old files are renamed aside at the end — never deleted — so nothing is lost if this
# read turns out to have missed something.

set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
force=0
no_public_key=0
# Set by every step that writes or moves a file: only then do the containers need recreating, and only then is it said.
changed=0
[ "${1:-}" = "--force" ] && force=1

# Appends one line to a file, first ending its last line when a hand edit left it open: else the two join into one and the next run appends
# again. `install.sh` has the same helper: this script runs on its own, and that one may run piped into bash before a checkout exists.
append_line() {
  if [ -s "$2" ] && [ -n "$(tail -c 1 "$2")" ]; then printf '\n' >> "$2"; fi
  printf '%s\n' "$1" >> "$2"
}

# OPENASSIST_HOME: an exported override wins first — `deploy/journey.py` sets one to a
# throwaway directory so a gate run never touches the owner's real `~/.openassist`. Failing
# that, an existing repo `.env` wins over a fresh default, so a customised location
# survives a second run. Failing that, `~/.openassist`.
#
# WHETHER THIS SCRIPT MAY WRITE THE ANSWER BACK TO `.env` DEPENDS ON WHERE IT CAME FROM.
# An exported value is the CALLER's decision for this one invocation, not a fact about the
# install — a journey's throwaway temp directory dies with the process, and persisting it
# into the checkout's `.env` would silently redirect the next unrelated command at a
# directory that no longer exists (or worse, still exists and is the wrong one). Only a
# value this script resolved ITSELF — its own default, or one already sitting in `.env` — is
# this install's own answer and safe to write back.
home_is_the_callers_own_choice=0
if [ -n "${OPENASSIST_HOME:-}" ]; then
  home_is_the_callers_own_choice=1
elif [ -e "$here/.env" ]; then
  # `|| true`: a `.env` with no such line yet is not a failure, and under `pipefail` grep's exit 1 would end the script with no word.
  OPENASSIST_HOME="$(grep -m1 '^OPENASSIST_HOME=' "$here/.env" 2>/dev/null | cut -d= -f2- || true)"
fi
OPENASSIST_HOME="${OPENASSIST_HOME:-$HOME/.openassist}"

# THE FOUR DIRECTORIES (ruling 9). `env/` is 0700 because it is about to hold eight bearers;
# `data/`, `backups/` and `review/` hold no secret of their own (the vault key stays on the
# `secrets` volume, never on the host filesystem) and get ordinary permissions.
mkdir -p "$OPENASSIST_HOME/env"
chmod 700 "$OPENASSIST_HOME/env"
mkdir -p "$OPENASSIST_HOME/data" "$OPENASSIST_HOME/backups" "$OPENASSIST_HOME/review"

# THE COMPOSE SEAM. `docker-compose.yml`'s `env_file:` lines read
# `${OPENASSIST_HOME}/env/<svc>.env`, and compose does not expand `~` reliably in a
# variable's value, so this repo-folder `.env` is the one place the absolute path is
# spelled out. Compose auto-loads it for interpolation; nothing else reads it. Appended
# rather than overwritten when the file already exists, so a host `.env` a developer
# copied from `.env.example` for `openassist serve` keeps whatever else is in it.
#
# NEVER WHEN THE CALLER SUPPLIED THE VALUE (see above): `deploy/journey.py` sets
# `OPENASSIST_HOME` to a temp directory for the run and reads it back from the environment
# it hands every subprocess, never from this file, so there is nothing for this script to
# write on the journey's behalf — and writing anyway would leave a dead
# `/var/folders/.../oa-journey-home-*` path in a developer's untracked but
# relied-on `.env`.
if [ "$home_is_the_callers_own_choice" -eq 1 ]; then
  echo "  skipped  .env (OPENASSIST_HOME came from the caller's own environment; not this script's to persist)"
elif [ -e "$here/.env" ] && [ "$force" -eq 0 ]; then
  if grep -q '^OPENASSIST_HOME=' "$here/.env"; then
    echo "  kept     .env (OPENASSIST_HOME already set; --force to replace)"
  else
    append_line "OPENASSIST_HOME=$OPENASSIST_HOME" "$here/.env"; changed=1
    echo "  added    .env (OPENASSIST_HOME=$OPENASSIST_HOME)"
  fi
else
  printf '%s\n' \
    "# Minted by deploy/mint-secrets.sh. NOT TRACKED (.gitignore: .env)." \
    "# Read by \`docker compose\` for \${OPENASSIST_HOME} in docker-compose.yml's" \
    "# env_file: lines. A host process (\`openassist serve\` outside a container) may" \
    "# read this same file too (core/util/dotenv.py) — see .env.example for its levers." \
    "OPENASSIST_HOME=$OPENASSIST_HOME" > "$here/.env"; changed=1
  echo "  wrote    .env (OPENASSIST_HOME=$OPENASSIST_HOME)"
fi

# A BOUNDED READ, not `tr < /dev/urandom | head -c 43`. That shape looks cleaner and
# fails under `set -o pipefail`: `head` closes the pipe at 43 bytes, `tr` takes SIGPIPE
# and exits 141, pipefail promotes it and `set -e` kills the script -- silently, before
# a single file is written. `dd` reads a fixed block instead, so every stage ends on its
# own. 512 bytes of urandom yields ~192 characters in this alphabet; 43 is safe.
mint() {
  LC_ALL=C dd if=/dev/urandom bs=512 count=1 2>/dev/null \
    | LC_ALL=C tr -dc 'A-Za-z0-9_-' \
    | cut -c1-43
}

# THE EXEC SIGNING KEY'S SEED: 32 raw random bytes, base64 — an Ed25519 seed, not a bearer
# string, so it does not go through `mint`'s alphanumeric cut. `dd` alone is the whole read;
# nothing downstream can SIGPIPE it the way `mint`'s `tr | cut` pipeline risks under
# `pipefail`, because `base64` consumes everything `dd` writes before either exits.
mint_seed() {
  LC_ALL=C dd if=/dev/urandom bs=32 count=1 2>/dev/null | base64
}

# THE BEARERS, minted once each and then distributed. A bearer is shared by the services
# that must agree on it, so it is generated here and written into each file that needs it
# -- never regenerated per file, which would hand two containers two different values for
# one name and produce a 401 nobody can explain. Which file gets which is the bearer table
# in docs/specs/3-gateway.md ("The shared secrets"), and this script is what makes that table true.
#
# A VALUE ALREADY DEPLOYED WINS OVER A FRESH ONE. Without this, deleting one env file and
# re-running mints a new shared bearer into it while its siblings keep the old -- which is
# the exact failure the paragraph above describes, arriving by the repair rather than by
# the mistake. `--force` is how you ask for genuinely new values everywhere.
#
# BOTH SPELLINGS, so the service rename carries every value forward: the new name is checked
# first (today's own answer, if this has already run once since the rename), then the old
# one (an install that has not minted since the rename landed) -- never the reverse, or a
# fresh install sitting beside a never-archived old file would read its own brand-new value
# back through the old name and call that a carry-over.
keep_or_mint() {
  if [ "$force" -eq 0 ]; then
    for f in console.env sentinel.env vault.env agent.env \
             web.env gateway.env credentials.env cell.env; do
      if [ -e "$OPENASSIST_HOME/env/$f" ]; then
        found="$(grep -m1 "^$1=" "$OPENASSIST_HOME/env/$f" 2>/dev/null | cut -d= -f2-)"
        if [ -n "$found" ]; then printf '%s' "$found"; return 0; fi
      fi
    done
  fi
  mint
}

# A SHARED BEARER THE AGENT ONCE HELD IS NEVER CARRIED OVER, ONLY REISSUED. The room asks
# with a capability now (doctrine rule 3 finished): it mints nothing standing, and hostd no
# longer has a `cell` scope for either of these two to open. An old `env/cell.env` (from
# before that change, or before this rename) that still names `OPENASSIST_GATEWAY_TOKEN` is
# not "already done" -- it is a value the untrusted half once held, and every copy of it
# anywhere must be treated as no longer secret. Checked here, before `keep_or_mint` runs,
# which is what stops a stale value in `env/cell.env` winning by being scanned first.
rotate_gateway_token=0
legacy_agent_env="$OPENASSIST_HOME/env/cell.env"
if [ "$force" -eq 0 ] && [ -e "$legacy_agent_env" ] \
   && grep -q '^OPENASSIST_GATEWAY_TOKEN=' "$legacy_agent_env"; then
  rotate_gateway_token=1
  echo "  rotating OPENASSIST_GATEWAY_TOKEN -- env/cell.env once held it, and a value the room saw is never reused" >&2
fi

# `OPENASSIST_HOST_ADAPTER_CELL_TOKEN` IS FULLY RETIRED -- hostd has no `cell` scope left to
# open it with, and neither new file (`env/agent.env` nor `env/vault.env`) is ever written
# with this name. A NOTE, NOT A REWRITE: the old files carrying it are archived whole,
# below, rather than edited in place, so there is nothing here to strip -- only to say.
for legacy_name in cell.env credentials.env; do
  legacy_path="$OPENASSIST_HOME/env/$legacy_name"
  if [ -e "$legacy_path" ] && grep -q '^OPENASSIST_HOST_ADAPTER_CELL_TOKEN=' "$legacy_path"; then
    echo "  noting   OPENASSIST_HOST_ADAPTER_CELL_TOKEN in env/$legacy_name is retired -- hostd no longer has a cell scope to open with it, and it will not reach the renamed file" >&2
  fi
done

API_TOKEN="$(keep_or_mint OPENASSIST_API_TOKEN)"              # console only -- the front door
if [ "$rotate_gateway_token" -eq 1 ]; then
  GATEWAY_TOKEN="$(mint)"
  echo "  rotated  OPENASSIST_GATEWAY_TOKEN (the room held the old value)" >&2
else
  GATEWAY_TOKEN="$(keep_or_mint OPENASSIST_GATEWAY_TOKEN)"    # console + vault + sentinel
fi
HOST_ADAPTER_TOKEN="$(keep_or_mint OPENASSIST_HOST_ADAPTER_TOKEN)"   # console + vault
GATEWAY_ADMIN_TOKEN="$(keep_or_mint OPENASSIST_GATEWAY_ADMIN_TOKEN)" # console + sentinel -- reserved: no code reads it yet
ENGINE_ADAPTER_TOKEN="$(keep_or_mint OPENASSIST_HOST_ADAPTER_ENGINE_TOKEN)"
                             # vault -- minted and reserved: hostd refuses it on every
                             # route (hostd/server.py, ENGINE_TOKEN_ENV)
APPROVAL_KEY="$(keep_or_mint OPENASSIST_APPROVAL_KEY)"
                             # console + sentinel -- NOT a bearer. It signs the row that says
                             # a human decided, so that the half which mounts the database
                             # read-write cannot write one. The agent not having it IS the
                             # boundary; see core/security/decision_mac.
CELL_TOKEN="$(keep_or_mint OPENASSIST_CELL_TOKEN)"
                             # console + agent -- ONE secret, ONE direction: the console uses
                             # it to ask the agent for a turn (core/cell/api.py's
                             # require_the_doors_bearer). The agent's own answer back
                             # (/api/v1/courier/ingest) takes a live turn capability, never
                             # this token -- core/clients/web.py holds no standing bearer.

# THE EXEC SIGNING KEY: sentinel.env ONLY -- the runner gets the PUBLIC half (below), never
# this one. Not through `keep_or_mint`'s own file scan: no other file ever carries it, so a
# plain existence check of sentinel.env (then, carrying the rename forward, its old name
# gateway.env) answers the same question in one read.
if [ "$force" -eq 0 ] && [ -e "$OPENASSIST_HOME/env/sentinel.env" ] \
   && grep -q '^OPENASSIST_EXEC_SIGNING_KEY=' "$OPENASSIST_HOME/env/sentinel.env"; then
  EXEC_SIGNING_KEY="$(grep -m1 '^OPENASSIST_EXEC_SIGNING_KEY=' "$OPENASSIST_HOME/env/sentinel.env" | cut -d= -f2-)"
elif [ "$force" -eq 0 ] && [ -e "$OPENASSIST_HOME/env/gateway.env" ] \
   && grep -q '^OPENASSIST_EXEC_SIGNING_KEY=' "$OPENASSIST_HOME/env/gateway.env"; then
  EXEC_SIGNING_KEY="$(grep -m1 '^OPENASSIST_EXEC_SIGNING_KEY=' "$OPENASSIST_HOME/env/gateway.env" | cut -d= -f2-)"
else
  EXEC_SIGNING_KEY="$(mint_seed)"
fi

# THE PUBLIC HALF, DERIVED RATHER THAN MINTED -- it is not a secret, so it rides the
# repo-root `.env` compose already interpolates `${OPENASSIST_HOME}` from (the same seam,
# never the runner's own volume: 0770 gid 65532, writable by the agent, so a key an attacker
# could substitute there is not a key at all). `uv run` needs the project's own directory,
# so this `cd`s to it rather than assuming the caller's cwd is the checkout.
#
# GATED THE SAME WAY AS `OPENASSIST_HOME` ABOVE, and for the matching reason: a journey mints
# its own fresh key pair under a throwaway `OPENASSIST_HOME` and hands the public half to its
# own `docker compose` as a real environment variable instead (`deploy/journey.py`'s
# `mint_journey_env`) -- writing it into the real repo's `.env` here would overwrite the
# owner's live stack's key with one the journey is about to delete.
if [ "$home_is_the_callers_own_choice" -eq 1 ]; then
  : # left to the journey's own env, exactly as OPENASSIST_HOME itself is
else
  # ALWAYS RE-DERIVED FROM THE RETAINED-OR-MINTED SEED ABOVE, never skipped because .env
  # already has a value: a repaired or recreated `sentinel.env`, or a mint interrupted after
  # writing `.env` but before writing `sentinel.env`, mints a NEW `EXEC_SIGNING_KEY` on the
  # branch above while the OLD public half would otherwise sit untouched here -- and every
  # shell call then fails `bad_signature` with nothing in this script's own output saying
  # why. Idempotent by COMPARISON, not by skip: a re-run deriving the SAME key from the SAME
  # seed writes nothing and reports "kept", so this stays cheap to run on every mint.
  #
  # `if ! x=$(...)` RATHER THAN `x=$(...)` FOLLOWED BY A CHECK: under `set -e`, a plain
  # assignment from a failing command substitution exits the WHOLE SCRIPT right there --
  # silently, because the `2>/dev/null` on the python call swallows the one message that
  # would have said why. Guarding it as an `if` condition is the one shape `set -e` exempts,
  # which is what makes "no uv, no cryptography" a logged line instead of a script that
  # stops minting bearers with no explanation.
  #
  # NO uv ON THIS MACHINE (a stranger's first install): the product image carries `cryptography`, so it derives the
  # key, with no network and the seed on stdin. `install.sh` builds the image before it calls this script for that.
  derive_public_key='
import base64, sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(sys.stdin.read().strip()))
raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
print(base64.b64encode(raw).decode())
'
  # A RELEASE'S DIRECTORY (`VERSION`, no checkout) HAS NO PROJECT FOR uv TO RUN IN, so only the image derives the key there.
  if ! exec_public_key="$([ ! -f "$here/VERSION" ] && cd "$here" && printf '%s' "$EXEC_SIGNING_KEY" \
        | uv run python -c "$derive_public_key" 2>/dev/null)"; then
    if ! exec_public_key="$(printf '%s' "$EXEC_SIGNING_KEY" \
          | docker run --rm -i --pull never --network none openassist:local python -c "$derive_public_key" 2>/dev/null)"; then
      exec_public_key=""
    fi
  fi
  # SAME `set -e` TRAP AS ABOVE: a first-ever mint has no `OPENASSIST_EXEC_PUBLIC_KEY=` line
  # to find, so `grep -m1` not matching is the ordinary case, not a failure -- `|| true`
  # keeps that pipeline's exit from taking the whole script down with it.
  existing_public_key=""
  if [ -e "$here/.env" ]; then
    existing_public_key="$(grep -m1 '^OPENASSIST_EXEC_PUBLIC_KEY=' "$here/.env" | cut -d= -f2- || true)"
  fi
  if [ -z "$exec_public_key" ]; then
    echo "  FAILED   deriving OPENASSIST_EXEC_PUBLIC_KEY (neither uv nor the openassist:local image could)." \
         "The runner refuses every shell call no_public_key until .env carries it." >&2
    no_public_key=1
  elif [ "$exec_public_key" = "$existing_public_key" ]; then
    echo "  kept     .env (OPENASSIST_EXEC_PUBLIC_KEY already matches the signing key)"
  elif [ -n "$existing_public_key" ]; then
    sed -i.bak "s|^OPENASSIST_EXEC_PUBLIC_KEY=.*|OPENASSIST_EXEC_PUBLIC_KEY=$exec_public_key|" "$here/.env"
    rm -f "$here/.env.bak"; changed=1
    echo "  updated  .env (OPENASSIST_EXEC_PUBLIC_KEY did not match the signing key)"
  else
    append_line "OPENASSIST_EXEC_PUBLIC_KEY=$exec_public_key" "$here/.env"; changed=1
    echo "  added    .env (OPENASSIST_EXEC_PUBLIC_KEY)"
  fi
fi

write_env() {
  # The name is captured BEFORE the shift. It was not, and every line this printed named
  # the first bearer instead of the file -- which put four freshly minted secrets on the
  # terminal, in a script whose entire subject is not doing that.
  name="$1"; target="$OPENASSIST_HOME/env/$name"; shift
  if [ -e "$target" ] && [ "$force" -eq 0 ]; then
    # IDEMPOTENT BY REFUSAL, but a file that is missing a bearer this script has since
    # learned to mint is not "already done" -- it is a container that will 401 on a
    # route nobody has tested yet. Existing values are never touched; absent NAMES are
    # appended, so an upgrade needs no --force and no rotation.
    added=0
    for line in "$@"; do
      if ! grep -q "^${line%%=*}=" "$target"; then
        append_line "$line" "$target"; added=$((added + 1))
      fi
    done
    if [ "$added" -gt 0 ]; then
      changed=1
      echo "  added    env/$name ($added new bearer(s); the rest kept)"
    else
      echo "  kept     env/$name (already complete; --force to replace)"
    fi
    return 0
  fi
  printf '%s\n' \
    "# Minted by deploy/mint-secrets.sh. NOT TRACKED (~/.openassist is not the repo)." \
    "# One file per service: what is absent here is absent on purpose." \
    "" > "$target"
  printf '%s\n' "$@" >> "$target"
  chmod 600 "$target"; changed=1
  echo "  wrote    env/$name"
}

# A ROTATED GATEWAY_TOKEN MUST REPLACE THE LINE, not sit beside it waiting for
# `write_env`'s idempotent-by-refusal path to decide the file is "already complete" and
# leave the stale value the room once held. Only the three files that still carry this
# name; `agent.env` below no longer gets it at all. Named by their NEW spelling: a file
# under the old name is never rewritten, only archived, below.
if [ "$rotate_gateway_token" -eq 1 ]; then
  for f in console.env vault.env sentinel.env; do
    target="$OPENASSIST_HOME/env/$f"
    if [ -e "$target" ] && grep -q '^OPENASSIST_GATEWAY_TOKEN=' "$target"; then
      sed -i.bak "s|^OPENASSIST_GATEWAY_TOKEN=.*|OPENASSIST_GATEWAY_TOKEN=$GATEWAY_TOKEN|" \
        "$target"
      rm -f "$target.bak"; changed=1
      echo "  rotated  env/$f (OPENASSIST_GATEWAY_TOKEN)" >&2
    fi
  done
fi

write_env "console.env" \
  "OPENASSIST_API_TOKEN=$API_TOKEN" \
  "OPENASSIST_GATEWAY_TOKEN=$GATEWAY_TOKEN" \
  "OPENASSIST_HOST_ADAPTER_TOKEN=$HOST_ADAPTER_TOKEN" \
  "OPENASSIST_GATEWAY_ADMIN_TOKEN=$GATEWAY_ADMIN_TOKEN" \
  "OPENASSIST_APPROVAL_KEY=$APPROVAL_KEY" \
  "OPENASSIST_CELL_TOKEN=$CELL_TOKEN"

# THE AGENT'S ONE LEFT, not the front door's bearer, and not the one that changes custody
# -- this file is the agent; see the header. `OPENASSIST_GATEWAY_TOKEN` and
# `OPENASSIST_HOST_ADAPTER_CELL_TOKEN` left with the capability that replaced them.
write_env "agent.env" \
  "OPENASSIST_CELL_TOKEN=$CELL_TOKEN"

# hostd REFUSES TO START without this one (hostd/server.py) -- which is why the script
# mints a real value rather than leaving .env.example's `change-me-before-first-run` to
# be discovered by a container that exits immediately.
# BOTH, because this is the process that checks them.
#
# OPENASSIST_METERED_BUDGET_USD_PER_DAY IS NOT A BEARER -- it is a config default, not a
# secret, but it goes through `write_env`'s same keep-or-set logic for the same reason: an
# operator's own number, once set, is never overwritten by a re-run. 5.0 mirrors
# `caps.metered_budget_usd_per_day`'s own default (core/settings/store.py) -- hostd's ledger
# must never fall back to unlimited, so the two defaults are kept in step by hand here rather
# than by a shared import a shell script cannot make.
write_env "vault.env" \
  "OPENASSIST_GATEWAY_TOKEN=$GATEWAY_TOKEN" \
  "OPENASSIST_HOST_ADAPTER_TOKEN=$HOST_ADAPTER_TOKEN" \
  "OPENASSIST_HOST_ADAPTER_ENGINE_TOKEN=$ENGINE_ADAPTER_TOKEN" \
  "OPENASSIST_METERED_BUDGET_USD_PER_DAY=5.0"

write_env "sentinel.env" \
  "OPENASSIST_GATEWAY_TOKEN=$GATEWAY_TOKEN" \
  "OPENASSIST_GATEWAY_ADMIN_TOKEN=$GATEWAY_ADMIN_TOKEN" \
  "OPENASSIST_APPROVAL_KEY=$APPROVAL_KEY" \
  "OPENASSIST_EXEC_SIGNING_KEY=$EXEC_SIGNING_KEY"

# NO runner.env, ON PURPOSE. The runner holds no bearer of any kind — it has no
# network to spend one on and no mount it could use one to reach — so there is nothing for
# a fifth file to carry. `tests/deploy/test_compose.py` holds that the service has no
# `env_file` at all rather than an empty one, which is the difference between "nothing was
# forgotten" and "nothing was ever meant to be here".

# THE RENAME'S CARRY-OVER, LAST: every value above has already been read out of these files by
# `keep_or_mint` and the EXEC_SIGNING_KEY check, and the new files above are already
# written — so an old file left here from before the rename is pure surplus, renamed aside
# rather than deleted on the chance this read missed something. `date +%Y%m%d` rather than
# a counter: a second run the same day finds nothing left at the old name to rename again.
today="$(date +%Y%m%d)"
for old in web.env cell.env credentials.env gateway.env; do
  old_path="$OPENASSIST_HOME/env/$old"
  if [ -e "$old_path" ]; then
    archived="$old_path.renamed-$today"
    mv "$old_path" "$archived"; changed=1
    echo "  renamed  env/$old -> $(basename "$archived") (superseded by its new name; every value it held was already carried over)" >&2
  fi
done

if [ "$changed" -eq 1 ]; then
  echo "  done     five files under $OPENASSIST_HOME/env, 0600, outside the repo. Recreate"
  echo "           the containers to pick them up."
else
  echo "  done     nothing changed under $OPENASSIST_HOME/env or in .env"
fi

# EXIT 3, AFTER EVERY FILE IS WRITTEN, when the public key could not be derived: the stack would still come up
# healthy and refuse every shell and plugin call `no_public_key`, so a zero here would be a broken install that
# reads as a successful one. `install.sh` builds the image and runs this again on 3; by hand, install uv.
if [ "$no_public_key" -eq 1 ]; then
  echo "  FAILED   OPENASSIST_EXEC_PUBLIC_KEY is not in .env: install uv (https://docs.astral.sh/uv/) or build" \
       "the images (docker compose build), then run this again" >&2
  exit 3
fi
