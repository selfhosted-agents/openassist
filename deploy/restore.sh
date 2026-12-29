#!/usr/bin/env bash
#
# PUT THE FOUR BACK. The other half of `deploy/backup.sh`, and the half that proves the
# first one was worth taking: a backup nobody has restored is a file, not a backup.
#
# It takes the encrypted archive as its argument and the passphrase on stdin — see
# `deploy/backup.sh`'s header for why the passphrase never reaches a command line, and
# `deploy/reset.sh`'s for why neither script will guess which stack it is pointed at.
#
# **THE STACK GOES DOWN FIRST.** Extracting the vault under a running `vault` means
# replacing the key file beneath a process holding it open; extracting `memory` under a
# running `agent` means changing notes beneath a turn reading them.
#
# **IT EXTRACTS OVER WHAT IS THERE AND REMOVES NOTHING OF THE FOUR.** A restore that emptied the
# volumes first would have a failure mode of an empty vault: the window between "the only
# copy of the master key is gone" and "the archive turned out not to contain it" is a window
# this refuses to open. So a note written since the backup survives a restore, and so does a
# credential enrolled since. That is a deliberate asymmetry with `reset`, which may remove
# because everything it removes is derivable or is history somebody asked to be rid of.
#
# **THE ONE THING IT EMPTIES IS `/audit/parked/`, with the stack down.** A park is a call the sentinel wrote down
# for the owner's morning (docs/specs/park-resume.md), the archive never holds one, and `sync` re-files every park on
# `audit` as a card, including a call a compromised agent made the sentinel park, which is likely why the owner is
# restoring. A card is derivable (the task parks again at its next run) and a park that came back would be a tap on
# a call from before the restore, so none comes back. Only `parked/`: the ledger beside it (holds, spent approvals,
# the chain) is the record of what the sentinel decided and is never touched here.
set -euo pipefail

VOLUMES=(secrets memory memwrite policy)

if [ -z "${OPENASSIST_PROJECT:-}" ]; then
  echo "restore: refusing. Name the project:" >&2
  echo "  OPENASSIST_PROJECT=<project> bash deploy/restore.sh ~/.openassist/backups/<name>.tar.enc < pass.txt   (in a checkout: make restore FILE=...)" >&2
  echo "  (\`docker compose ls\` lists the ones on this machine)" >&2
  exit 2
fi

PROJECT="$OPENASSIST_PROJECT"
ARCHIVE="${1:-}"
if [ -z "$ARCHIVE" ] || [ ! -f "$ARCHIVE" ]; then
  echo "restore: refusing. Name the file to restore from:" >&2
  echo "  OPENASSIST_PROJECT=$PROJECT bash deploy/restore.sh ~/.openassist/backups/<name>.tar.enc" >&2
  exit 2
fi

IFS= read -rs PASSPHRASE || true
if [ -z "${PASSPHRASE:-}" ]; then
  echo "restore: refusing. The passphrase comes on stdin, and it was empty." >&2
  exit 2
fi

echo "restore: project $PROJECT, from $ARCHIVE"

# EVERYTHING THAT CAN BE CHECKED IS CHECKED WHILE THE STACK IS STILL UP. A wrong
# passphrase, a truncated file, a tar this build cannot read, or an archive of something
# else entirely must all be found before anything comes down — the alternative is finding
# out with the containers stopped and the volumes half-written.
#
# AND IT CHECKS WHAT IS IN IT, not merely that it decrypts. The refusal used to say "or it
# is not an archive this build wrote" while looking at nothing but whether `tar` could read
# the stream: an archive of somebody's home directory passed, went straight to `down`, and
# extracted over the volumes. The four top-level names are the thing that earns the sentence.
if ! LISTING="$(openssl enc -d -aes-256-cbc -pbkdf2 -in "$ARCHIVE" -pass fd:3 \
                 3< <(printf '%s' "$PASSPHRASE") 2>/dev/null | tar -tf - 2>/dev/null)"; then
  echo "restore: refusing. That file did not open with that passphrase, or it is not a" >&2
  echo "restore: readable archive. Nothing was changed." >&2
  exit 3
fi

# WHICHEVER OF THE FOUR IT HOLDS, AND NOTHING ELSE. `make backup` writes all four. The backup the console makes (Settings > Advanced) holds three, because the
# console does not mount the vault, so a file with no `secrets` is a whole backup of what it names. Extraction writes only what the archive holds, so the vault is
# left as it is, never emptied. A name that is none of the four, or an archive that holds nothing, is still refused before anything comes down.
HELD="$(printf '%s\n' "$LISTING" | awk -F/ 'NF {print $1}' | sort -u | tr '\n' ' ')"
WANTED="$(printf '%s\n' "${VOLUMES[@]}" | sort -u | tr '\n' ' ')"
STRANGE=""
for held in $HELD; do
  case " ${VOLUMES[*]} " in *" $held "*) ;; *) STRANGE="$STRANGE $held" ;; esac
done
if [ -z "${HELD// /}" ] || [ -n "$STRANGE" ]; then
  echo "restore: refusing. That archive holds [$HELD] and this build restores any of [$WANTED], and nothing else." >&2
  echo "restore: Nothing was changed." >&2
  exit 3
fi

