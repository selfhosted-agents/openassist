"""A backup restores, the Health page then has no `fail` row and knows that backup, a reset keeps what matters, and a reset refuses to guess the stack."""

from __future__ import annotations

import json
import shlex
import subprocess
import time

from . import kit as J
from . import chat as C


def _script(name: str, *args: str, timeout: int, stdin: str | None = None, env: dict | None = None):
    """`deploy/<name>` on this stack (`journey_env`, docker's own `COMPOSE_FILE`), and both its streams as one."""
    done = subprocess.run(["bash", str(J.REPO / "deploy" / name), *args], cwd=J.REPO, check=False, timeout=timeout,
                          capture_output=True, text=True, input=stdin, env=env or J.journey_env())
    return done, ((done.stdout or "") + (done.stderr or "")).strip()


def _tail(said: str, n: int) -> str:
    return " ".join(said.split())[-n:]


def assert_a_reset_keeps_what_matters(bearer: str) -> None:
    """`make reset`, driven with the journey's own compose files: it runs last, since it destroys what every wall reads."""
    before = C._note_counts(bearer)
    seen_before = C._history_counts()
    # All four counts, or the matching after-assertion is vacuous (a dict of counts is truthy at zero).
    J.say("there is history to lose before the reset",
          (seen_before.get("sessions") or 0) > 0 and (seen_before.get("events") or 0) > 0
          and (seen_before.get("approvals") or 0) > 0 and sum(before.values()) > 0,
          f"{json.dumps(seen_before)}, notes {sum(before.values())}")
    before_volumes = _volume_ages()
    done, said = _script("reset.sh", timeout=600)
    J.say("the reset ran to the end", done.returncode == 0, _tail(said, 200))
    # On its own line: `docker volume rm` echoes every name it removed, so "anywhere in the output" proves nothing.
    announced = [ln for ln in said.splitlines() if ln.startswith("reset: this drops")]
    J.say("and said which three it was about to drop",
          len(announced) == 1 and f"{J.PROJECT}_state" in announced[0]
          and f"{J.PROJECT}_audit" in announced[0] and f"{J.PROJECT}_anchor" in announced[0],
          str(announced)[:200])
    if done.returncode != 0:
        return

    # Identity, not existence: `up --wait` recreates the dropped volumes empty, so a reset is the five named being NEW
    # and the rest keeping their stamp. `anchor` goes with `audit` (a kept head would read as tamper on a rebuilt ledger);
    # `skills` and `documents` go with `state`, whose rows name them. The set is the compose file's own.
    now = _volume_ages()
    expected = {f"{J.PROJECT}_{v}" for v in (J.compose("config", "--volumes", check=False).stdout or "").split()}
    remade = {v for v in now if before_volumes.get(v) != now.get(v)}
    J.say("all the volumes are there, and exactly the five it named are new",
          f"{J.PROJECT}_state" in expected and expected <= set(now)
          and remade == {f"{J.PROJECT}_{v}" for v in ("state", "audit", "anchor", "skills", "documents")},
          f"remade {sorted(remade)}; missing {sorted(expected - set(now))}; after {sorted(now)}")

    # The marker is re-read: a reset recreates the container that carries it.
    code, health = J.get(f"http://127.0.0.1:{J.PORT}/api/v1/health", bearer=bearer, timeout=30)
    J.say("the door comes back, and is still the journey's own",
          code == 200 and (J.last_json(health) or {}).get("instance") == "journey", f"HTTP {code}: {health[:160]}")
    after = C._note_counts(bearer)
    J.say("the notes are exactly as they were", after == before, f"before {before}, after {after}")
    J.say("and the owner can still sign in, because the account is in the vault as well", bool(C._signed_in()), "")
    kept_row = _provider_row(bearer)
    J.say("the key is still held, because the vault was not touched", kept_row.get("has_key") is True, json.dumps(kept_row)[:200])
    J.say("and the endpoint somebody approved is still granted",
          kept_row.get("endpoint_source") == "approved", json.dumps(kept_row)[:200])
    # The cached model listings lived on `state`; the door refills them on the way up.
    for _ in range(20):
        offered = [r for r in J._picker_rows(bearer) if r.startswith("custom/")]
        if offered:
            break
        time.sleep(1)
    J.say("the model lists refilled themselves as the door came up", bool(offered), str(offered))
    seen_after = C._history_counts()
    J.say("the conversations, the spend and the decided approvals are gone",
          seen_after.get("sessions") == 0 and seen_after.get("events") == 0 and seen_after.get("approvals") == 0,
          f"before {json.dumps(seen_before)}, after {json.dumps(seen_after)}")


