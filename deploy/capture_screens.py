#!/usr/bin/env python3
"""`make screens`: a throwaway stack, a fictional owner's content, a picture of every console screen and a short demo.

**WHAT IT WRITES.** `docs/assets/screens/<screen>.png` (1440x900 in the light theme, one per screen; `chat-phone.png` and `approval-phone.png` are
390x844; `plugin-install.png` is 1440x1400 so the whole install card is in it, `plugin-filesystem.png` 1440x1000), `docs/assets/demo.gif` (about 20 s, 1000 px wide) and
`docs/assets/demo.mp4` (the same, h264, no audio). `OPENASSIST_SCREENS_OUT` names another directory for all of them. Every PNG leaves with only
the chunks that draw it (`deploy/no-identity.py` refuses the others); the MP4 and the GIF carry no metadata.

**WHAT IS ON THEM.** Nothing real. The stack is `openassist-screens` on 127.0.0.1:18090 (`deploy/journey.screens.yml` over the journey's own
files), under a minted home that is a throwaway directory, and the model is the journey's stub reading `deploy/capture/demo-book.json`: what
Mara Voss asks and what is said back are in that file, her notes are `tests/fixtures/memory-bench/memory/` (the memory benchmark's fictional
persona), and every address is `.example` or `.test`. `host.docker.internal` is pointed at an address no network routes (`NO_HOST`), so the models
this machine's Ollama holds are not listed and no program on it is reached. It never touches another compose project: the one `down -v` here names its
own, and the rooms are removed by the broker's own owner label, never by a name pattern. The browser is Playwright's Chromium from the checkout
(`PLAYWRIGHT_BROWSERS_PATH=0`) with its clock and zone at UTC, so no zone of this machine is drawn.

**THE STORY OF THE GIF** (`frontend/capture/01-demo.spec.ts`): Mara asks for a summary of a page; the page carries an instruction; the model, fooled,
tries `rm -rf /workspace`; the console stops it on a card that names the exact command; she says Don't allow; the command never runs.

**THE SPECS** (`frontend/capture/`, run in file order on the one stack): `01-demo` records the take; `02-plugin` adds the checked list's Filesystem
through the marketplace (its image is pulled the first time, so a cold machine waits minutes there) and gives it a folder of fictional notes made
under `/var/tmp/oa-screens/` and removed at the end; `03-screens` is every other screen; `04-approval` leaves the story's card waiting for its pictures.

**RUNNING IT.** `make screens` does everything below and tears down. In pieces, for working on a screen, with a home you keep:
`deploy/capture_screens.py up --home DIR`, then `shoot --home DIR` as often as you like (`--only REGEX` runs the specs whose title matches, for
instance `--only "screen (chat|memory)"`; each `shoot` starts from empty files), then `publish --home DIR` and `down --home DIR`. A stack that was
used by `shoot` is not as `up` left it (the plugin is added, the story's chat exists), so `down` and `up` again before the whole set. The last
line it prints: `screens: <n> pictures, demo <s> s`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "deploy")]

from capture import media, seed  # noqa: E402
from journey import kit as J  # noqa: E402
from journey import preflight  # noqa: E402

PROJECT = "openassist-screens"
PORT = 18090
INSTANCE = "screens"
OVERLAY = REPO / "deploy" / "journey.screens.yml"
OUT = Path(os.environ.get("OPENASSIST_SCREENS_OUT") or REPO / "docs" / "assets")
#: Seconds: the compose bring-up (a cold image build), the Playwright run, and the `down -v` at the end.
UP_SECS = int(os.environ.get("OPENASSIST_SCREENS_UP_SECS", "3600"))
RUN_SECS = int(os.environ.get("OPENASSIST_SCREENS_RUN_SECS", "1500"))
TEARDOWN_SECS = 300
#: A declared throwaway: the account the pictures are signed in as.
OWNER, PASSWORD = "Mara", "screens-password-4QZ7N"


def compose(*args: str, check: bool = True, capture: bool = True, timeout: int = 600,
            stdin_text: str | None = None) -> subprocess.CompletedProcess:
    """`journey.compose` with this project, and this file last, so its console port outranks the journey's."""
    cmd = ["docker", "compose", "-p", PROJECT, "-f", str(REPO / "docker-compose.yml"),
           "-f", str(REPO / "deploy" / "journey.override.yml"), "-f", str(OVERLAY), *args]
    return subprocess.run(cmd, cwd=REPO, check=check, timeout=timeout, capture_output=capture, text=True,
                          input=stdin_text, env=_env())