# EVERY MEMBER STAYS IN ITS OWN VOLUME, LINKS INCLUDED, and this is checked with the stack still up. The listing above sees only the first component of each name, and the
# extraction below is a root `tar -x --overwrite` into all four volumes: a hard link in `memory/` to `secrets/.vault-key` (tar looks a hard link up from the root of the archive)
# would plant the vault's key among the notes the agent reads, and a symbolic link out of its volume would let a later member be written through it. `archive_members.py`
# applies `member_ok` of `core/db/backup/archive.py`, the rule the console's staging applies, to every member. It needs python3 and the check is not skipped without it: a
# machine that cannot run it refuses, because an archive that was not looked at is not one to extract as root.
if ! OUTSIDE="$(openssl enc -d -aes-256-cbc -pbkdf2 -in "$ARCHIVE" -pass fd:3 \
                 3< <(printf '%s' "$PASSPHRASE") 2>/dev/null \
                 | python3 -I "$(dirname "${BASH_SOURCE[0]}")/archive_members.py" 2>&1 >/dev/null)"; then
  echo "restore: refusing. A member of that archive leaves its own volume, or is a pipe or a device (or the check could not run):" >&2
  echo "restore:   ${OUTSIDE:-no reason given}" >&2
  echo "restore: Nothing was changed." >&2
  exit 3
fi

bash "$(dirname "${BASH_SOURCE[0]}")/keep-logs.sh" "$PROJECT"
docker compose -p "$PROJECT" down --remove-orphans

# THE STACK COMES BACK UP WHATEVER HAPPENS NEXT. Without this, any failure in the pipeline
# below lands between the `down` above and the `up` at the end — the stack off, the volumes
# half-written, and a docker error as the only account of it. That is precisely the outcome
# the ordering above exists to prevent, and the ordering cannot cover a failure inside the
# extraction itself.
trap 'echo "restore: the extraction failed; bringing the stack back up." >&2; \
      docker compose -p "$PROJECT" up -d --remove-orphans --wait || true' ERR

# `--user 0:0` for backup's reason: `/v` does not exist in the
# image and a fresh volume arrives root-owned. Root extracts, and tar restores each file's
# recorded owner; the `up` below runs `volume-init-*`, which brings an archive written under
# older uids to deploy/uids.table.
# `--overwrite` because a restore that skipped every file already there would be a no-op
# wearing a success message.
# TWO FILES ARE NEVER WRITTEN BACK, whatever the archive holds: `client-tokens.json` and
# `job-ledger.json` record things that only go one way. A token file older than a revoke would
# make a revoked token work again; a ledger older than a run would let the clock take that run
# again. A file `backup.sh` made before they were left out holds them, which is why this
# excludes them as well. The list is `core.db.backup.archive.NEVER`. `--anchored`, because GNU tar matches an exclude after any `/` unless told not to, and would also skip a
# note that is called `memory/policy/client-tokens.json`.
openssl enc -d -aes-256-cbc -pbkdf2 -in "$ARCHIVE" -pass fd:3 \
  3< <(printf '%s' "$PASSPHRASE") \
  | docker run --rm -i --user 0:0 \
    -v "${PROJECT}_secrets:/v/secrets" \
    -v "${PROJECT}_memory:/v/memory" \
    -v "${PROJECT}_memwrite:/v/memwrite" \
    -v "${PROJECT}_policy:/v/policy" \
    --entrypoint tar openassist:local -xf - --overwrite \
    --anchored --exclude=policy/client-tokens.json --exclude=policy/job-ledger.json \
    -C /v

# A DATABASE PUT BACK STARTS WITHOUT AN OLD JOURNAL. Still with the stack down: a `-wal` left beside a database the
# archive replaced (its writer was killed, not stopped) belongs to the old file, and SQLite would replay it onto the
# restored pages. `core.db.backup.snapshot --settle` removes only those; a database the archive did not hold keeps its own.
printf '%s\n' "$LISTING" | docker run --rm -i --user 0:0 --network none \
  -v "${PROJECT}_secrets:/v/secrets" \
  -v "${PROJECT}_memory:/v/memory" \
  -v "${PROJECT}_memwrite:/v/memwrite" \
  -v "${PROJECT}_policy:/v/policy" \
  --entrypoint python openassist:local -I -m core.db.backup.snapshot --settle /v

# NO PARK COMES BACK. Still with the stack down, after the extraction (a restore that failed to extract changes nothing): the
# directory stays, with its owner and mode, and what is in it goes, the `<id>.spent` markers with the `<id>.json` files. The
# `audit` volume is mounted here for this and for nothing else.
docker run --rm --user 0:0 \
  -v "${PROJECT}_audit:/v/audit" \
  --entrypoint sh openassist:local -c \
  'if [ -d /v/audit/parked ]; then find /v/audit/parked -mindepth 1 -delete; fi'

docker compose -p "$PROJECT" up -d --remove-orphans --wait
trap - ERR

# AND THE INDEX IS REBUILT, for the reason `deploy/reset.sh` records: the note count a
# person sees is derived from a table on `state`, which this deliberately does not carry.
# Without this, every restored note lands on disk and search finds none of them — which
# is the whole failure on the machine this feature exists for, a fresh install with an empty
# database. Item 5.7 found it in `reset` and it came straight back in the twin.
echo "restore: rebuilding the keyword index over the notes that came back."
docker compose -p "$PROJECT" exec -T console openassist memory reindex

echo "restore: what that file held (the vault, the notes, their write trail and the approved endpoints, or the"
echo "restore: ones of them it names) is as it was when the file was written. Anything added since is still there —"
echo "restore: this writes over, it does not empty. Client tokens and the job ledger are not restored: a token"
echo "restore: you revoked stays revoked. No call a task parked for you comes back: the cards are cleared, and a task"
echo "restore: parks again at its next run."
