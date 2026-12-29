"""A restore must not roll back `client-tokens.json` (a revoked token stays revoked) or `job-ledger.json` (what the clock took stays taken): `core.db.backup.archive.NEVER`
names them, `backup.sh`'s archive (`core.db.backup.snapshot`) leaves them out by that list, and `restore.sh` excludes the same two names."""

from __future__ import annotations

import io
import re
import subprocess
import tarfile
from pathlib import Path


from core.db.backup.archive import NEVER
from core.security import client_tokens, jobledger

REPO = Path(__file__).resolve().parents[2]


def _excludes(script: str) -> list[str]:
    body = "\n".join(ln for ln in (REPO / "deploy" / script).read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
    return re.findall(r"--exclude=(\S+)", body)


def test_the_restore_excludes_are_anchored_because_gnu_tar_would_skip_a_note_of_that_name_too():
    """Without `--anchored`, GNU tar would also skip a note named `memory/policy/client-tokens.json`."""
    body = "\n".join(ln for ln in (REPO / "deploy" / "restore.sh").read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
    assert "--anchored --exclude=" in body


def test_the_names_are_the_two_files_the_console_keeps_for_what_only_goes_one_way():
    assert NEVER == (f"policy/{client_tokens.FILE}", f"policy/{jobledger.FILE}")


def test_restore_excludes_exactly_those_names():
    assert sorted(_excludes("restore.sh")) == sorted(NEVER), "deploy/restore.sh and core.db.backup.archive.NEVER name different files"


def test_the_backup_archive_leaves_out_exactly_those_names_and_only_at_the_top_of_their_volume(tmp_path):
    """`backup.sh` writes its archive with `core.db.backup.snapshot`, which reads the list itself; a note of the same name is kept."""
    from core.db.backup import snapshot
    assert "-m core.db.backup.snapshot /v" in (REPO / "deploy" / "backup.sh").read_text(encoding="utf-8")
    for name in (*NEVER, "policy/policy-overlay.json", "memory/policy/client-tokens.json"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("{}")
    out = io.BytesIO()
    snapshot.write(tmp_path, ["memory", "policy"], out)
    names = set(tarfile.open(fileobj=io.BytesIO(out.getvalue())).getnames())
    assert not set(NEVER) & names
    assert {"policy/policy-overlay.json", "memory/policy/client-tokens.json"} <= names


def _archive(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def test_the_restore_scripts_tar_flags_leave_those_two_files_as_they_are_even_in_a_file_that_holds_them(tmp_path):
    """An archive made before the list existed holds both files; extracted with `restore.sh`'s flags they stay as the volume has them."""
    volume = tmp_path / "v"
    (volume / "policy").mkdir(parents=True)
    (volume / "policy" / "client-tokens.json").write_text('{"tokens": [{"id": "a", "revoked_ms": 5}]}')
    (volume / "policy" / "job-ledger.json").write_text('{"presses": {}, "claims": {"[\\"brief\\",9]": 9}}')
    (volume / "policy" / "policy-overlay.json").write_text("{}")
    old = _archive({"policy/client-tokens.json": b'{"tokens": [{"id": "a", "revoked_ms": null}]}', "policy/job-ledger.json": b'{"presses": {}, "claims": {}}',
                    "policy/policy-overlay.json": b'{"allow": ["x"]}'})
    archive = tmp_path / "old.tar"
    archive.write_bytes(old)
    flags = [f"--exclude={name}" for name in _excludes("restore.sh")]
    subprocess.run(["tar", "-xf", str(archive), *flags, "-C", str(volume)], check=True)
    assert '"revoked_ms": 5' in (volume / "policy" / "client-tokens.json").read_text(), "a revoked token stays revoked"
    assert '"brief' in (volume / "policy" / "job-ledger.json").read_text(), "a run the clock took stays taken"
    assert (volume / "policy" / "policy-overlay.json").read_text() == '{"allow": ["x"]}', "everything else the file holds is still put back"