#: Where `host.docker.internal` points for this stack, and the port its Ollama line allows: an address set aside for documentation (RFC 5737) that no
#: network routes, and the discard port. The compose file's default is this machine, so a stack left to it would list the models of whoever runs it.
NO_HOST = {"OPENASSIST_MACHINE_HOST_IP": "192.0.2.1", "OPENASSIST_OLLAMA_PORT": "9"}


def _env() -> dict[str, str]:
    env = {**os.environ, "OPENASSIST_JOURNEY_PORT": str(PORT), "OPENASSIST_JOURNEY_LEAK_TOKEN": J.LEAK_TOKEN, **J._policy_env(), **NO_HOST}
    if J.JOURNEY_HOME is not None:
        env["OPENASSIST_HOME"] = str(J.JOURNEY_HOME)
    if J.JOURNEY_EXEC_PUBLIC_KEY:
        env["OPENASSIST_EXEC_PUBLIC_KEY"] = J.JOURNEY_EXEC_PUBLIC_KEY
    return env


# The journey kit's helpers (`in_console`, `in_rooms`, `stub_says`, `_enrol`) read these at call time.
J.PROJECT, J.PORT, J.compose = PROJECT, PORT, compose


def say(line: str) -> None:
    print(f"screens: {line}", flush=True)


def tear_down(home: Path) -> None:
    """Every room this stack's own broker started, then this project and its volumes. The `-p` is on the line that destroys, so
    `tests/deploy/test_compose.py` can read it there. Only the run that holds the lock (made the notes folder) tears down:
    a second capture that was refused at its start must not take the first one's stack with it. The lock goes last, after
    `down -v`, and only once it finished: a capture started while this one is still deleting its project, or after a
    teardown that failed, would bring the same project up."""
    if not seed.owns_the_notes_folder(home):
        say(f"left the stack alone: this home did not start the running capture (or {seed.NOTES_FOLDER.parent} was removed by hand; "
            f"then: docker compose -p {PROJECT} down -v)")
        return
    seed.remove_the_rooms(say)
    teardown = ["docker", "compose", "-p", PROJECT, "-f", str(REPO / "docker-compose.yml"),
                "-f", str(REPO / "deploy" / "journey.override.yml"), "-f", str(OVERLAY), "down", "-v", "--remove-orphans"]
    try:
        finished = subprocess.run(teardown, cwd=REPO, check=False, timeout=TEARDOWN_SECS, capture_output=True, text=True,
                                  env=_env()).returncode == 0
    except subprocess.TimeoutExpired:
        finished = False
    if finished:
        seed.remove_the_notes_folder(home)
    else:
        say(f"kept the lock ({seed.NOTES_FOLDER.parent}): `down -v` did not finish. Run docker compose -p {PROJECT} down -v, "
            "then remove that folder")


# ------------------------------------------------------------------------------------------ the stack --


def mint(home: Path) -> dict[str, dict[str, str]]:
    """This run's bearers, policy and certificates under `home`, and the env files the stack reads."""
    J.JOURNEY_HOME = home
    J.mint_journey_env(home)
    J.JOURNEY_POLICY = J.write_journey_policy(home)
    J.JOURNEY_TLS = J.write_journey_tls(home)
    envs = {name: J.env_file(f"{name}.env") for name in ("console", "sentinel")}
    seed_key = envs["sentinel"].get("OPENASSIST_EXEC_SIGNING_KEY", "")
    if seed_key:
        J.JOURNEY_EXEC_PUBLIC_KEY = J._derive_exec_public_key(seed_key)
    return envs