def assert_a_backup_can_be_restored(bearer: str) -> None:
    """Back up, take the notes and the provider away through the product's routes, restore: both must come back.

    The scripts take the passphrase on stdin; this wall's own listing puts a declared throwaway in a `bash -c` argv.
    """
    passphrase = "a journey passphrase, and it is not a secret\n"
    # The note this wall and the reset's count on, kept the owner's way. No chat turn here writes one (each is a machine's
    # chat), and the nightly security reader's note lands only when the stack comes up inside its 20-hour catch-up grace:
    # inside a fixed overnight window it does not, and every count below read 0.
    code, kept = J.post(J._door("/memory/claims"), {"text": "The journey keeps this note through a backup", "target": {"day": True}},
                        bearer=bearer)
    planted = C._note_counts(bearer)
    J.say("the owner keeps a note before the backup, so there are notes to lose",
          code == 200 and (planted.get("files") or 0) > 0 and (planted.get("indexed") or 0) > 0,
          f"HTTP {code}: {kept[:120]}; now {planted}")
    out_dir = J.JOURNEY_HOME / "backups"           # dies with this run's temp home
    took, said = _script("backup.sh", timeout=300, stdin=passphrase, env=J.journey_env(OPENASSIST_BACKUP_DIR=str(out_dir)))
    written = sorted(out_dir.glob("*.tar.enc")) if out_dir.exists() else []
    J.say("a backup runs and writes one encrypted file",
          took.returncode == 0 and len(written) == 1, f"exit {took.returncode}: {_tail(said, 160)}")
    if not written:
        return
    archive = written[0]
    J.say("and it is readable by nobody else", archive.stat().st_mode & 0o077 == 0, oct(archive.stat().st_mode))
    # Opened and listed: the four volumes that cannot be rebuilt, and never `state`.
    listed = subprocess.run(
        f"openssl enc -d -aes-256-cbc -pbkdf2 -in {archive} -pass fd:3 "
        f"3< <(printf '%s' {shlex.quote(passphrase.strip())}) | tar -tf -",
        shell=True, executable="/bin/bash", check=False, capture_output=True, text=True, timeout=120)
    tops = sorted({line.split("/")[0] for line in (listed.stdout or "").splitlines() if line.strip()})
    J.say("the archive holds the four that cannot be rebuilt — and nothing else",
          tops == ["memory", "memwrite", "policy", "secrets"], str(tops))

    # A wrong passphrase is refused before the stack comes down, and the stack is measured still up.
    refused, told = _script("restore.sh", str(archive), timeout=120, stdin="not the passphrase\n")
    still_up, _ = J.get(f"http://127.0.0.1:{J.PORT}/api/v1/health", bearer=bearer, timeout=20)
    J.say("a wrong passphrase is refused before anything comes down",
          refused.returncode != 0 and "did not open" in told and still_up == 200,
          f"exit {refused.returncode}, door {still_up}: {_tail(told, 140)}")

    # Taken away from two of the four volumes, so a restore that drops `memory` cannot pass on the vault alone.
    wiped, notes_before = C._wipe_the_notes_and_reindex(bearer)
    dropped = J.last_json(C._delete_provider(bearer)) or {}
    J.say("forgetting the provider drops the key and the endpoint",
          dropped.get("key_forgotten") is True and dropped.get("endpoint_forgotten") is True, json.dumps(dropped)[:160])
    gone = _provider_row(bearer)
    J.say("and the door agrees they are gone",
          gone.get("has_key") is False and gone.get("endpoint_source") != "approved", json.dumps(gone)[:200])

    put_back, said = _script("restore.sh", str(archive), timeout=600, stdin=passphrase)
    J.say("the restore runs to the end", put_back.returncode == 0, f"exit {put_back.returncode}: {_tail(said, 200)}")
    if put_back.returncode != 0:
        return
    # The count a person sees: files back without a reindex read, everywhere, as a restore that lost them.
    J.say("the notes are back, and the index counts them again",
          sum(notes_before.values()) > 0 and C._note_counts(bearer) == notes_before,
          f"before {notes_before}, after {C._note_counts(bearer)}")
    back = _provider_row(bearer)
    J.say("the key is in the vault again", back.get("has_key") is True, json.dumps(back)[:200])
    J.say("and the endpoint somebody approved is granted again",
          back.get("endpoint_source") == "approved" and back.get("base_url") == J.STUB_BASE_URL, json.dumps(back)[:200])


