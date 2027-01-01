"""`install.sh`'s refusals, driven with fake `docker` and friends first on PATH; the happy path is the journey's job."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GIB = 1024 ** 3


def _shims(fakes: Path, shims: dict[str, str]) -> None:
    """Executable `#!/bin/sh` shims (name -> body) in `fakes`."""
    fakes.mkdir(exist_ok=True)
    for name, body in shims.items():
        (fakes / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (fakes / name).chmod(0o755)


def _fake_docker(bin_dir: Path, *, info_rc=0, info_err="", compose="v2.32.1", mem=8 * GIB) -> None:
    bin_dir.mkdir(exist_ok=True)
    script = bin_dir / "docker"
    script.write_text(f"""#!/bin/sh
case "$*" in
  "info --format {{{{.ServerVersion}}}}") [ {info_rc} -eq 0 ] && echo 29.6.2 || {{ echo "{info_err}" >&2; exit {info_rc}; }} ;;
  "info --format {{{{.MemTotal}}}}") echo {mem} ;;
  "info --format {{{{.DockerRootDir}}}}") echo /nonexistent ;;
  "compose version --short") echo {compose} ;;
  *) echo "fake docker: unexpected $*" >&2; exit 99 ;;
esac
""", encoding="utf-8")
    script.chmod(0o755)


def _install(tmp_path: Path, *args: str, cwd: Path | None = None, proc_version: Path | None = None, **env: str) -> subprocess.CompletedProcess:
    """Run a copy of install.sh that sits outside any checkout, so only the cwd or OPENASSIST_DIR can name one.
    `proc_version` is a stand-in for the kernel's `/proc/version`, which the copy reads instead."""
    copy = tmp_path / "install.sh"
    if proc_version is None:
        shutil.copy(REPO / "install.sh", copy)
    else:
        copy.write_text((REPO / "install.sh").read_text(encoding="utf-8").replace("/proc/version", str(proc_version)), encoding="utf-8")
    path = f"{tmp_path / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin"
    return subprocess.run(["bash", str(copy), *args], cwd=cwd or tmp_path, capture_output=True, text=True, check=False,
                          env={"PATH": path, "HOME": str(tmp_path), **env})


def test_docker_not_answering_fails_with_how_to_start_it(tmp_path):
    _fake_docker(tmp_path / "bin", info_rc=1, info_err="Cannot connect to the Docker daemon")
    done = _install(tmp_path)
    assert done.returncode == 1
    assert "FAIL  Docker is not running" in done.stderr and "fix:" in done.stderr


@pytest.mark.skipif(os.uname().sysname == "Darwin", reason="the group fix is Linux's; a Mac is told to start Docker")
def test_a_user_outside_the_docker_group_is_told_how_to_join_it(tmp_path):
    _fake_docker(tmp_path / "bin", info_rc=1, info_err="permission denied while trying to connect to the docker API")
    done = _install(tmp_path)
    assert done.returncode == 1 and "usermod -aG docker" in done.stderr


def test_compose_older_than_2_20_is_refused(tmp_path):
    _fake_docker(tmp_path / "bin", compose="v2.12.2")
    done = _install(tmp_path)
    assert done.returncode == 1 and "Compose 2.12.2 is too old" in done.stderr


def test_too_little_memory_for_docker_is_refused_with_where_to_raise_it(tmp_path):
    _fake_docker(tmp_path / "bin", mem=2 * GIB)
    done = _install(tmp_path)
    assert done.returncode == 1 and "OpenAssist needs 4" in done.stderr and "give Docker 6 GiB" in done.stderr


def test_outside_a_checkout_with_nothing_to_clone_it_says_how_to_get_one(tmp_path):
    _fake_docker(tmp_path / "bin")
    done = _install(tmp_path)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "OK    Docker Compose 2.32.1" in done.stdout
    if not shutil.which("uv", path="/usr/bin:/bin:/usr/sbin:/sbin"):
        assert "uv" not in done.stdout + done.stderr, "the install does not need uv, so a missing one is no line on every run"
    assert "not inside an OpenAssist checkout" in done.stderr and "OPENASSIST_REPO_URL" in done.stderr


def test_a_directory_in_the_way_of_the_clone_is_not_touched(tmp_path):
    _fake_docker(tmp_path / "bin")
    (tmp_path / "openassist").mkdir()
    (tmp_path / "openassist" / "mine.txt").write_text("keep", encoding="utf-8")
    done = _install(tmp_path, OPENASSIST_REPO_URL="https://example.invalid/oa.git")
    assert done.returncode == 1 and "is not an OpenAssist checkout" in done.stderr
    assert (tmp_path / "openassist" / "mine.txt").read_text(encoding="utf-8") == "keep"


def test_an_unknown_argument_is_refused(tmp_path):
    _fake_docker(tmp_path / "bin")
    done = _install(tmp_path, "--yes")
    assert done.returncode == 1 and "unknown argument: --yes" in done.stderr


def test_the_build_names_one_service_per_image_and_covers_every_image():
    """The install builds one service per image (building every service races builds for one tag and restarts the stack on a rerun); every built image is covered, and its builders build the same thing."""
    import re

    import yaml

    line = next(ln for ln in (REPO / "install.sh").read_text(encoding="utf-8").splitlines() if "docker compose build" in ln)
    named = re.search(r"docker compose build ((?:[a-z-]+ ?)+)\|\|", line).group(1).split()
    services = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    built = {name: svc for name, svc in services.items() if svc.get("build")}
    by_image: dict[str, list[str]] = {}
    for name, svc in built.items():
        by_image.setdefault(svc["image"], []).append(name)
    assert sorted(services[n]["image"] for n in named) == sorted(by_image), (named, sorted(by_image))
    for image, names in by_image.items():
        assert len({yaml.safe_dump(built[n]["build"]) for n in names}) == 1, f"{image} is built two ways: {names}"


#: The `docker` shim's answer to `docker context inspect`: the current context's endpoint.
_CONTEXT = '[ "$*" = "context inspect --format {{{{.Endpoints.docker.Host}}}}" ] && {{ echo "{context}"; exit 0; }}; '