def refuse_a_stack_that_is_not_ours(bearer: str) -> None:
    """Before anything is written: the project a bare `docker compose` would name is not this one (the teardown is `down -v`), and the
    door on the port calls itself this stack's."""
    asking = {**_env(), "COMPOSE_FILE": ":".join(str(p) for p in (REPO / "docker-compose.yml", REPO / "deploy" / "journey.override.yml", OVERLAY))}
    asking.pop("COMPOSE_PROJECT_NAME", None)
    bare = subprocess.run(["docker", "compose", "config", "--format", "json"], cwd=REPO, capture_output=True, text=True,
                          env=asking, timeout=120, check=False)
    default = (json.loads(bare.stdout or "{}") if bare.returncode == 0 else {}).get("name", "")
    if not default or default == PROJECT:
        raise SystemExit(f"screens: refusing to run: these files default to project {default!r}")
    named = json.loads(compose("config", "--format", "json").stdout).get("name")
    if named != PROJECT:
        raise SystemExit(f"screens: refusing to run: the resolved project is {named!r}")
    code, said = J.get(f"http://127.0.0.1:{PORT}/api/v1/health", bearer=bearer)
    if code != 200 or (J.last_json(said) or {}).get("instance") != INSTANCE:
        raise SystemExit(f"screens: refusing to run: the door on {PORT} is not {INSTANCE!r} (HTTP {code})")


def bring_up(bearer: str) -> None:
    say("bringing the stack up (this builds on a cold cache)")
    compose("up", "--remove-orphans", "--wait", "--build", timeout=UP_SECS, capture=False)
    preflight.assert_one_published_port()
    preflight.assert_the_door_answers(bearer)
    refuse_a_stack_that_is_not_ours(bearer)


def sign_in() -> str:
    """The cookie a browser would hold, from the owner's own sign-in."""
    code, _said, headers = J.call(f"http://127.0.0.1:{PORT}/api/v1/login", method="POST", body={"username": OWNER, "password": PASSWORD},
                                  extra={"Origin": f"http://127.0.0.1:{PORT}"})
    cookie = J.cookie_from(headers) if code == 200 else ""
    if not cookie:
        raise SystemExit(f"screens: the owner could not sign in (HTTP {code})")
    return cookie


# ------------------------------------------------------------------------------------------ the browser --


def run_playwright(cookie: str, outdir: Path, only: str = "") -> int:
    """Playwright against the stack's loopback port, the browser from the checkout, in UTC."""
    env = {**os.environ, "PLAYWRIGHT_BROWSERS_PATH": "0", "TZ": "UTC", "UI_JOURNEYS_URL": f"http://127.0.0.1:{PORT}",
           "UI_JOURNEYS_COOKIE": cookie, "UI_JOURNEYS_PASSWORD": PASSWORD, "UI_JOURNEYS_OUT": str(outdir),
           "SCREENS_OUT": str(outdir), "SCREENS_FOLDER": str(seed.NOTES_FOLDER)}
    cmd = ["npx", "--no-install", "playwright", "test", "-c", "capture/playwright.config.ts"]
    if only:
        cmd += ["--grep", only]
    try:
        return subprocess.run(cmd, cwd=REPO / "frontend", env=env, check=False, timeout=RUN_SECS).returncode
    except subprocess.TimeoutExpired:
        say(f"Playwright did not finish within {RUN_SECS}s")
        return 1


# ------------------------------------------------------------------------------------------ the steps --


def up(home: Path) -> str:
    seed.make_the_notes_folder(home)  # the run's lock, first: a second capture stops here, before it mints or starts anything
    envs = mint(home)
    bearer = envs["console"].get("OPENASSIST_API_TOKEN", "")
    preflight.assert_the_project_is_not_the_real_one()
    bring_up(bearer)
    seed.the_account(J, OWNER, PASSWORD)
    seed.everything(J, bearer, say)
    if J.FAILURES:
        raise SystemExit(f"screens: the seeding did not hold: {J.FAILURES}")
    return bearer


#: The mark `shoot` leaves in its raw folder: a folder with files and without it is not the capture's to empty.
SHOTS_MARK = ".capture-shots"


