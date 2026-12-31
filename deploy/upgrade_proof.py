#!/usr/bin/env python3
"""`write` and `check`: what an update must not lose, for the weekly's `upgrade` job (`.github/workflows/weekly.yml`).

**THE ORDER.** The job installs the previous release as a person does, runs `write` on it, runs `./install.sh update` to the images built
from the commit under test, then runs `check`. The two share one small file (`--state`), and nothing else.

**WHAT `write` KEEPS** (through the product's own doors, as `deploy/ui_journeys.py` makes its account and `deploy/journey/restore.py` its note):
an owner; a model, which is the journey's stub (`deploy/stub_provider.py`) played as a model server on THIS machine, reached as a person's own
Ollama or router is, at `host.docker.internal:<port>`, so the install needs no compose override and no secret; a memory note; and a chat, one
turn answered by that model. The stub listens on ONE address, the one `host.docker.internal` means to the stack's containers (`machine_host`), and
never on every interface: its inspection and control routes carry no login.

**WHAT `check` FINDS** on the updated stack: the build is not the one `write` saw (an update that changed nothing proves nothing); the owner signs
in; the note is there; the chat reads back whole (the question and the answer, each equal to the text `write` read, not only holding the codeword);
the model's key and endpoint are still granted and its chain still chosen; and a NEW turn in the same chat is answered by the model on the key the
vault held all along. The checks are `deploy/journey/kit.py`'s, so they print as the journey does.

    OPENASSIST_DIR=<the install's directory> OPENASSIST_HOME=<the install's home> UPGRADE_PORT=18081 python3 deploy/upgrade_proof.py write --state state.json
    ... ./install.sh update ...
    OPENASSIST_DIR=<the install's directory> OPENASSIST_HOME=<the install's home> UPGRADE_PORT=18081 python3 deploy/upgrade_proof.py check --state state.json

Standard library only, as the journey's kit is: the runner has no project environment for it.
"""

from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Mapping
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "deploy")]

#: Where the stack's console is published, and the port the stub listens on, on this machine. 3001, 8766 and the Ollama port are the three the vault's
#: proxy admits on the host (`docker-compose.yml`, `smokescreen`).
DEFAULT_PORT = 18081
DEFAULT_STUB_PORT = 3001
#: What the owner's note says. Spelled with this run's own token, so a note an earlier run left cannot be mistaken for it.
NOTE = "The upgrade proof keeps this note through an update"


def _kit():
    """`deploy/journey/kit.py` and `deploy/ui_journeys.py`, imported late: the path is set above, and a test can stand in for either."""
    from journey import kit as J  # noqa: PLC0415
    import ui_journeys as U  # noqa: PLC0415
    return J, U


def machine_host(environ: Mapping[str, str] = os.environ) -> str:
    """The one address the stack's containers reach this machine at, which is `host.docker.internal` inside them and so where the stub must listen:
    what `UPGRADE_STUB_HOST` names, else the `OPENASSIST_MACHINE_HOST_IP` the install wrote to `.env` in `OPENASSIST_DIR` (`install.sh`, which asked
    the engine: 172.17.0.1 on Docker Engine). The stub is never given every interface, which would put its unauthenticated inspection and control
    routes on this machine's network (AGENTS.md, invariant 3); an address that is not one concrete IPv4 address stops the proof."""
    from doctor import dotenv_value  # noqa: PLC0415  (the reader the installer's own is held to; the path is set above)
    named = (environ.get("UPGRADE_STUB_HOST") or "").strip()
    if not named and environ.get("OPENASSIST_DIR"):
        env_file = Path(environ["OPENASSIST_DIR"]) / ".env"
        named = (dotenv_value(env_file.read_text(encoding="utf-8"), "OPENASSIST_MACHINE_HOST_IP") or "").strip() if env_file.is_file() else ""
    try:
        address = ipaddress.IPv4Address(named)
    except ValueError:
        raise SystemExit(f"upgrade-proof: the stub listens on the address the stack's containers reach this machine at, and {named!r} is not one: "
                         "set UPGRADE_STUB_HOST, or OPENASSIST_DIR to an install whose .env holds OPENASSIST_MACHINE_HOST_IP") from None
    if address.is_unspecified:
        raise SystemExit("upgrade-proof: the stub is never given every interface (0.0.0.0): name the one address the containers reach this machine at")
    return str(address)