def _settle_gid(tmp_path: Path, *, system="Linux", os_name="Ubuntu 24.04.1 LTS", gid="988", env_line="", socket=True, docker_host="",
                context=""):
    """`settle_docker_gid` alone: install.sh sourced, with `uname`, `stat` and `docker` shims and a stand-in socket, so the Linux path runs anywhere."""
    fakes = tmp_path / "bin"
    docker = (_CONTEXT.format(context=context) if context else "") + f'[ "$*" = "info --format {{{{.OperatingSystem}}}}" ] && echo "{os_name}"'
    _shims(fakes, {"uname": f'echo {system}', "stat": f'[ "$1 $2" = "-c %g" ] && echo {gid}', "docker": docker})
    sock = tmp_path / "docker.sock"
    if socket:
        sock.write_text("", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    if env_line:
        (repo / ".env").write_text(env_line + "\n", encoding="utf-8")
    done = subprocess.run(["bash", "-c", 'source "$1"; settle_docker_gid "$2" "$3"', "oa-test", str(REPO / "install.sh"), str(repo), str(sock)],
                          capture_output=True, text=True, check=False,
                          env={"PATH": f"{fakes}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path),
                               **({"DOCKER_HOST": docker_host} if docker_host else {})})
    env = (repo / ".env").read_text(encoding="utf-8") if (repo / ".env").exists() else ""
    return done, env


def test_on_docker_engine_the_sockets_group_is_written_to_env_so_the_first_run_reaches_rooms(tmp_path):
    done, env = _settle_gid(tmp_path)
    assert done.returncode == 0, done.stderr
    assert env == "OPENASSIST_DOCKER_GID=988\n" and "written to .env" in done.stdout


def test_a_group_already_in_env_is_kept_and_a_different_socket_group_is_said(tmp_path):
    done, env = _settle_gid(tmp_path, env_line="OPENASSIST_DOCKER_GID=999")
    assert env == "OPENASSIST_DOCKER_GID=999\n", "never overwritten"
    assert "keeping OPENASSIST_DOCKER_GID=999" in done.stderr and "group is 988" in done.stderr


@pytest.mark.parametrize("where", [{"system": "Darwin"}, {"os_name": "Docker Desktop"}, {"socket": False}])
def test_a_mac_docker_desktop_or_no_local_socket_writes_nothing(tmp_path, where):
    done, env = _settle_gid(tmp_path, **where)
    assert done.returncode == 0 and env == "" and done.stdout == "" and done.stderr == "", (done.stdout, done.stderr)


def test_the_install_settles_the_group_the_host_address_and_the_bridge_before_the_stack_starts():
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    main = text[text.index("main() {"):]
    up = main.index("docker compose up -d --remove-orphans --wait")
    assert main.index('settle_docker_gid "$repo"') < up
    assert main.index('settle_host_ip "$repo"') < main.index('settle_bridge_ip "$repo"') < up
    assert main.index('note_ollama "$repo"') < up
    compose = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    assert 'OPENASSIST_OLLAMA_BIND_IP: "${OPENASSIST_OLLAMA_BIND_IP:-}"' in compose, "the console reads it from its environment"


def _stdout_is(tmp_path: Path, call: str, *, terminal: bool) -> str:
    """`call` run in install.sh sourced, with its stdout a terminal (a pty) or a pipe, and what it printed."""
    argv = ["bash", "-c", f'source "$1"; {call}', "oa-test", str(REPO / "install.sh")]
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path)}
    if not terminal:
        return subprocess.run(argv, capture_output=True, text=True, check=True, env=env).stdout
    import pty
    try:
        master, slave = pty.openpty()
    except OSError:
        pytest.skip("this machine hands out no pty")
    try:
        subprocess.run(argv, stdout=slave, check=True, env=env)
        return os.read(master, 4096).decode()            # read with the slave still open: closing it first drops what was written
    finally:
        os.close(master)
        os.close(slave)


def test_compose_is_asked_for_no_progress_only_when_stdout_is_not_a_terminal(tmp_path):
    """A pipe or a log file gets one line per layer; a person at a terminal keeps the live progress. Asked once at load, since inside `$(...)` fd 1 is never a terminal."""
    show = 'echo "pull=[$(quiet_pull)] up=[$(quiet_up)]"'
    assert _stdout_is(tmp_path, show, terminal=False).strip() == "pull=[--quiet] up=[COMPOSE_PROGRESS=quiet]"
    assert _stdout_is(tmp_path, show, terminal=True).strip() == "pull=[] up=[]"


def test_the_release_pull_and_the_start_carry_those_words_and_the_build_does_not():
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    assert "docker compose pull console sentinel smokescreen $(quiet_pull)" in text
    assert text.count("env $(quiet_up) docker compose up -d --remove-orphans --wait --wait-timeout 600") == 2, "the first start and the update's"
    assert "quiet_pull" not in text[text.index("build_images() {"):text.index("quiet_pull() {")], "a build's output is what a failed build is read from"


def _note_ollama(tmp_path: Path, *, curl: str | None, env_line: str = "", **env: str):
    """`note_ollama` alone: install.sh sourced, with a `curl` shim standing in for the host's Ollama. With `curl=None` the PATH holds only `grep` and `cut`."""
    fakes = tmp_path / "bin"
    _shims(fakes, {"curl": curl} if curl is not None else {})
    path = f"{fakes}:/usr/bin:/bin:/usr/sbin:/sbin"
    if curl is None:
        for tool in ("grep", "cut"):
            (fakes / tool).symlink_to(shutil.which(tool))
        path = str(fakes)
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    if env_line:
        (repo / ".env").write_text(env_line + "\n", encoding="utf-8")
    return subprocess.run([shutil.which("bash"), "-c", 'source "$1"; note_ollama "$2"', "oa-test", str(REPO / "install.sh"), str(repo)],
                          capture_output=True, text=True, check=False, env={"PATH": path, "HOME": str(tmp_path), **env})


def test_the_install_says_it_found_ollama_running_here_and_that_it_started_and_loaded_nothing(tmp_path):
    done = _note_ollama(tmp_path, curl='echo "$*" > "$0.args"; echo \'{"version":"0.9.0"}\'')
    assert done.returncode == 0
    assert "OK    found Ollama running on this machine at 127.0.0.1:11434" in done.stdout
    assert "did not start it and loads no model" in done.stdout
    assert "http://127.0.0.1:11434/api/version" in (tmp_path / "bin" / "curl.args").read_text(encoding="utf-8")


_PROBE = 'echo "$*" > "$0.args"; exit 7'


def _probed(tmp_path: Path) -> str:
    return (tmp_path / "bin" / "curl.args").read_text(encoding="utf-8")


def test_a_failed_probe_says_nothing_answered_on_loopback_not_that_ollama_is_absent_and_never_fails_the_install(tmp_path):
    done = _note_ollama(tmp_path, curl=_PROBE, env_line="OPENASSIST_OLLAMA_PORT=11500")
    assert done.returncode == 0, "no answer is a note, never a failed install"
    assert "note  no Ollama answered on 127.0.0.1:11500; if it listens on the Docker bridge instead, the doctor checks it after the start" in done.stdout
    assert "no Ollama found" not in done.stdout and "127.0.0.1:11500/api/version" in _probed(tmp_path)


@pytest.mark.parametrize(("line", "port"), [
    ('OPENASSIST_OLLAMA_PORT="11500"', "11500"), ("OPENASSIST_OLLAMA_PORT='11500'", "11500"), ("OPENASSIST_OLLAMA_PORT=11500 # moved", "11500"),
    ('OPENASSIST_OLLAMA_PORT="11500"   # moved', "11500"), ("OPENASSIST_OLLAMA_PORT=not-a-port", "11434"), ("OPENASSIST_OLLAMA_PORT=", "11434")])
def test_the_port_read_from_env_drops_its_quotes_and_inline_comment_and_a_bad_one_is_the_default(tmp_path, line, port):
    _note_ollama(tmp_path, curl=_PROBE, env_line=f"OTHER=1\n{line}")
    assert f"http://127.0.0.1:{port}/api/version" in _probed(tmp_path)


def test_an_exported_port_outranks_env_as_it_does_for_compose(tmp_path):
    _note_ollama(tmp_path, curl=_PROBE, env_line="OPENASSIST_OLLAMA_PORT=11500", OPENASSIST_OLLAMA_PORT="11600")
    assert "127.0.0.1:11600/api/version" in _probed(tmp_path)


def test_the_install_says_nothing_about_ollama_when_it_has_no_curl_to_ask_with(tmp_path):
    done = _note_ollama(tmp_path, curl=None)
    assert done.returncode == 0 and done.stdout == "" and done.stderr == ""