def assert_the_health_page_has_no_fail_row_and_knows_the_backup(bearer: str) -> None:
    """`GET /health/checks` on the stack every wall above has used, after `make backup` stamped its data volume (`core.db.backup.archive.LAST`)."""
    code, said = J.get(J._door("/health/checks"), bearer=bearer, timeout=60)
    rows = (J.last_json(said) or {}).get("rows") or []
    # This stack pins a model on each turn and never chooses one per role, so the `model:unchosen` row and a job's
    # `model:<role>` row saying the vault refuses the model that job falls back to (a model it never chose) are true
    # fails here and are left out; every other row (services, disk, backup, plugins, channels) must not fail.
    failed = [f"{r.get('id')}: {r.get('sentence')}" for r in rows
              if r.get("state") == "fail"
              and r.get("id") != "model:unchosen"
              and not (str(r.get("id", "")).startswith("model:") and "the vault refuses its calls" in str(r.get("sentence", "")))]
    J.say("the Health page answers with its rows, the disk and the last backup among them",
          code == 200 and {"disk", "backup"} <= {r.get("id") for r in rows}, f"HTTP {code}: {said[:160]}")
    J.say("and no row of it is a fail but the role choices this stack never makes", code == 200 and not failed, "; ".join(failed)[:400])
    backup = next((r for r in rows if r.get("id") == "backup"), {})
    J.say("and it knows of the backup the machine just made", backup.get("state") == "ok", json.dumps(backup)[:200])


def _provider_row(bearer: str) -> dict:
    """The `custom` row as `GET /providers` reports it, or `{"http": code}`."""
    code, said = J.get(f"http://127.0.0.1:{J.PORT}/api/v1/providers", bearer=bearer, timeout=30)
    rows = {r.get("slug"): r for r in (J.last_json(said) or {}).get("providers", [])}
    return rows.get("custom") or {"http": code}


def _volume_ages() -> dict[str, str]:
    """`{volume: created}` for this project: a reset keeps a volume's identity or makes a new one."""
    listed = subprocess.run(["docker", "volume", "ls", "-q", "--filter", f"name={J.PROJECT}_"],
                            check=False, capture_output=True, text=True, timeout=60).stdout.split()
    return {name: (subprocess.run(["docker", "volume", "inspect", "--format", "{{.CreatedAt}}", name],
                                  check=False, capture_output=True, text=True, timeout=60).stdout or "").strip()
            for name in listed}


def assert_reset_refuses_to_guess_which_stack() -> None:
    """`deploy/reset.sh` with no project named refuses: compose would otherwise resolve the owner's live stack."""
    # `COMPOSE_PROJECT_NAME` is set so that, should the guard fail, the destruction lands on a probe project.
    done, said = _script("reset.sh", timeout=60, env={
        **{k: v for k, v in J.journey_env().items() if k != "OPENASSIST_PROJECT"},
        "COMPOSE_PROJECT_NAME": f"{J.PROJECT}-refusal-probe"})
    J.say("a reset with no project named refuses and destroys nothing",
          done.returncode != 0 and "refusing" in said.lower(), f"exit {done.returncode}: {' '.join(said.split())[:160]}")