@contextlib.contextmanager
def the_stub(host: str, port: int):
    """`deploy/stub_provider.py` on `host`:`port` alone for the length of the block; its log goes to the temp directory, not the job's."""
    log = Path(tempfile.gettempdir()) / f"upgrade-proof-stub-{port}.log"
    with log.open("ab") as out:
        proc = subprocess.Popen([sys.executable, str(REPO / "deploy" / "stub_provider.py")], stdout=out, stderr=subprocess.STDOUT,
                                env={**os.environ, "OPENASSIST_STUB_PORT": str(port), "OPENASSIST_STUB_HOST": host})
        try:
            for _ in range(50):
                try:
                    urllib.request.urlopen(f"http://{host}:{port}/_seen", timeout=2).read()
                    break
                except OSError:
                    time.sleep(0.2)
            else:
                raise SystemExit(f"upgrade-proof: the stub did not answer on {host}:{port}; see {log}")
            yield
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


def _identity(J) -> dict:
    code, said = J.get(f"http://127.0.0.1:{J.PORT}/api/v1/health", timeout=30)
    found = J.last_json(said) or {}
    return {"http": code, "version": found.get("version"), "build_hash": found.get("build_hash"), "ready": found.get("ready")}


def _setting(J, bearer: str, key: str):
    code, said = J.get(J._door("/settings"), bearer=bearer, timeout=30)
    rows = (J.last_json(said) or {}).get("settings") or []
    return next((row.get("value") for row in rows if row.get("key") == key), None)


def _transcript(J, bearer: str, session_id: str) -> tuple[str, str]:
    """What the user and the model said in one chat, each side as one string."""
    code, said = J.get(J._door(f"/sessions/{session_id}"), bearer=bearer, timeout=30)
    messages = (J.last_json(said) or {}).get("messages") or []
    return tuple("\n".join(str(m.get("content") or "") for m in messages if m.get("role") == role) for role in ("user", "assistant"))  # type: ignore[return-value]


def _ask(J, bearer: str, session_id: str, word: str) -> dict:
    """One turn on the stub's larger model, whose answer carries `word` back (it echoes every CODEWORD it was sent)."""
    return J.a_turn(bearer, session_id, {"content": f"say hello, and keep {word} in your answer", "model": "custom/stub-large"}, timeout=120)


def write(J, U, bearer: str, stub_port: int, state: Path) -> None:
    """The four things, and the file that names them."""
    J.STUB_BASE_URL = f"http://host.docker.internal:{stub_port}/v1"
    before = _identity(J)
    J.say("the previous release's console answers", before["http"] == 200 and before["ready"] is True, json.dumps(before))
    U.make_the_account(J)
    U.enrol_the_stub(J, bearer)
    note = f"{NOTE} ({secrets.token_hex(4)})"
    code, said = J.post(J._door("/memory/claims"), {"text": note, "target": {"day": True}}, bearer=bearer)
    J.say("the owner keeps a note", code == 200, f"HTTP {code}: {said[:160]}")
    session_id = J.a_session(bearer, "the upgrade proof's chat") or ""
    word = f"CODEWORD-{secrets.token_hex(3).upper()}"
    turn = _ask(J, bearer, session_id, word) if session_id else {"failed": "no chat", "names": []}
    user, answer = _transcript(J, bearer, session_id) if session_id else ("", "")
    J.say("the chat is answered by the model, and reads back", not turn["failed"] and "done" in turn["names"] and word in user and word in answer,
          f"{turn['failed'] or turn['names'][-3:]}; user {user[:80]!r}; answer {answer[:80]!r}")
    # The two texts as the previous release reads them back, whole: `check` compares what the updated stack reads to these, so a chat cut to its
    # codeword is as red as a lost one.
    state.write_text(json.dumps({"before": before, "note": note, "session": session_id, "word": word, "user": user, "answer": answer,
                                 "chain": J.CHAIN, "reader": _setting(J, bearer, "models.reader_class")}, indent=2) + "\n", encoding="utf-8")