def test_a_quoted_group_in_env_is_the_same_group_and_is_not_warned_about(tmp_path):
    done, env = _settle_gid(tmp_path, env_line='OPENASSIST_DOCKER_GID="988"')
    assert env == 'OPENASSIST_DOCKER_GID="988"\n' and done.stderr == "" and "for connectors: 988" in done.stdout


@pytest.mark.parametrize("where, written", [
    ({"docker_host": "ssh://builder@remote.example"}, False), ({"docker_host": "unix:///var/run/docker.sock"}, True),
    ({"context": "ssh://builder@remote.example"}, False), ({"context": "unix:///var/run/docker.sock"}, True),
    ({"context": "ssh://builder@remote.example", "docker_host": "unix:///var/run/docker.sock"}, True)])
def test_only_a_local_engine_gets_the_sockets_group(tmp_path, where, written):
    """The engine is remote by `DOCKER_HOST` or by `docker context use`'s endpoint; a unix endpoint is this machine's, and a `DOCKER_HOST` socket outranks a remote context."""
    done, env = _settle_gid(tmp_path, **where)
    if written:
        assert env == "OPENASSIST_DOCKER_GID=988\n", (done.stdout, done.stderr)
    else:
        assert env == "" and "remote engine" in done.stdout and done.stderr == "", (done.stdout, done.stderr)


def _settle_bridge(tmp_path: Path, *, env: str, gateways="172.17.0.1 ", system="Linux", os_name="Ubuntu 24.04.1 LTS", docker_host="",
                   context=""):
    """`settle_bridge_ip` alone, sourced, with `uname` and `docker` shims: `.env` after it ran, and what it printed."""
    fakes = tmp_path / "bin"
    docker = (_CONTEXT.format(context=context) if context else "") + (f'case "$*" in "info --format {{{{.OperatingSystem}}}}") echo "{os_name}" ;; '
              f'"network inspect bridge"*) echo "{gateways}" ;; *) exit 99 ;; esac')
    _shims(fakes, {"uname": f"echo {system}", "docker": docker})
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    (repo / ".env").write_text(env, encoding="utf-8")
    done = subprocess.run(["bash", "-c", 'source "$1"; settle_bridge_ip "$2"', "oa-test", str(REPO / "install.sh"), str(repo)],
                          capture_output=True, text=True, check=False,
                          env={"PATH": f"{fakes}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path),
                               **({"DOCKER_HOST": docker_host} if docker_host else {})})
    assert done.returncode == 0, done.stderr
    return done, (repo / ".env").read_text(encoding="utf-8")


def test_the_bridge_address_is_kept_for_ollamas_fix_only_when_it_is_the_host_address(tmp_path):
    """On Docker Engine the host address is the bridge's gateway, and the console names it in Ollama's fix; a second run changes nothing."""
    done, env = _settle_bridge(tmp_path, env="OPENASSIST_HOME=/h\nOPENASSIST_MACHINE_HOST_IP=172.17.0.1\n")
    assert env.endswith("OPENASSIST_OLLAMA_BIND_IP=172.17.0.1\n") and "written to .env" in done.stdout
    again, env2 = _settle_bridge(tmp_path, env=env)
    assert env2 == env and again.stdout == "" and again.stderr == ""


@pytest.mark.parametrize("where", [{"gateways": "172.17.0.1 "}, {"system": "Darwin"}, {"os_name": "Docker Desktop"},
                                   {"docker_host": "ssh://builder@remote.example"}, {"context": "ssh://builder@remote.example"}])
def test_no_address_but_the_bridges_is_kept_and_a_stale_one_goes(tmp_path, where):
    """A host address that is not the bridge's gateway (a `host-gateway-ip` naming a LAN address), a Mac, Docker Desktop or a remote engine: nothing
    is kept, and a line a previous run wrote is removed, so the console's sentence names the bridge without an address."""
    host = "192.168.1.20" if "gateways" in where else "172.17.0.1"
    done, env = _settle_bridge(tmp_path, env=f"OPENASSIST_MACHINE_HOST_IP={host}\nOPENASSIST_OLLAMA_BIND_IP=172.17.0.1\nOTHER=1\n", **where)
    assert env == f"OPENASSIST_MACHINE_HOST_IP={host}\nOTHER=1\n", env


