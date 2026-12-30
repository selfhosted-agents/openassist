#!/usr/bin/env bash
#
# THE FOUR THINGS THAT CANNOT BE REBUILT, IN ONE ENCRYPTED FILE.
#
#   secrets   the vault, its key and its salt. THE ONLY COPY of every credential this
#             install holds, minted once with O_EXCL and with no export command of its own
#   memory    the memory folder: the owner's notes, as files
#   memwrite  a note's own write trail — and it is not bookkeeping: every write's retained
#             diff is here, which is what `openassist memory revert` puts a note back from
#   policy    the endpoints and the rails a person decided — approved hosts, the overlay,
#             the MCP servers they installed
#
# NOT `state` and NOT `audit`. Those are history and an index, which `make reset` exists to
# throw away; a backup carrying them would put back the conversations somebody had just
# decided to be rid of. They are also the two that CAN be rebuilt — the index from the
# notes, the ledger from nothing anyone needs.
#
# **ENCRYPTED, BECAUSE OF WHAT IS IN IT — AND OUTSIDE THE REPO, FOR THE SAME REASON.** A
# plain tar of the vault beside a working tree every session stages is the master key
# sitting in the repository directory; even encrypted, `~/.openassist/backups/` (step 2b,
# ruling 9) is the one answer that needs no `.gitignore` line to stay out of a commit. This
# is `openssl enc -aes-256-cbc -pbkdf2` and the file is 0600.
#
# **THE PASSPHRASE COMES ON STDIN AND REACHES NO COMMAND LINE AND NO ENVIRONMENT.** This is
# the canonical statement of that rule for this pair of scripts; `restore.sh`, the Makefile
# and the tests point here rather than restating it. An argument is visible to every process
# on this machine through `ps`. An environment variable is visible through
# `/proc/<pid>/environ` and is inherited by every child — which is why the Makefile targets
# take no passphrase variable: `make backup PASSPHRASE=x` puts it on make's own argv AND
# exports it to every recipe child. So: read from stdin, handed to `openssl` on a file
# descriptor opened from a shell builtin, and never written anywhere else. The tar stream
# occupies stdin by the time openssl runs, which is why the passphrase needs fd 3.
#
# The file lands in `<OPENASSIST_HOME>/backups` (the environment's OPENASSIST_HOME, else the checkout's `.env`'s, else ~/.openassist), the folder the
# console mounts. `OPENASSIST_BACKUP_DIR` overrides it; `deploy/journey.py` sets it so a gate run does not accumulate archives beside the owner's.
#
# It refuses without `OPENASSIST_PROJECT` for `deploy/reset.sh`'s reason — that file's
# header is the canonical statement. Backing up is not destructive, but a backup of the
# wrong stack is a file somebody will later restore ONTO the right one.
set -euo pipefail

VOLUMES=(secrets memory memwrite policy)

if [ -z "${OPENASSIST_PROJECT:-}" ]; then
  echo "backup: refusing. Name the project:" >&2
  echo "  OPENASSIST_PROJECT=<project> bash deploy/backup.sh < passphrase.txt   (in a checkout: make backup)" >&2
  echo "  (\`docker compose ls\` lists the ones on this machine)" >&2
  exit 2
fi

PROJECT="$OPENASSIST_PROJECT"

# A PROJECT THAT DOES NOT EXIST IS A REFUSAL, NOT AN EMPTY BACKUP. `docker run -v name:...`
# CREATES a missing named volume, so one transposed letter would otherwise produce a
# well-formed encrypted archive of four empty directories, print its reassuring lines, and
# leave four stray volumes behind — a backup somebody would find out about while restoring.
missing=()
for volume in "${VOLUMES[@]}"; do
  docker volume inspect "${PROJECT}_${volume}" > /dev/null 2>&1 || missing+=("${PROJECT}_${volume}")