def check(J, U, bearer: str, stub_host: str, stub_port: int, state: Path) -> None:
    """Everything `write` kept, on the stack the installer has since updated."""
    J.STUB_BASE_URL = f"http://host.docker.internal:{stub_port}/v1"
    kept = json.loads(state.read_text(encoding="utf-8"))
    now = _identity(J)
    same = (now["version"], now["build_hash"]) == (kept["before"]["version"], kept["before"]["build_hash"])
    J.say("the console answers, and it is not the build `write` saw", now["http"] == 200 and now["ready"] is True and not same,
          f"before {kept['before']['version']} {str(kept['before']['build_hash'])[:12]}, now {now['version']} {str(now['build_hash'])[:12]}")
    code, _said, headers = J.call(f"http://127.0.0.1:{J.PORT}/api/v1/login", method="POST", body={"username": U.OWNER, "password": U.PASSWORD},
                                  extra={"Origin": f"http://127.0.0.1:{J.PORT}"})
    J.say("the owner signs in with the same password", code == 200 and bool(J.cookie_from(headers)), f"HTTP {code}")
    code, said = J.get(J._door("/memory/claims?limit=100"), bearer=bearer, timeout=30)
    J.say("the note is still kept", code == 200 and kept["note"] in said, f"HTTP {code}")
    user, answer = _transcript(J, bearer, kept["session"])
    J.say("the chat reads back whole: the question and the model's answer", (user, answer) == (kept["user"], kept["answer"]),
          f"user {user[:80]!r} of {len(kept['user'])} characters, answer {answer[:80]!r} of {len(kept['answer'])}")
    code, said = J.get(f"http://127.0.0.1:{J.PORT}/api/v1/providers", bearer=bearer, timeout=30)
    row = {r.get("slug"): r for r in (J.last_json(said) or {}).get("providers", [])}.get("custom") or {}
    J.say("the model's key is still held and its endpoint still granted",
          row.get("has_key") is True and row.get("endpoint_source") == "approved" and row.get("base_url") == J.STUB_BASE_URL, json.dumps(row)[:200])
    chain, reader = _setting(J, bearer, "models.chain"), _setting(J, bearer, "models.reader_class")
    J.say("and the owner's choices are as they were", chain == kept["chain"] and reader == kept["reader"], f"chain {chain}, reader {reader}")
    with the_stub(stub_host, stub_port):
        word = f"CODEWORD-{secrets.token_hex(3).upper()}"
        turn = _ask(J, bearer, kept["session"], word)
        _, answer = _transcript(J, bearer, kept["session"])
        seen = json.loads(urllib.request.urlopen(f"http://{stub_host}:{stub_port}/_seen", timeout=10).read().decode())
    J.say("a new turn in the same chat is answered", not turn["failed"] and "done" in turn["names"] and word in answer, str(turn["failed"] or turn["names"][-3:]))
    J.say("on the key the vault held through the update", seen.get("bearer") == J.STUB_KEY[-5:], f"the stub saw a key ending {seen.get('bearer')!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("action", choices=("write", "check"))
    parser.add_argument("--state", type=Path, required=True, help="the file `write` leaves and `check` reads")
    args = parser.parse_args(argv)
    J, U = _kit()
    J.PORT = int(os.environ.get("UPGRADE_PORT") or DEFAULT_PORT)
    home = os.environ.get("OPENASSIST_HOME")
    if not home:
        raise SystemExit("upgrade-proof: OPENASSIST_HOME names the install's home (its env/console.env holds the console's bearer)")
    J.JOURNEY_HOME = Path(home)
    bearer = J.env_file("console.env").get("OPENASSIST_API_TOKEN", "")
    stub_port = int(os.environ.get("UPGRADE_STUB_PORT") or DEFAULT_STUB_PORT)
    stub_host = machine_host()
    if args.action == "write":
        with the_stub(stub_host, stub_port):
            write(J, U, bearer, stub_port, args.state)
    else:
        check(J, U, bearer, stub_host, stub_port, args.state)
    print(f"upgrade-proof {args.action}: {J.CHECKS} checks, {len(J.FAILURES)} failed", flush=True)
    return 1 if J.FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