def _settle_tz(tmp_path: Path, *, link: str | None = None, timezone_file: str | None = None, env_line: str = "", **env: str):
    """`settle_tz` alone: install.sh sourced, with a stand-in `/etc/localtime` (a link to `link`) and `/etc/timezone` (holding `timezone_file`); `.env` after it, and what it said."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    if env_line:
        (repo / ".env").write_text(env_line + "\n", encoding="utf-8")
    localtime, timezone = tmp_path / "localtime", tmp_path / "timezone"
    if link is not None:
        localtime.symlink_to(link)
    if timezone_file is not None:
        timezone.write_text(timezone_file, encoding="utf-8")
    done = subprocess.run(["bash", "-c", 'source "$1"; settle_tz "$2" "$3" "$4"', "oa-test", str(REPO / "install.sh"), str(repo), str(localtime), str(timezone)],
                          capture_output=True, text=True, check=False, env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path), **env})
    return done, (repo / ".env").read_text(encoding="utf-8") if (repo / ".env").exists() else ""


@pytest.mark.parametrize("link, zone", [
    ("/usr/share/zoneinfo/Europe/Berlin", "Europe/Berlin"),                          # Linux with systemd
    ("/var/db/timezone/zoneinfo/America/Los_Angeles", "America/Los_Angeles"),        # macOS
    ("../usr/share/zoneinfo/Asia/Tokyo", "Asia/Tokyo"),                              # a relative link
    ("/usr/share/zoneinfo/posix/Europe/London", "Europe/London"),
    ("/usr/share/zoneinfo/America/Argentina/Salta", "America/Argentina/Salta"),
    ("/usr/share/zoneinfo/UTC", "UTC")])
def test_the_install_writes_the_zone_this_machines_clock_links_to_so_a_new_task_runs_on_the_owners_hour(tmp_path, link, zone):
    done, env = _settle_tz(tmp_path, link=link)
    assert done.returncode == 0, done.stderr
    assert env == f"OPENASSIST_TZ={zone}\n" and f"time zone for new tasks: {zone} (written to .env" in done.stdout


def test_a_machine_with_only_a_timezone_file_gives_its_first_line(tmp_path):
    done, env = _settle_tz(tmp_path, timezone_file="Europe/Berlin\nignored\n")
    assert env == "OPENASSIST_TZ=Europe/Berlin\n" and done.returncode == 0, done.stderr


@pytest.mark.parametrize("what", [
    {}, {"timezone_file": ""}, {"timezone_file": "not a zone\n"}, {"timezone_file": "$(touch pwned)/x\n"}, {"link": "/usr/share/zoneinfo/Bad;Zone/X"},
    {"link": "/somewhere/else"}, {"timezone_file": "Local time zone must be set--see zic manual page\n"}])
def test_a_zone_the_machine_does_not_say_is_one_line_and_never_fails_the_install_or_touches_env(tmp_path, what):
    done, env = _settle_tz(tmp_path, env_line="OTHER=1", **what)
    assert done.returncode == 0 and done.stderr == "", (done.stdout, done.stderr)
    assert env == "OTHER=1\n" and "could not be read" in done.stdout and not (tmp_path / "pwned").exists()


def test_a_zone_already_in_env_is_kept_and_a_second_run_writes_nothing(tmp_path):
    done, env = _settle_tz(tmp_path / "kept", link="/usr/share/zoneinfo/Europe/Berlin", env_line="OPENASSIST_TZ=Asia/Tokyo")
    assert env == "OPENASSIST_TZ=Asia/Tokyo\n" and "Asia/Tokyo (from .env)" in done.stdout
    first, written = _settle_tz(tmp_path / "fresh", link="/usr/share/zoneinfo/Europe/Berlin")
    again, second = _settle_tz(tmp_path / "fresh", env_line=written.strip())
    assert first.returncode == again.returncode == 0 and second == written == "OPENASSIST_TZ=Europe/Berlin\n"


def test_a_zone_the_owner_names_in_the_environment_replaces_the_one_in_env_and_a_bad_name_is_refused_in_a_warning(tmp_path):
    done, env = _settle_tz(tmp_path / "named", env_line="OPENASSIST_TZ=Asia/Tokyo\nOTHER=1", OPENASSIST_TZ="Europe/London")
    assert env == "OTHER=1\nOPENASSIST_TZ=Europe/London\n" and done.returncode == 0, done.stderr
    bad, kept = _settle_tz(tmp_path / "bad", env_line="OTHER=1", OPENASSIST_TZ="Mars Olympus")
    assert bad.returncode == 0 and kept == "OTHER=1\n" and "is not a time zone name" in bad.stderr


def test_the_install_settles_the_zone_after_the_bearers_and_before_the_stack_starts_and_compose_hands_it_to_the_console_and_the_agent():
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    main = text[text.index("main() {"):]
    assert main.index("mint first") < main.index('settle_tz "$repo"') < main.index("docker compose up -d --remove-orphans --wait")
    compose = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    assert compose.count('OPENASSIST_TZ: "${OPENASSIST_TZ:-}"') == 2, "the console (tasks, the day) and the agent (its clock) both read it"


def _mint(tmp_path: Path) -> subprocess.CompletedProcess:
    """`deploy/mint-secrets.sh` from a copy of the checkout's two files, with a `uv` shim that derives a fixed key and a `docker` that must not run."""
    checkout = tmp_path / "checkout"
    (checkout / "deploy").mkdir(parents=True, exist_ok=True)
    shutil.copy(REPO / "deploy" / "mint-secrets.sh", checkout / "deploy" / "mint-secrets.sh")
    fakes = tmp_path / "bin"
    _shims(fakes, {"uv": "cat >/dev/null; echo public-half", "docker": "echo docker must not run >&2; exit 99"})
    return subprocess.run(["bash", str(checkout / "deploy" / "mint-secrets.sh")], capture_output=True, text=True, check=False,
                          env={"PATH": f"{fakes}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path / "home")})


def test_a_mint_that_changed_nothing_does_not_ask_for_the_containers_to_be_recreated(tmp_path):
    first = _mint(tmp_path)
    assert first.returncode == 0, first.stdout + first.stderr
    assert "Recreate" in first.stdout and "public-half" in (tmp_path / "checkout" / ".env").read_text(encoding="utf-8")
    second = _mint(tmp_path)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "Recreate" not in second.stdout + second.stderr and "nothing changed" in second.stdout
    assert "uv" not in second.stderr and "warning" not in (second.stdout + second.stderr).lower()


def _sourced(tmp_path: Path, call: str, env: str, shims: dict[str, str], **extra: str) -> tuple[subprocess.CompletedProcess, Path]:
    """One step of install.sh, sourced, run as `call` with `$1` the repo and `$2` a stand-in socket, against a `.env` holding `env`."""
    fakes = tmp_path / "bin"
    _shims(fakes, shims)
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    (repo / ".env").write_text(env, encoding="utf-8")
    (repo / ".env").chmod(0o600)
    (tmp_path / "docker.sock").write_text("", encoding="utf-8")
    done = subprocess.run(["bash", "-c", f'source "$1"; shift; {call}', "oa-test", str(REPO / "install.sh"), str(repo), str(tmp_path / "docker.sock")],
                          capture_output=True, text=True, check=False,
                          env={"PATH": f"{fakes}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path), **extra})
    return done, repo / ".env"


_LINUX = {"uname": "echo Linux"}
_ENGINE = ('case "$*" in "info --format {{.OperatingSystem}}") echo "Ubuntu 24.04.1 LTS" ;; "network inspect bridge"*) echo "172.17.0.1 " ;; '
           '"run "*) echo 172.17.0.1 ;; *) exit 99 ;; esac')


@pytest.mark.parametrize("call, extra, line", [
    ('settle_home "$1"', {"OPENASSIST_HOME": "/h"}, "OPENASSIST_HOME=/h"),
    ('settle_host_ip "$1"', {}, "OPENASSIST_MACHINE_HOST_IP=172.17.0.1"),
    ('settle_bridge_ip "$1"', {}, "OPENASSIST_OLLAMA_BIND_IP=172.17.0.1"),
    ('settle_docker_gid "$1" "$2"', {}, "OPENASSIST_DOCKER_GID=988"),
])
def test_a_line_appended_to_an_env_with_no_final_newline_is_a_line_of_its_own(tmp_path, call, extra, line):
    """An `.env` with no final newline gets each appended line on its own line (never `LAST=1NAME=…`), and a second run appends nothing."""
    head = "OPENASSIST_MACHINE_HOST_IP=172.17.0.1\nLAST=1" if "BIND" in line else "LAST=1"
    shims = {**_LINUX, "docker": _ENGINE, "stat": '[ "$1 $2" = "-c %g" ] && echo 988'}
    done, env = _sourced(tmp_path, call, head, shims, **extra)
    assert done.returncode == 0, done.stderr
    assert env.read_text(encoding="utf-8") == f"{head}\n{line}\n"
    again, _ = _sourced(tmp_path, call, env.read_text(encoding="utf-8"), shims, **extra)
    assert again.returncode == 0 and env.read_text(encoding="utf-8") == f"{head}\n{line}\n", "a second run appends nothing"


def test_dropping_the_bind_line_keeps_the_env_files_mode(tmp_path):
    shims = {**_LINUX, "docker": _ENGINE.replace('echo "172.17.0.1 "', 'echo "172.18.0.1 "')}
    done, env = _sourced(tmp_path, 'settle_bridge_ip "$1"', "OPENASSIST_MACHINE_HOST_IP=172.17.0.1\nOPENASSIST_OLLAMA_BIND_IP=172.17.0.1\n", shims)
    assert done.returncode == 0, done.stderr
    assert env.read_text(encoding="utf-8") == "OPENASSIST_MACHINE_HOST_IP=172.17.0.1\n"
    assert (env.stat().st_mode & 0o777) == 0o600, oct(env.stat().st_mode)
    assert not list(env.parent.glob(".env.tmp*"))


@pytest.mark.parametrize("grep_fails", ['[ "$1" = -v ] && { echo "OPENASSIST_MACHINE"; exit 2; }', '[ "$1" = -v ] && exit 0'])
def test_a_rewrite_that_fails_leaves_the_env_byte_for_byte_and_says_so(tmp_path, grep_fails):
    """A grep that fails part way, or claims success and wrote nothing: `.env` is not replaced, and the step says what to do by hand."""
    shims = {**_LINUX, "docker": _ENGINE.replace('echo "172.17.0.1 "', 'echo "172.18.0.1 "'),
             "grep": f'{grep_fails}\nexec /usr/bin/grep "$@"'}
    before = "OPENASSIST_MACHINE_HOST_IP=172.17.0.1\nOPENASSIST_OLLAMA_BIND_IP=172.17.0.1\nOTHER=1\n"
    done, env = _sourced(tmp_path, 'settle_bridge_ip "$1"', before, shims)
    assert done.returncode == 0, done.stderr
    assert env.read_bytes() == before.encode() and (env.stat().st_mode & 0o777) == 0o600
    assert "could not rewrite" in done.stderr and "by hand" in done.stderr
    assert not list(env.parent.glob(".env.tmp*"))


def test_the_mint_appends_after_a_last_line_with_no_newline(tmp_path):
    """`mint-secrets.sh` appends to `.env` (OPENASSIST_HOME, the exec public key) and to a service's env file (a bearer it lacks)."""
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".env").write_text("LAST=1", encoding="utf-8")
    first = _mint(tmp_path)
    assert first.returncode == 0, first.stdout + first.stderr
    lines = (checkout / ".env").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "LAST=1" and lines[1].startswith("OPENASSIST_HOME=") and lines[2] == "OPENASSIST_EXEC_PUBLIC_KEY=public-half"
    agent = tmp_path / "home" / ".openassist" / "env" / "agent.env"
    agent.write_text("# kept\nOTHER=1", encoding="utf-8")
    again = _mint(tmp_path)
    assert again.returncode == 0, again.stdout + again.stderr
    assert agent.read_text(encoding="utf-8").splitlines()[:2] == ["# kept", "OTHER=1"]
    assert agent.read_text(encoding="utf-8").splitlines()[2].startswith("OPENASSIST_CELL_TOKEN=")


def _cred_check(tmp_path: Path, config: str | None, helper: bool) -> subprocess.CompletedProcess:
    """`cred_helper_ok` alone, sourced, with a Docker config and, when `helper`, a `docker-credential-desktop` on PATH."""
    home, bin_dir = tmp_path / "home", tmp_path / "bin"
    (home / ".docker").mkdir(parents=True)
    bin_dir.mkdir()
    if config is not None:
        (home / ".docker" / "config.json").write_text(config)
    if helper:
        shim = bin_dir / "docker-credential-desktop"
        shim.write_text("#!/bin/sh\nexit 0\n")
        shim.chmod(0o755)
    env = {"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin"}
    return subprocess.run(["bash", "-c", 'source "$1"; cred_helper_ok', "oa-test", str(REPO / "install.sh")],
                          capture_output=True, text=True, check=False, env=env)


def test_a_credential_helper_docker_names_but_cannot_find_stops_the_install_before_any_pull_with_its_fix(tmp_path):
    missing = _cred_check(tmp_path / "a", '{\n  "auths": {},\n  "credsStore": "desktop"\n}\n', helper=False)
    assert missing.returncode == 1
    assert "docker-credential-desktop, which is not on PATH" in missing.stderr and "Docker.app/Contents/Resources/bin" in missing.stderr
    assert _cred_check(tmp_path / "w", '{\n  "credsStore":\n    "desktop"\n}\n', helper=False).returncode == 1
    assert _cred_check(tmp_path / "b", '{"credsStore": "desktop"}', helper=True).returncode == 0
    assert _cred_check(tmp_path / "c", '{"auths": {}}', helper=False).returncode == 0
    assert _cred_check(tmp_path / "d", None, helper=False).returncode == 0


# ------------------------------------------------------------------------------------------------ the published port
def _doctor():
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("oa_doctor_port", REPO / "deploy" / "doctor.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["oa_doctor_port"] = module
    spec.loader.exec_module(module)
    return module


def test_compose_install_and_the_doctor_publish_the_same_port_from_one_variable():
    """`OPENASSIST_PORT` sets the host port in all three, each defaults it to 8080, and the port inside the container stays 8080."""
    import re

    published = re.search(r'ports: \["127\.0\.0\.1:\$\{OPENASSIST_PORT:-(\d+)\}:8080"\]', (REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    assert published, "docker-compose.yml no longer publishes the console on ${OPENASSIST_PORT:-<default>}"
    install = (REPO / "install.sh").read_text(encoding="utf-8")
    default = re.search(r"^DEFAULT_PORT=(\d+)$", install, re.M)
    assert default and 'PORT="$DEFAULT_PORT"' in install and "OPENASSIST_PORT" in install.split("main() {")[0]
    doctor_source = (REPO / "deploy" / "doctor.py").read_text(encoding="utf-8")
    assert 'dotenv("OPENASSIST_PORT")' in doctor_source
    assert int(published.group(1)) == int(default.group(1)) == _doctor().DEFAULT_PORT == 8080


@pytest.mark.parametrize("value", ["8081", "65535", "1", "65536", "0", "080", "abc", "8 0", "99999", "123456", "-1"])
def test_install_and_the_doctor_accept_the_same_port_numbers(tmp_path, monkeypatch, value):
    """A value is a port to both or to neither: `install.sh` stops on one that is not, and the doctor names it instead of probing the default."""
    doctor = _doctor()
    monkeypatch.setenv("OPENASSIST_PORT", value)
    done, _ = _sourced(tmp_path, 'resolve_port "$1"; printf %s "$PORT"', "", {}, OPENASSIST_PORT=value)
    probe = doctor.Probe(repo=tmp_path)
    if done.returncode == 0:
        assert done.stdout == value and probe.port() == int(value) and doctor.check_port(probe).detail != f"OPENASSIST_PORT={value} is not a port number"
    else:
        assert f"OPENASSIST_PORT={value} is not a port number" in done.stderr
        assert probe.port() == doctor.DEFAULT_PORT and "is not a port number" in doctor.check_port(probe).detail


def test_the_port_is_the_environments_then_envs_then_8080(tmp_path):
    def resolved(env: str, **extra: str):
        done, _ = _sourced(tmp_path, 'resolve_port "$1"; printf %s "$PORT"', env, {}, **extra)
        assert done.returncode == 0, done.stderr
        return done.stdout

    assert resolved("") == "8080"
    assert resolved("OTHER=1\nOPENASSIST_PORT=8124\n") == "8124"
    assert resolved('OPENASSIST_PORT="8124"\n') == "8124", "quotes around the value are no part of it"
    assert resolved("OPENASSIST_PORT=8124\n", OPENASSIST_PORT="8123") == "8123", "the environment is read first, as compose reads it"


def test_a_port_named_in_the_environment_is_kept_in_env_for_every_later_command(tmp_path):
    """Written once, replaced when another is named, never written for the default; an unnamed run leaves `.env` alone."""
    def settle(env: str, **extra: str) -> str:
        done, dot_env = _sourced(tmp_path, 'resolve_port "$1"; settle_port "$1"', env, {}, **extra)
        assert done.returncode == 0, done.stderr
        return dot_env.read_text(encoding="utf-8")

    assert settle("OPENASSIST_HOME=/h\n", OPENASSIST_PORT="8123") == "OPENASSIST_HOME=/h\nOPENASSIST_PORT=8123\n"
    assert settle("OPENASSIST_PORT=8123\n", OPENASSIST_PORT="8123") == "OPENASSIST_PORT=8123\n"
    assert settle("OPENASSIST_PORT=8123\nA=1\n", OPENASSIST_PORT="8124") == "A=1\nOPENASSIST_PORT=8124\n"
    assert settle("OPENASSIST_PORT=8123\nA=1\n", OPENASSIST_PORT="8080") == "A=1\n", "the default is the absence of the line"
    assert settle("A=1\n", OPENASSIST_PORT="8080") == "A=1\n"
    assert settle("OPENASSIST_PORT=8123\n") == "OPENASSIST_PORT=8123\n"
    # Every assignment goes before the new one is written, an empty one too: two lines are two answers, and the first one is read by some.
    assert settle("OPENASSIST_PORT=\nA=1\n", OPENASSIST_PORT="8123") == "A=1\nOPENASSIST_PORT=8123\n"
    assert settle("OPENASSIST_PORT=\nA=1\n", OPENASSIST_PORT="8080") == "A=1\n"
    assert settle("OPENASSIST_PORT=1\nOPENASSIST_PORT=\nA=1\n", OPENASSIST_PORT="8123") == "A=1\nOPENASSIST_PORT=8123\n"
    assert settle("export OPENASSIST_PORT=8123\n  OPENASSIST_PORT=\n", OPENASSIST_PORT="8124") == "OPENASSIST_PORT=8124\n"
    assert settle("OPENASSIST_PORT=8123 # a second stack\n", OPENASSIST_PORT="8124") == "OPENASSIST_PORT=8124\n"
    assert settle("OPENASSIST_PORT=8123 # a second stack\n", OPENASSIST_PORT="8123") == "OPENASSIST_PORT=8123 # a second stack\n", "already what was asked"


def test_a_project_named_in_the_environment_is_kept_in_env_so_a_plain_compose_command_reaches_it(tmp_path):
    """Written once; never for the default, never over another project's line, and never in a folder another project already runs from."""
    def settle(env: str, runs: str = "", **extra: str) -> tuple[str, str]:
        ps = f'case "$*" in "ps -a --filter label=com.docker.compose.project.working_dir={tmp_path}/repo "*) printf "%s" "{runs}" ;; *) exit 99 ;; esac'
        done, dot_env = _sourced(tmp_path, 'settle_project "$1"', env, {"docker": ps}, **extra)
        assert done.returncode == 0, done.stderr
        return dot_env.read_text(encoding="utf-8"), done.stderr

    line = "COMPOSE_PROJECT_NAME=oa2\n"
    assert settle("A=1", COMPOSE_PROJECT_NAME="oa2") == (f"A=1\n{line}", "")
    assert settle(line, COMPOSE_PROJECT_NAME="oa2") == (line, "")
    assert settle("COMPOSE_PROJECT_NAME=\nA=1\n", COMPOSE_PROJECT_NAME="oa2") == (f"A=1\n{line}", "")
    assert settle("A=1\n", runs="oa2\noa2\n", COMPOSE_PROJECT_NAME="oa2") == (f"A=1\n{line}", ""), "its own containers, from before the line was kept"
    for env, extra in (("A=1\n", {}), (line, {}), ("A=1\n", {"COMPOSE_PROJECT_NAME": "openassist"})):
        assert settle(env, **extra) == (env, ""), "nothing was asked, or the default was: the file is as it was"
    for bad in ("Not A Name", "x$(id)", "oa2\nOPENASSIST_PORT=1"):
        assert settle("A=1\n", COMPOSE_PROJECT_NAME=bad) == ("A=1\n", ""), "compose refuses the name itself"
    # The plain commands of whoever installed here first must keep reaching their stack.
    kept, said = settle("A=1\n", runs="openassist\nopenassist\n", COMPOSE_PROJECT_NAME="oa2")
    assert kept == "A=1\n" and "the project openassist" in said and "docker compose -p oa2" in said
    kept, said = settle(line, COMPOSE_PROJECT_NAME="oa3")
    assert kept == line and "the project oa2" in said and "docker compose -p oa3" in said


_BUSY = 'port_in_use() { case "$1" in 8080|8081|8082) return 0 ;; *) return 1 ;; esac; }; PORT=8080; check_port'


def test_a_port_another_program_holds_names_the_next_free_one_and_how_to_use_it(tmp_path):
    """No socket is bound: `port_in_use` is replaced, and the docker shim says no console of this project runs."""
    done, _ = _sourced(tmp_path, _BUSY, "", {"docker": "exit 0"})
    assert done.returncode == 1
    assert "port 8080 is in use by another program" in done.stderr and "lsof -nP -iTCP:8080" in done.stderr
    assert "publish the console on 8083: OPENASSIST_PORT=8083 ./install.sh" in done.stderr and "COMPOSE_PROJECT_NAME" not in done.stderr
    second, _ = _sourced(tmp_path, _BUSY, "", {"docker": "exit 0"}, COMPOSE_PROJECT_NAME="oa2")
    assert "COMPOSE_PROJECT_NAME=oa2 OPENASSIST_PORT=8083 ./install.sh" in second.stderr
    nowhere, _ = _sourced(tmp_path, _BUSY.replace("8080|8081|8082", "*"), "", {"docker": "exit 0"})
    assert "OPENASSIST_PORT=<port> ./install.sh" in nowhere.stderr




_RUNNING_ON_8080 = {"docker": 'case "$*" in "compose ps"*) echo abc123 ;; "compose port console 8080") echo 127.0.0.1:8080 ;; *) exit 0 ;; esac'}


@pytest.mark.parametrize("port, level, line", [("8080", 0, "port 8080 is this install's console, already running"),
                                               ("8082", 0, "port 8082 is free"), ("8081", 1, "port 8081 is in use by another program")])
def test_a_running_console_moving_to_another_port_needs_that_port_free(tmp_path, port, level, line):
    """The console on 8080 is no conflict for 8080; moving it to 8082 (free) or 8081 (held by something else) is judged on the new port."""
    busy = 'port_in_use() { [ "$1" = 8081 ]; }'
    done, _ = _sourced(tmp_path, f'{busy}; PORT={port}; check_port', "", _RUNNING_ON_8080)
    assert done.returncode == level and line in done.stdout + done.stderr, (done.stdout, done.stderr)


def test_a_running_console_whose_port_compose_cannot_say_is_taken_to_hold_it(tmp_path):
    """The old reading, kept when `docker compose port` says nothing: a rerun on a busy port is not refused."""
    shims = {"docker": 'case "$*" in "compose ps"*) echo abc123 ;; *) exit 1 ;; esac'}
    done, _ = _sourced(tmp_path, 'port_in_use() { return 0; }; PORT=8080; check_port', "", shims)
    assert done.returncode == 0 and "already running" in done.stdout


def test_logs_needs_an_install_and_help_lists_it_with_the_port(tmp_path):
    _fake_docker(tmp_path / "bin")
    done = _install(tmp_path, "logs")
    assert done.returncode == 1 and "not inside an OpenAssist checkout" in done.stderr
    helped = _install(tmp_path, "--help")
    assert helped.returncode == 0, helped.stderr
    assert "./install.sh logs [service]" in helped.stdout and "OPENASSIST_PORT" in helped.stdout and "COMPOSE_PROJECT_NAME" in helped.stdout
    assert "set -euo pipefail" not in helped.stdout and "unknown argument" not in helped.stderr


# ------------------------------------------------------------------------------------------------ `.env` read as compose reads it
#: (a `.env`, what compose makes of `X`, None when it is not assigned). `install.sh` `env_value` and the doctor's `dotenv_value` are run on every row.
_DOTENV_ROWS = [
    ("X=1\n", "1"), ("X=1 # a second stack\n", "1"), ("X=1\t# tab\n", "1"), ("X=1#not a comment\n", "1#not a comment"),
    ('X="1" # c\n', "1"), ("X='a b' # c\n", "a b"), ('X="a # b"\n', "a # b"), ("X= # nothing\n", ""), ("X=\n", ""),
    ("export X=1\n", "1"), ("  X=1\n", "1"), ("X=1\nX=2\n", "2"), ("X=1\nX=\n", ""), ("X=  spaced  \n", "spaced"),
    ("X=1\r\n", "1"), ("XY=1\n", None), ("# X=1\n", None), ("Y=1\n", None), ("", None),
]


@pytest.mark.parametrize("text, expected", _DOTENV_ROWS, ids=[repr(t) for t, _ in _DOTENV_ROWS])
def test_install_and_the_doctor_read_a_dotenv_value_the_way_compose_does(tmp_path, text, expected):
    done, _ = _sourced(tmp_path, 'printf "%s\\n" "$(env_value "$1/.env" X)"; env_assigns "$1/.env" X && echo assigned || true', text, {})
    assert done.returncode == 0, done.stderr
    assert done.stdout.split("\n")[:-1] == [expected or ""] + (["assigned"] if expected is not None else []), done.stdout
    assert _doctor().dotenv_value(text, "X") == expected


@pytest.mark.parametrize("line, port", [("OPENASSIST_PORT=8123 # second stack", "8123"), ("OPENASSIST_PORT='8123'", "8123"),
                                        ('OPENASSIST_PORT="8123" # second stack', "8123"), ("export OPENASSIST_PORT=8123", "8123"),
                                        ("OPENASSIST_PORT=\nOPENASSIST_PORT=8123", "8123"), ("OPENASSIST_PORT=8123\nOPENASSIST_PORT= # none", "8080")])
def test_a_port_in_env_is_read_the_same_by_the_install_and_the_doctor(tmp_path, monkeypatch, line, port):
    """An inline comment, quotes, `export` and a later line are compose's, so the port the install and the doctor probe is the one compose publishes."""
    doctor = _doctor()
    monkeypatch.delenv("OPENASSIST_PORT", raising=False)
    done, _ = _sourced(tmp_path, 'resolve_port "$1"; printf %s "$PORT"', line + "\n", {})
    assert done.returncode == 0 and done.stdout == port, (done.stdout, done.stderr)

    class Quiet(doctor.Probe):
        def http_get(self, url, timeout=5):
            return None

        def port_open(self, port):
            return False

    probe = Quiet(repo=tmp_path / "repo")
    assert probe.port() == int(port) and doctor.check_port(probe).detail == f"nothing listens on {port}"


def test_a_bad_port_in_env_is_named_without_its_comment(tmp_path, monkeypatch):
    doctor = _doctor()
    monkeypatch.delenv("OPENASSIST_PORT", raising=False)
    done, _ = _sourced(tmp_path, 'resolve_port "$1"', "OPENASSIST_PORT=http # second stack\n", {})
    assert done.returncode == 1 and "OPENASSIST_PORT=http is not a port number" in done.stderr
    assert doctor.check_port(doctor.Probe(repo=tmp_path / "repo")).detail == "OPENASSIST_PORT=http is not a port number"


# ------------------------------------------------------------------------------------------------ the project, as compose names it
def test_the_default_project_is_the_compose_files_name():
    import re

    named = re.search(r"^name:\s*(\S+)\s*$", (REPO / "docker-compose.yml").read_text(encoding="utf-8"), re.M)
    default = re.search(r"^DEFAULT_PROJECT=(\S+)", (REPO / "install.sh").read_text(encoding="utf-8"), re.M)
    assert named and default and named.group(1) == default.group(1) == "openassist"


@pytest.mark.parametrize("env_text, exported, project", [
    ("", {}, "openassist"), ("A=1\n", {}, "openassist"), ("COMPOSE_PROJECT_NAME=oa2\n", {}, "oa2"),
    ("COMPOSE_PROJECT_NAME=oa2 # a second stack\n", {}, "oa2"), ('COMPOSE_PROJECT_NAME="oa2"\n', {}, "oa2"),
    ("COMPOSE_PROJECT_NAME=\n", {}, "openassist"),
    ("COMPOSE_PROJECT_NAME=oa2\n", {"COMPOSE_PROJECT_NAME": "oa3"}, "oa3"),       # the environment is read first, as compose reads it
    ("", {"COMPOSE_PROJECT_NAME": "oa3"}, "oa3")])
def test_the_project_is_the_environments_then_envs_then_the_compose_files(tmp_path, env_text, exported, project):
    done, _ = _sourced(tmp_path, 'compose_project "$1"', env_text, {}, **exported)
    assert done.returncode == 0 and done.stdout == project, (done.stdout, done.stderr)


_TWO_PROJECTS_RUN = {"docker": """case "$*" in
  "image inspect --format {{.Id}} openassist:local") echo sha256:aaa ;;
  "image inspect --format {{.Id}} "*) echo sha256:bbb ;;
  "ps --filter ancestor=openassist:local"*) printf 'oa2-console-1 oa2\nother-console-1 other\n' ;;
  *) exit 99 ;;
esac"""}


@pytest.mark.parametrize("env_text, exported, held", [
    ("COMPOSE_PROJECT_NAME=oa2\n", {}, "other-console-1"),                            # named only in `.env`: oa2's own container is not another's
    ("COMPOSE_PROJECT_NAME=oa2 # second stack\n", {}, "other-console-1"),
    ("", {}, "oa2-console-1, other-console-1"),                                         # the default project: both are another's
    ("COMPOSE_PROJECT_NAME=oa2\n", {"COMPOSE_PROJECT_NAME": "other"}, "oa2-console-1")])  # the environment outranks `.env`
def test_the_guard_on_a_local_tag_asks_which_project_this_stack_is_the_way_compose_does(tmp_path, env_text, exported, held):
    done, _ = _sourced(tmp_path, 'cd "$1"; local_tag_held_by openassist ghcr.io/selfhosted-agents/openassist@sha256:0', env_text, _TWO_PROJECTS_RUN, **exported)
    assert done.returncode == 0 and done.stdout == held, (done.stdout, done.stderr)


def test_a_project_named_only_in_env_is_the_project_of_the_closing_box_the_logs_and_the_tag_guard(tmp_path):
    """No `COMPOSE_PROJECT_NAME` is exported: the stack `.env` names is the one compose targets, so the commands carry it and its own containers do not hold its tag."""
    from tests.deploy.test_install_release import _installed

    box = _installed(tmp_path)
    (box.dir / ".env").write_text((box.dir / ".env").read_text(encoding="utf-8") + "COMPOSE_PROJECT_NAME=oa2 # a second stack\n", encoding="utf-8")
    own = box.run(box.dir / "install.sh", cwd=box.dir, FAKE_LOCAL_ID="sha256:aaa", FAKE_RELEASE_ID="sha256:bbb", FAKE_PS="oa2-console-1 oa2")
    assert own.returncode == 0, own.stdout + own.stderr
    assert len([c for c in box.calls() if c.startswith("docker tag ghcr.io/selfhosted-agents/")]) == 3, "oa2's own container does not hold the tag"
    assert "COMPOSE_PROJECT_NAME=oa2 ./install.sh doctor" in own.stdout and "docker compose -p oa2 down" in own.stdout
    box.log.write_text("", encoding="utf-8")
    other = box.run(box.dir / "install.sh", cwd=box.dir, FAKE_LOCAL_ID="sha256:aaa", FAKE_RELEASE_ID="sha256:bbb", FAKE_PS="openassist-console-1 openassist")
    assert other.returncode == 0 and "another project (openassist-console-1)" in other.stderr
    assert not [c for c in box.calls() if c.startswith("docker tag ghcr.io/selfhosted-agents/")], "the default stack's running container is another's"
    assert box.run(box.dir / "install.sh", "logs", "console", cwd=box.dir).returncode == 0
    assert "docker compose -p oa2 logs -f --tail 100 console" in box.calls()


def test_the_doctor_names_the_project_env_names(tmp_path, monkeypatch):
    doctor = _doctor()
    (tmp_path / ".env").write_text("COMPOSE_PROJECT_NAME=oa2 # a second stack\n", encoding="utf-8")
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)
    assert doctor._project(doctor.Probe(repo=tmp_path)) == "oa2"
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "oa3")
    assert doctor._project(doctor.Probe(repo=tmp_path)) == "oa3"
    monkeypatch.delenv("COMPOSE_PROJECT_NAME")
    (tmp_path / ".env").unlink()
    assert doctor._project(doctor.Probe(repo=tmp_path)) == "openassist"


#: What `uname -s` says in Git Bash, MSYS2 and Cygwin on Windows 10.
_WINDOWS_SHELLS = ["MINGW64_NT-10.0-19045", "MINGW32_NT-10.0-19045", "MSYS_NT-10.0-19045", "CYGWIN_NT-10.0-19045"]
#: A kernel's `/proc/version`: WSL2's, WSL1's (a capital M), a Linux distribution's, and a Raspberry Pi's.
_WSL2_KERNEL = "Linux version 5.15.153.1-microsoft-standard-WSL2 (root@1c602f52c2e4) (gcc (GCC) 11.2.0) #1 SMP Fri Mar 29 23:14:13 UTC 2024"
_WSL1_KERNEL = "Linux version 4.4.0-19041-Microsoft (builder@example.com) (gcc version 5.4.0 (GCC) ) #1237-Microsoft Sat Sep 11 14:32:00 PST 2021"
_PLAIN_KERNEL = "Linux version 6.8.0-45-generic (buildd@lcy02-amd64-051) (x86_64-linux-gnu-gcc-13 (Ubuntu 13.2.0-23ubuntu4) 13.2.0) #45-Ubuntu SMP"


def _fake_windows_shell(tmp_path: Path, uname: str) -> Path:
    """A `uname` that says Git Bash, and a `docker` that records that it ran: nothing may ask Docker, or write anything, in Git Bash."""
    ran = tmp_path / "docker-ran"
    _shims(tmp_path / "bin", {"uname": f"echo {uname}", "docker": f'echo "$*" >> "{ran}"; exit 99'})
    return ran


@pytest.mark.parametrize("uname", _WINDOWS_SHELLS)
def test_git_bash_stops_before_anything_and_points_to_wsl2_not_to_docker_engine(tmp_path, uname):
    ran = _fake_windows_shell(tmp_path, uname)
    done = _install(tmp_path)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "Git Bash on Windows" in done.stderr and "WSL2" in done.stderr and "wsl --install" in done.stderr
    assert "get-started/install/#on-windows-community-tested" in done.stderr
    assert "Docker Engine" not in done.stdout + done.stderr, "the Linux advice for a machine that cannot run it"
    assert done.stdout == "" and not ran.exists(), "it stops before it checks Docker or prints a step"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bin", "install.sh"], "and before it writes anything"


@pytest.mark.parametrize("args", [("doctor",), ("update",), ("logs",), ("--help",)])
def test_git_bash_stops_every_command_not_only_the_install(tmp_path, args):
    ran = _fake_windows_shell(tmp_path, "MINGW64_NT-10.0-19045")
    done = _install(tmp_path, *args)
    assert done.returncode == 1 and "runs inside WSL2" in done.stderr and not ran.exists(), done.stdout + done.stderr


def test_linux_and_a_mac_are_not_taken_for_git_bash(tmp_path):
    for uname in ("Linux", "Darwin"):
        _shims(tmp_path / "bin", {"uname": f"echo {uname}"})
        _fake_docker(tmp_path / "bin", info_rc=1, info_err="Cannot connect to the Docker daemon")
        done = _install(tmp_path)
        assert done.returncode == 1 and "Docker is not running" in done.stderr and "WSL2" not in done.stderr, (uname, done.stderr)


def test_the_docs_link_the_installer_prints_is_a_heading_of_the_install_page():
    """The installer's link ends at the install page's Windows section: a renamed heading would send the reader to the top of the page."""
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    url = next(line.split('"')[1] for line in text.splitlines() if line.startswith("WINDOWS_DOCS="))
    page, anchor = url.removeprefix("https://selfhosted-agents.github.io/openassist/").split("#")
    assert page == "get-started/install/"
    assert "## On Windows (community-tested)" in (REPO / "docs" / "get-started" / "install.md").read_text(encoding="utf-8")
    assert anchor == "on-windows-community-tested"


def _note_wsl(tmp_path: Path, kernel: str | None) -> subprocess.CompletedProcess:
    """`note_wsl` alone: install.sh sourced, reading a stand-in `/proc/version` (`None`: none at all, as on a Mac)."""
    version = tmp_path / "proc-version"
    if kernel is not None:
        version.write_text(kernel + "\n", encoding="utf-8")
    return subprocess.run(["bash", "-c", 'source "$1"; note_wsl "$2"', "oa-test", str(REPO / "install.sh"), str(version)],
                          capture_output=True, text=True, check=False, env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path)})


@pytest.mark.parametrize("kernel", [_WSL2_KERNEL, _WSL1_KERNEL, _WSL2_KERNEL.replace("microsoft", "MICROSOFT")])
def test_under_wsl_the_install_says_the_idle_shutdown_and_the_ollama_on_windows_once_with_the_link(tmp_path, kernel):
    done = _note_wsl(tmp_path, kernel)
    assert done.returncode == 0 and done.stderr == "", done.stderr
    assert done.stdout.count("NOTE") == 1 and "stops an idle distro, and OpenAssist with it" in done.stdout
    assert "the containers may not reach an Ollama on Windows" in done.stdout
    assert done.stdout.count("get-started/install/#on-windows-community-tested") == 1


@pytest.mark.parametrize("kernel", [_PLAIN_KERNEL, None])
def test_off_wsl_there_is_no_note(tmp_path, kernel):
    done = _note_wsl(tmp_path, kernel)
    assert done.returncode == 0 and done.stdout == "" and done.stderr == ""


def test_the_wsl_note_comes_with_the_install_and_with_no_other_command(tmp_path):
    """Run whole against a stand-in `/proc/version`: the install prints it once (before Docker is asked), `doctor`, `update` and `logs` print none."""
    version = tmp_path / "proc-version"
    version.write_text(_WSL2_KERNEL + "\n", encoding="utf-8")
    _fake_docker(tmp_path / "bin")
    installed = _install(tmp_path, proc_version=version)
    assert installed.returncode == 1, "no checkout to install from: the run ends after its checks"
    assert installed.stdout.count("this is WSL") == 1 and installed.stdout.index("this is WSL") < installed.stdout.index("Docker engine")
    for command in ("doctor", "update", "logs"):
        other = _install(tmp_path, command, proc_version=version)
        assert "this is WSL" not in other.stdout + other.stderr, command
    off = tmp_path / "plain"
    off.mkdir()
    (off / "proc-version").write_text(_PLAIN_KERNEL + "\n", encoding="utf-8")
    assert "this is WSL" not in _install(tmp_path, proc_version=off / "proc-version").stdout

