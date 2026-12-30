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


def _install(tmp_path: Path, *args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
    """Run a copy of install.sh that sits outside any checkout, so only the cwd or OPENASSIST_DIR can name one."""
    copy = tmp_path / "install.sh"
    shutil.copy(REPO / "install.sh", copy)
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
    assert env == 'OPENASSIST_DOCKER_GID="988"\n' and done.stderr == "" and "for plugins: 988" in done.stdout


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

