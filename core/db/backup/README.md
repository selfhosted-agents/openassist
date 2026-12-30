# core.db.backup

What the owner can put in a folder they mounted, and what the console checks before a restore. **The restore itself
is never here**: it writes over the notes, their write trail and the rules the console reads, so it runs with the
stack down (`deploy/restore.sh`, the passphrase on stdin; wall W13). The console has no route out (wall W2): the
owner mounts a host folder into the console service and names it with `OPENASSIST_BACKUP_DIR`; a NAS is reached only
if the owner mounted it on the host first.

- `seal.py`: `Salted__`, a salt, AES-256-CBC, key and iv from PBKDF2-HMAC-SHA256 (10 000 rounds), exactly what
  `openssl enc -aes-256-cbc -pbkdf2` writes, so `deploy/backup.sh` and `deploy/restore.sh` files open here and back.
  A wrong passphrase, a damaged file and a non-backup are one `BadSeal`.
- `archive.py`: `member_ok` keeps every member inside its own volume (hard links read from the archive root,
  symbolic links from their own folder). `stage` applies it, and so does `deploy/restore.sh` (through
  `deploy/archive_members.py`) before it stops the stack.
- `backup.py`: the `memory`, `memwrite` and `policy` volumes into one sealed file, owner-only, never over
  another, removed if it fails half way.
- `restore.py`: `stage` reads a file through while the stack is up, so a bad passphrase is found early, and
  records size and time (never a checksum of text) of the first 400 notes; `verify` compares them afterwards, the
  console's only evidence that a restore ran.
- `snapshot.py`: `deploy/backup.sh`'s archive of the four volumes with the stack up. Each SQLite database is SQLite's
  own copy (backup API, read-only), never read file by file while its writer checkpoints, and its journals stay out;
  `--settle` is `deploy/restore.sh`'s last step, which drops a leftover journal beside a database it put back.
- `folder.py`: every name is checked against a backup's shape; the walk opens each entry without following
  a link, relative to its listed folder, because the agent writes the notes and a name looked up twice can be a link.

**Left out:** the vault (the console does not mount it; `bash deploy/backup.sh` on the machine includes it, and a file with no
`secrets` leaves the vault as it is); the skill bundles (they return with the plugin); the file index (derived);
client tokens and the job ledger (`NEVER` in `archive.py`): an older file would revive a revoked token or let
the clock run a job twice, so neither is sealed, and `deploy/restore.sh` never writes them back.

State: one file per backup in the owner's folder, kept until the owner removes it; nothing in the database.
`deploy/backup.sh` also leaves `archive.LAST` in the data folder; `backup.last_at` is the later of it and the folder's newest
file, which the Health page's last-backup row reads.
Tests: `tests/backup/`, `tests/api/test_backup.py`, `frontend/tests/settings-backup.test.tsx`.