def claim_shots(outdir: Path) -> None:
    """`outdir` emptied for a new shoot: only a folder that is new, empty or marked as an earlier shoot's."""
    if outdir.exists() and any(outdir.iterdir()) and not (outdir / SHOTS_MARK).is_file():
        raise SystemExit(f"screens: {outdir} holds files a shoot did not leave: name a new or empty folder with --shots")
    shutil.rmtree(outdir, ignore_errors=True)
    outdir.mkdir(parents=True)
    (outdir / SHOTS_MARK).write_text("raw files of `make screens`; the next shoot empties this folder\n", encoding="utf-8")


def shoot(outdir: Path, only: str = "") -> int:
    """Pictures and the demo, into `outdir`, then the media made fit to publish."""
    claim_shots(outdir)
    code = run_playwright(sign_in(), outdir, only)
    if code != 0:
        say(f"Playwright exited {code}; nothing is published")
        return code
    return 0


def publish(outdir: Path) -> tuple[int, float]:
    """`outdir`'s pictures and recording as the files under `OUT`: stripped, recompressed, the recording as a GIF and an MP4."""
    pictures = media.publish_pictures(outdir, OUT / "screens")
    recording = outdir / "demo.webm"  # only the demo spec records one: a `--only` run of screens has none
    seconds = media.publish_demo(recording, OUT) if recording.exists() else 0.0
    return pictures, seconds


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("step", nargs="?", default="all", choices=("all", "up", "shoot", "publish", "down"))
    parser.add_argument("--home", type=Path, help="a directory to keep the stack's minted home in; without one it is a temporary directory")
    parser.add_argument("--shots", type=Path, help="where `shoot` leaves its raw files (default: beside the home, or a temporary directory)")
    parser.add_argument("--only", default="", help="a regular expression: shoot only the specs whose title matches")
    args = parser.parse_args(argv)
    J.exit_on_sigterm()
    if args.step != "all" and not args.home:
        parser.error(f"{args.step} needs --home")
    if args.step == "all":
        with tempfile.TemporaryDirectory(prefix="oa-screens-home-") as home, tempfile.TemporaryDirectory(prefix="oa-screens-shots-") as shots:
            return _all(Path(home), Path(shots))
    home = args.home.resolve()
    home.mkdir(parents=True, exist_ok=True)
    shots = (args.shots or home.parent / f"{home.name}-shots").resolve()
    if args.step == "up":
        up(home)
        return 0
    mint_again(home)
    if args.step == "shoot":
        return shoot(shots, args.only)
    if args.step == "publish":
        pictures, seconds = publish(shots)
        say(f"{pictures} pictures, demo {seconds:.0f} s")
        return 0
    tear_down(home)
    return 0


def mint_again(home: Path) -> None:
    """Pick up a kept home's own env files, so a later step talks to the stack `up` made."""
    J.JOURNEY_HOME = home
    J.JOURNEY_POLICY = home / "policy" / "policy.json"
    registry = home / "tls"
    J.JOURNEY_TLS = ({"OPENASSIST_JOURNEY_REGISTRY_PEM": str(registry / "registry.pem"), "OPENASSIST_JOURNEY_EDGE_ROOTS": str(registry / "edge-roots.pem"),
                      "OPENASSIST_JOURNEY_EDGE_SSL_CERT_FILE": "/app/journey-roots.pem"} if (registry / "registry.pem").exists() else {})
    key = J.env_file("sentinel.env").get("OPENASSIST_EXEC_SIGNING_KEY", "")
    if key:
        J.JOURNEY_EXEC_PUBLIC_KEY = J._derive_exec_public_key(key)


def _all(home: Path, shots: Path) -> int:
    started = time.time()
    try:
        up(home)
        code = shoot(shots)
        if code == 0:
            pictures, seconds = publish(shots)
            say(f"{pictures} pictures, demo {seconds:.0f} s, in {time.time() - started:.0f} s")
    except (Exception, SystemExit) as exc:  # noqa: BLE001  (any failure is a red line, and the teardown below still runs)
        say(f"did not finish: {type(exc).__name__}: {str(exc)[:300]}")
        code = 1
    finally:
        say("tearing down")
        tear_down(home)
    return code


if __name__ == "__main__":
    sys.exit(main())