done
if [ ${#missing[@]} -gt 0 ]; then
  echo "backup: refusing. These volumes do not exist: ${missing[*]}" >&2
  echo "backup: is $PROJECT the project you meant? \`docker compose ls\` lists them." >&2
  exit 2
fi

# OPENASSIST_HOME (~/.openassist by default), NOT the repo folder (step 2b, ruling 9): the checkout is source only, and
# an encrypted copy of the vault sitting beside a working tree this project stages with
# `git add -A` is one keystroke from being committed even encrypted.
STATE_HOME="${OPENASSIST_HOME:-}"
if [ -z "$STATE_HOME" ] && [ -f "$(dirname "${BASH_SOURCE[0]}")/../.env" ]; then
  STATE_HOME="$(grep -m1 '^OPENASSIST_HOME=' "$(dirname "${BASH_SOURCE[0]}")/../.env" | cut -d= -f2- || true)"
fi
OUT_DIR="${OPENASSIST_BACKUP_DIR:-${STATE_HOME:-$HOME/.openassist}/backups}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$OUT_DIR/$PROJECT-$STAMP.tar.enc"

IFS= read -rs PASSPHRASE || true
if [ -z "${PASSPHRASE:-}" ]; then
  echo "backup: refusing. The passphrase comes on stdin, and it was empty:" >&2
  echo "  OPENASSIST_PROJECT=$PROJECT bash deploy/backup.sh < passphrase.txt" >&2
  exit 2
fi

# BEFORE THE MKDIR, so the directory holding every encrypted copy of the vault is created
# 0700 rather than at whatever the caller's default happens to be. The `chmod` below is
# belt to this: one of the two is enough and having both is cheap.
umask 077
mkdir -p "$OUT_DIR"

echo "backup: project $PROJECT"
echo "backup: the vault, your notes, their write trail, and the endpoints and rules you"
echo "backup: approved. NOT your conversations, approvals or spend — a reset drops those."

# READ-ONLY MOUNTS, so a backup cannot be the thing that damages what it is backing up.
# `--user 0:0` because the volumes belong to the table's uids (deploy/uids.table) and `/v` inside the image does not
# exist at all — Docker creates it root-owned, which the image's own user cannot write into
# even to hold a mount point. Root here reads four volumes and writes a tar to stdout.
# The archive's top level is the four volume names and nothing above them: `tar tf` on a decrypted file is then a
# readable answer to "what is in this".
# NOT `tar`: `core.db.backup.snapshot` writes the archive, so the stack can stay up. A live SQLite database (hostd's
# `spend.db`) goes in as SQLite's own copy, never read file by file while its writer checkpoints; and the two files of
# the policy volume that only go one way stay out (`core.db.backup.archive.NEVER`; `restore.sh` leaves them alone too).
# Putting back a token file older than a revoke would make a token the owner revoked work again, and a ledger older
# than a run would let the clock take that run again. Client tokens are made again on a machine restored from nothing.
# A BACKUP THAT FAILS HALF WAY LEAVES NO FILE: a file there is one somebody will later trust.
trap 'rm -f "$OUT"; echo "backup: it did not finish, and the partial file was removed" >&2' ERR
docker run --rm --user 0:0 --network none \
  -v "${PROJECT}_secrets:/v/secrets:ro" \
  -v "${PROJECT}_memory:/v/memory:ro" \
  -v "${PROJECT}_memwrite:/v/memwrite:ro" \
  -v "${PROJECT}_policy:/v/policy:ro" \
  --entrypoint python openassist:local -I -m core.db.backup.snapshot /v "${VOLUMES[@]}" \
  | openssl enc -aes-256-cbc -pbkdf2 -salt -pass fd:3 -out "$OUT" \
    3< <(printf '%s' "$PASSPHRASE")
trap - ERR

chmod 600 "$OUT"
echo "backup: wrote $OUT ($(wc -c < "$OUT" | tr -d ' ') bytes, 0600)"

# THE HEALTH PAGE'S "LAST BACKUP": this file is on the machine, out of the console's sight, so its time goes into the data
# volume (`core.db.backup.archive.LAST`), owned like the volume's top. A stamp that cannot be written leaves the backup good.
if docker volume inspect "${PROJECT}_state" > /dev/null 2>&1; then
  docker run --rm --user 0:0 --network none -v "${PROJECT}_state:/data" --entrypoint sh openassist:local -c \
    'printf "%s\n" "$1" > /data/last-backup && chown --reference=/data /data/last-backup && chmod 0640 /data/last-backup' \
    _ "$(date +%s)" \
    || echo "backup: the Health page could not be told of this backup; the file above is whole" >&2
fi
echo "backup: it opens with that passphrase and nothing else. There is no way to recover"
echo "backup: the contents without it — not from this machine and not from us."
