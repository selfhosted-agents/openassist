"""`deploy/doctor.py` loaded by path against a fake machine (the `Probe` it asks the world through): every check's OK, WARN and FAIL, and the one-line fix on each."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("oa_doctor", REPO / "deploy" / "doctor.py")
doctor = importlib.util.module_from_spec(_spec)
sys.modules["oa_doctor"] = doctor
_spec.loader.exec_module(doctor)

GIB = 1024 ** 3
HEALTHY = {"status": "ok", "ready": True, "reachable": {n: True for n in doctor.REACHABLE}}
PS = [{"Service": "console", "State": "running", "Health": "healthy"},
      {"Service": "smokescreen", "State": "running", "Health": "healthy"},
      {"Service": "volume-init-room", "State": "exited", "Health": "", "ExitCode": 0}]
PROVIDERS = ("  PROVIDERS\n  slug           group    wire                 key          endpoint\n"
             "  ollama-local   local    openai-compat        not needed   http://host.docker.internal:11434/v1\n"
             "  anthropic      cloud    anthropic            {key:<12} https://api.anthropic.com\n"
             "\n  openassist providers enrol <slug>              key on stdin, never in argv\n")


class FakeProbe(doctor.Probe):
    """A machine described by its answers. `answers` maps a word in the command to (rc, output)."""

    def __init__(self, *, platform="darwin", answers=None, health=HEALTHY, port_open=None, home_free=50 * GIB,
                 meminfo=None, env=None, on_host_ollama=False):
        super().__init__(project="fake")
        self.answers = {
            "version": (0, "29.6.2"), "compose version": (0, "v2.32.1"), "MemTotal": (0, str(8 * GIB)),
            "df": (0, "Filesystem 1024-blocks Used Available Capacity Mounted on\noverlay 100 50 52428800 50% /\n"),
            "ps": (0, "\n".join(json.dumps(r) for r in PS)),
            "host-gateway": (0, "192.168.65.254\n"),
            "providers": (0, PROVIDERS.format(key="enrolled")),
            "owner-hosts": (1, ""),
            "HTTPS_PROXY": (0, json.dumps({"error": "Tunnel connection failed: 502 Bad Gateway"})),
            "EXEC_PUBLIC_KEY": (0, "pub-key\n"),
            "daemon_is_short": (0, json.dumps({"model": "llama3.2:1b", "loaded": True, "short": ""})),
            "network inspect": (0, "172.17.0.1 \n"),
            "doctor --json": (0, json.dumps([{"id": "scheduler", "name": "Scheduler", "state": "ok", "sentence": "checked in 3s ago"}])),
            "config --services": (0, "console\nsmokescreen\nvolume-init-room\n"),
            "com.docker.compose.project": (0, "fake-console-1|console\nfake-smokescreen-1|smokescreen\nfake-volume-init-room-1|volume-init-room\n"),
            **(answers or {})}
        self._platform, self._health, self._home_free = platform, health, home_free
        self._port_open = port_open if port_open is not None else health is not None
        self._meminfo, self._on_host_ollama = meminfo, on_host_ollama
        self._env = {"OPENASSIST_EXEC_PUBLIC_KEY": "pub-key"} if env is None else env
        self.ran: list[list[str]] = []

    def run(self, argv, stdin=None, timeout=60):
        self.ran.append(argv)
        line = " ".join(argv)
        for word in ("doctor --json", "owner-hosts", "config --services", "com.docker.compose.project", "daemon_is_short", "network inspect", "EXEC_PUBLIC_KEY", "compose version", "HTTPS_PROXY", "host-gateway", "MemTotal", "providers", "df", "ps", "version"):
            if word in line:
                return self.answers[word]
        raise AssertionError(f"unexpected command: {line}")

    def http_get(self, url, timeout=5):
        if url == self.health_url():
            return (200, json.dumps(self._health)) if self._health is not None else None
        if "/api/version" in url:
            return (200, '{"version":"0.12.0"}') if self._on_host_ollama else None
        raise AssertionError(url)

    def port_open(self, port):
        return self._port_open

    def disk_free(self, path):
        return self._home_free

    def platform(self):
        return self._platform

    def meminfo_available(self):
        return self._meminfo

    def dotenv(self, name):
        return self._env.get(name)


def test_a_healthy_machine_is_all_ok_and_exits_zero():
    out = io.StringIO()
    assert doctor.run(FakeProbe(), out=out) == 0, out.getvalue()
    lines = out.getvalue().splitlines()
    assert [ln.split()[0] for ln in lines] == ["OK"] * len(doctor.CHECKS), out.getvalue()
    assert "OK    chat window   Ollama holds llama3.2:1b with room for a chat turn" in lines
    assert "reaches all 5: sentinel, vault, agent, runner, rooms" in out.getvalue()


def test_the_consoles_health_rows_print_with_their_fixes_and_an_unknown_row_is_never_ok():
    rows = [{"name": "Vault", "state": "fail", "sentence": "is not answering", "fix": "docker compose up -d --wait vault"},
            {"name": "Memory search", "state": "unknown", "sentence": "the model list is not read"}]
    said = doctor.check_rows(FakeProbe(answers={"doctor --json": (0, "warming up\n" + json.dumps(rows))}))
    assert [(r.level, r.name) for r in said] == [(doctor.FAIL, "Vault"), (doctor.WARN, "Memory search")]
    assert said[0].fix == "docker compose up -d --wait vault" and said[1].detail.startswith("not known: ")
    out = io.StringIO()
    assert doctor.run(FakeProbe(answers={"doctor --json": (0, json.dumps(rows))}), out=out) == 1
    assert "FAIL  Vault" in out.getvalue()
    assert doctor.check_rows(FakeProbe(answers={"doctor --json": (1, "no such service")}))[0].level == doctor.WARN


def test_docker_absent_is_the_only_line_and_says_how_to_install_it():
    out = io.StringIO()
    p = FakeProbe(platform="linux", answers={"version": (127, "docker: not found")})
    assert doctor.run(p, out=out) == 1
    text = out.getvalue()
    assert text.startswith("FAIL  docker") and "docs.docker.com/engine/install" in text
    assert len(text.splitlines()) == 2, "every later check asks Docker, so none runs"


@pytest.mark.parametrize("platform, fix", [("darwin", "Docker Desktop or OrbStack"), ("linux", "systemctl start docker")])
def test_docker_not_answering_names_the_way_to_start_it(platform, fix):
    r = doctor.check_docker(FakeProbe(platform=platform, answers={"version": (1, "Cannot connect")}))
    assert r.level == doctor.FAIL and fix in r.fix


def test_compose_v1_only_fails_and_an_old_engine_warns():
    r = doctor.check_docker(FakeProbe(answers={"compose version": (1, "unknown command")}))
    assert r.level == doctor.FAIL and "Compose" in r.fix
    r = doctor.check_docker(FakeProbe(answers={"version": (0, "20.10.24")}))
    assert r.level == doctor.WARN and "upgrade" in r.fix


@pytest.mark.parametrize("gib, level", [(3, "FAIL"), (5, "WARN"), (7.7, "OK"), (16, "OK")])
def test_memory_floors(gib, level):
    r = doctor.check_memory(FakeProbe(answers={"MemTotal": (0, str(int(gib * GIB)))}))
    assert r.level == level, r
    if level != "OK":
        assert "Settings > Resources > Memory" in r.fix


def test_memory_warns_when_a_linux_host_has_little_free():
    r = doctor.check_memory(FakeProbe(platform="linux", answers={"MemTotal": (0, str(16 * GIB))}, meminfo=GIB // 2))
    assert r.level == doctor.WARN and "0.5 GiB free" in r.detail


@pytest.mark.parametrize("free_kb, level", [(1024 ** 2, "FAIL"), (5 * 1024 ** 2, "WARN"), (50 * 1024 ** 2, "OK")])
def test_disk_is_dockers_own_disk(free_kb, level):
    df = f"Filesystem 1024-blocks Used Available Capacity Mounted on\noverlay 1 1 {free_kb} 1% /\n"
    r = doctor.check_disk(FakeProbe(answers={"df": (0, df)}))
    assert r.level == level and "Docker's disk" in r.detail
    if level != "OK":
        assert "never add --volumes" in r.fix


def test_disk_falls_back_to_the_home_disk_before_the_image_exists():
    r = doctor.check_disk(FakeProbe(answers={"df": (125, "Unable to find image")}, home_free=GIB))
    assert r.level == doctor.FAIL and "this machine's disk" in r.detail


def test_port_held_by_something_else_fails_with_the_command_that_names_it():
    r = doctor.check_port(FakeProbe(health=None, port_open=True))
    assert r.level == doctor.FAIL and "lsof -nP -iTCP:8080" in r.fix
    r = doctor.check_port(FakeProbe(health=None, port_open=False))
    assert r.level == doctor.FAIL and "up -d --wait" in r.fix


def test_the_port_is_the_one_open_assist_port_names_and_every_check_asks_that_one():
    """`OPENASSIST_PORT` (the environment, else `.env`: `Probe.dotenv`) moves the console's port for the doctor as it does for compose."""
    p = FakeProbe(env={"OPENASSIST_PORT": "8123"})
    assert p.port() == 8123 and p.health_url() == "http://127.0.0.1:8123/api/v1/health"
    assert doctor.check_port(p).detail == "8123 answers as OpenAssist"
    held = doctor.check_port(FakeProbe(env={"OPENASSIST_PORT": "8123"}, health=None, port_open=True))
    assert held.level == doctor.FAIL and "iTCP:8123" in held.fix and "OPENASSIST_PORT" in held.fix
    down = doctor.check_port(FakeProbe(env={"OPENASSIST_PORT": "8123"}, health=None, port_open=False))
    assert down.level == doctor.FAIL and down.detail == "nothing listens on 8123"
    assert FakeProbe().port() == doctor.DEFAULT_PORT == 8080


@pytest.mark.parametrize("value", ["abc", "0", "65536", "08080", "80 80", "8080/tcp"])
def test_a_port_that_is_no_port_number_is_a_fail_naming_the_value(value):
    r = doctor.check_port(FakeProbe(env={"OPENASSIST_PORT": value}))
    assert r.level == doctor.FAIL and f"OPENASSIST_PORT={value} is not a port number" in r.detail and ".env" in r.fix


def test_an_unhealthy_container_is_named_with_its_logs_command():
    rows = [*PS, {"Service": "vault", "State": "running", "Health": "unhealthy"}]
    r = doctor.check_containers(FakeProbe(answers={"ps": (0, "\n".join(json.dumps(x) for x in rows))}))
    assert r.level == doctor.FAIL and "vault unhealthy" in r.detail and r.fix.endswith("logs --tail 50 vault")


def test_a_failed_init_container_fails_and_a_finished_one_does_not():
    rows = [*PS[:2], {"Service": "volume-init-rails", "State": "exited", "ExitCode": 1}]
    r = doctor.check_containers(FakeProbe(answers={"ps": (0, "\n".join(json.dumps(x) for x in rows))}))
    assert r.level == doctor.FAIL and "volume-init-rails exited 1" in r.detail


def test_compose_before_2_21_printed_one_array_and_it_is_read_too():
    r = doctor.check_containers(FakeProbe(answers={"ps": (0, json.dumps(PS))}))
    assert r.level == doctor.OK, r


def test_health_naming_an_unreachable_service_fails():
    health = {**HEALTHY, "reachable": {**HEALTHY["reachable"], "rooms": False}}
    r = doctor.check_containers(FakeProbe(health=health))
    assert r.level == doctor.FAIL and "cannot reach rooms" in r.detail and r.fix.endswith("rooms")


def test_rooms_down_on_linux_names_the_docker_group_line_not_the_logs():
    """Docker Engine's socket belongs to the `docker` group; a broker outside it is up and cannot reach the engine."""
    health = {**HEALTHY, "reachable": {**HEALTHY["reachable"], "rooms": False}}
    r = doctor.check_containers(FakeProbe(platform="linux", health=health, env={}))
    assert r.level == doctor.FAIL and doctor.DOCKER_GID_LINE in r.fix and "logs" not in r.fix and "\n" not in r.fix
    r = doctor.check_containers(FakeProbe(platform="linux", health=health, env={"OPENASSIST_DOCKER_GID": "988"}))
    assert "OPENASSIST_DOCKER_GID in .env must be" in r.fix and "stat -c %g /var/run/docker.sock" in r.fix


def test_the_doctor_and_the_console_give_one_ollama_fix():
    """The console's listing error and the doctor's Linux fix are one sentence (`core/inference/ollama_reach.py`), and it keeps the host's CLI working."""
    answers = {"providers": (0, PROVIDERS.format(key="—"))}
    r = doctor.check_model(FakeProbe(platform="linux", answers={**answers, "network inspect": (0, "10.9.0.1 \n")}, on_host_ollama=True,
                                     env={"OPENASSIST_OLLAMA_BIND_IP": "10.9.0.1", "OPENASSIST_EXEC_PUBLIC_KEY": "k"}))
    fix = doctor.ollama_reach.linux_fix("10.9.0.1")
    assert r.fix.startswith(fix) and fix in doctor.ollama_reach.unreachable("Ollama on this machine", "10.9.0.1")
    assert "run the CLI as OLLAMA_HOST=10.9.0.1:11434 ollama" in fix and "0.0.0.0" not in fix
    assert "type two lines, [Service] and Environment=OLLAMA_HOST=10.9.0.1:11434" in fix, "two lines: one pasted line is a header systemd ignores"
    assert "Every container on this machine can then reach Ollama; the local network cannot" in fix
    r = doctor.check_model(FakeProbe(platform="linux", on_host_ollama=True,
                                     answers={**answers, "host-gateway": (0, "172.18.0.1\n"), "network inspect": (0, "172.18.0.1 \n")}))
    assert "OLLAMA_HOST=172.18.0.1:11434" in r.fix, "with nothing in .env, the engine's own answer"
    assert "usually 172.17.0.1" in doctor.ollama_reach.unreachable("Ollama on this machine"), "no address known: the bridge, said as usual"


def test_ollama_on_localhost_only_gets_the_override_as_commands_to_paste_with_the_bridge_address_filled_in():
    """Under Linux, Ollama answers on this machine and not the vault: the fix ends in the systemd override as bare commands, one per line. No `#` anywhere
    (an unquoted `#` is an argument to the owner's zsh), no `<placeholder>`, never 0.0.0.0."""
    answers = {"providers": (0, PROVIDERS.format(key="—")), "network inspect": (0, "10.9.0.1 \n")}
    r = doctor.check_model(FakeProbe(platform="linux", answers=answers, on_host_ollama=True,
                                     env={"OPENASSIST_OLLAMA_BIND_IP": "10.9.0.1", "OPENASSIST_EXEC_PUBLIC_KEY": "k"}))
    head, block = r.fix.split("\nTo paste on this machine:\n")
    assert head.startswith(doctor.ollama_reach.linux_fix("10.9.0.1"))
    assert block.splitlines() == [
        "sudo mkdir -p /etc/systemd/system/ollama.service.d",
        "printf '[Service]\\nEnvironment=\"OLLAMA_HOST=10.9.0.1:11434\"\\n' | sudo tee /etc/systemd/system/ollama.service.d/openassist.conf",
        "sudo systemctl daemon-reload",
        "sudo systemctl restart ollama"]
    assert "#" not in block and "<" not in block and "0.0.0.0" not in block
    out = io.StringIO()
    doctor.run(FakeProbe(platform="linux", answers=answers, on_host_ollama=True, env={"OPENASSIST_OLLAMA_BIND_IP": "10.9.0.1", "OPENASSIST_EXEC_PUBLIC_KEY": "k"}), out)
    printed = out.getvalue().splitlines()
    assert any(line.strip() == "sudo systemctl restart ollama" for line in printed), "every command is on a line of its own, indented, with nothing after it"


def test_with_no_bridge_address_known_the_fix_prints_no_commands_to_paste_and_a_mac_gets_none():
    answers = {"providers": (0, PROVIDERS.format(key="—")), "network inspect": (1, "no such network")}
    r = doctor.check_model(FakeProbe(platform="linux", answers=answers, on_host_ollama=True, env={"OPENASSIST_EXEC_PUBLIC_KEY": "k"}))
    assert "To paste" not in r.fix and "sudo" not in r.fix.split("sudo systemctl edit ollama")[0]
    r = doctor.check_model(FakeProbe(platform="darwin", answers=answers, on_host_ollama=True, env={"OPENASSIST_EXEC_PUBLIC_KEY": "k"}))
    assert "To paste" not in r.fix and "systemctl" not in r.fix


@pytest.mark.parametrize("bridge", [None, "", "0.0.0.0", "127.0.0.1", "8.8.8.8", "172.17.0.1; rm -rf ~", "172.17.0.1 && id", "$(id)"])
def test_the_override_is_never_written_for_an_address_that_is_not_a_private_bridge_one(bridge):
    assert doctor.ollama_reach.linux_paste(bridge) == []


def test_the_override_names_the_port_the_stack_was_told():
    assert "OLLAMA_HOST=172.17.0.1:11500" in doctor.ollama_reach.linux_paste("172.17.0.1", 11500)[1]


def test_the_fix_names_an_address_only_when_it_is_the_docker_bridges():
    """The address in Ollama's fix is the bridge's gateway, and only when `host.docker.internal` means it here: never another (a LAN address a
    host-gateway setting names, say); then the sentence names the bridge without one, as the console does with nothing in its environment."""
    answers = {"providers": (0, PROVIDERS.format(key="—")), "network inspect": (0, "172.17.0.1 \n")}
    r = doctor.check_model(FakeProbe(platform="linux", answers=answers, on_host_ollama=True,
                                     env={"OPENASSIST_MACHINE_HOST_IP": "192.168.1.20", "OPENASSIST_EXEC_PUBLIC_KEY": "k"}))
    assert "192.168.1.20" not in r.fix and r.fix.startswith(doctor.ollama_reach.linux_fix(None))
    r = doctor.check_model(FakeProbe(platform="linux", answers={**answers, "network inspect": (1, "no such network")}, on_host_ollama=True,
                                     env={"OPENASSIST_MACHINE_HOST_IP": "172.17.0.1", "OPENASSIST_EXEC_PUBLIC_KEY": "k"}))
    assert "usually 172.17.0.1" in r.fix, "the engine could not say: the bridge, said as usual"


@pytest.mark.parametrize("kept", ["10.9.0.1", "not-an-address", "172.17.0.1; rm -rf ~", "192.168.1.20"])
def test_an_address_exported_in_the_shell_is_checked_before_the_fix_names_it(kept):
    """`OPENASSIST_OLLAMA_BIND_IP` exported in the shell outranks `.env`: it is named only when it is an IPv4 address among the bridge's gateways."""
    answers = {"providers": (0, PROVIDERS.format(key="—")), "network inspect": (0, "10.9.0.1 172.17.0.1 \n")}
    r = doctor.check_model(FakeProbe(platform="linux", answers=answers, on_host_ollama=True,
                                     env={"OPENASSIST_OLLAMA_BIND_IP": kept, "OPENASSIST_EXEC_PUBLIC_KEY": "k"}))
    if kept == "10.9.0.1":
        assert "OLLAMA_HOST=10.9.0.1:11434" in r.fix
    else:
        assert kept not in r.fix and r.fix.startswith(doctor.ollama_reach.linux_fix(None))


def test_a_chat_window_too_small_warns_with_the_first_run_tests_own_fix():
    """The doctor runs `window.daemon_is_short` in the console, the function the first-run test runs, and says its sentence as the fix."""
    sentence = ("Ollama has llama3.2:1b loaded with 4,096 tokens, less than `agent.local_window_tokens` (32,768): raise `OLLAMA_CONTEXT_LENGTH` "
                "to 32,768 or more and reload the model to use all of it.")
    probe = FakeProbe(platform="linux", answers={"daemon_is_short": (0, "a log line\n" + json.dumps({"model": "llama3.2:1b", "loaded": True, "short": sentence}))})
    out = io.StringIO()
    assert doctor.run(probe, out=out) == 0, "a warning: the stack is up, and the fix is Ollama's"
    assert "WARN  chat window   Ollama holds llama3.2:1b with less room than a chat turn needs" in out.getvalue()
    assert f"fix: {sentence}" in out.getvalue()
    ran = next(" ".join(a) for a in probe.ran if "daemon_is_short" in " ".join(a))
    assert "exec -T console python -c" in ran and "window.daemon_is_short(model, slug)" in ran, "the console's own function, not a copy"


@pytest.mark.parametrize("said", [{}, {"model": "llama3.2:1b", "loaded": False, "read": False}, "rc1"])
def test_the_chat_window_line_is_skipped_with_no_local_model_or_nothing_to_read(said):
    """No chat model on this machine's Ollama, Ollama unreadable, or the console not answering: no line (`model` and `containers` say those)."""
    answer = (1, "service console is not running") if said == "rc1" else (0, json.dumps(said))
    out = io.StringIO()
    assert doctor.run(FakeProbe(answers={"daemon_is_short": answer}), out=out) == 0
    assert "chat window" not in out.getvalue()
    r = doctor.check_window(FakeProbe(answers={"daemon_is_short": (0, json.dumps({"model": "m", "loaded": False, "read": True}))}))
    assert r.level == doctor.OK and "not loaded" in r.detail


def test_the_window_probe_runs_against_the_real_modules(monkeypatch):
    """`WINDOW_PROBE` imports what it names, and says `short` from `daemon_is_short` itself."""
    import contextlib

    from core.inference import daemon, resolve, window

    class Got:
        members = (("anthropic", "claude"), ("ollama-local", "llama3.2:1b"))

    monkeypatch.setattr(resolve, "resolve", lambda role: Got)
    monkeypatch.setattr(daemon, "context_of", lambda slug, model: 4096)
    monkeypatch.setattr(window, "daemon_is_short", lambda model, slug: f" short {slug}/{model}")
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        exec(doctor.WINDOW_PROBE, {})  # noqa: S102 - our own constant
    assert json.loads(printed.getvalue()) == {"model": "llama3.2:1b", "loaded": True, "short": "short ollama-local/llama3.2:1b"}


def test_no_containers_fails_with_the_install_command():
    r = doctor.check_containers(FakeProbe(answers={"ps": (0, "")}))
    assert r.level == doctor.FAIL and "install.sh" in r.fix


def test_a_proxy_allowing_another_address_than_the_engines_host_warns():
    """Docker Engine maps host-gateway to 172.17.0.1, and the proxy's default allows Desktop's address."""
    r = doctor.check_host_address(FakeProbe(platform="linux", answers={"host-gateway": (0, "172.17.0.1\n")}))
    assert r.level == doctor.WARN and "192.168.65.254" in r.detail and "install.sh" in r.fix
    r = doctor.check_host_address(FakeProbe(platform="linux", answers={"host-gateway": (0, "172.17.0.1\n")},
                                            env={"OPENASSIST_MACHINE_HOST_IP": "172.17.0.1", "OPENASSIST_EXEC_PUBLIC_KEY": "k"}))
    assert r.level == doctor.OK


def test_a_cloud_key_or_ollama_through_the_vault_is_a_model():
    assert doctor.check_model(FakeProbe()).detail == "key enrolled for anthropic"
    ollama = {"providers": (0, PROVIDERS.format(key="—")),
              "HTTPS_PROXY": (0, json.dumps({"status": 200, "body": '{"version":"0.12.0"}'}))}
    r = doctor.check_model(FakeProbe(answers=ollama))
    assert r.level == doctor.OK and "Ollama answers the vault on port 11434" in r.detail


def test_ollama_on_the_host_refused_by_the_proxy_points_at_the_install():
    answers = {"providers": (0, PROVIDERS.format(key="—")),
               "HTTPS_PROXY": (0, json.dumps({"error": "Tunnel connection failed: 407 Request Rejected by Proxy"}))}
    r = doctor.check_model(FakeProbe(platform="linux", answers=answers, on_host_ollama=True))
    assert r.level == doctor.FAIL and "install.sh" in r.fix


def test_ollama_on_a_linux_host_unreachable_from_the_vault_says_to_bind_it_wider():
    answers = {"providers": (0, PROVIDERS.format(key="—"))}
    r = doctor.check_model(FakeProbe(platform="linux", answers=answers, on_host_ollama=True,
                                     env={"OPENASSIST_OLLAMA_PORT": "11500", "OPENASSIST_EXEC_PUBLIC_KEY": "k", "OPENASSIST_MACHINE_HOST_IP": "172.17.0.1"}))
    assert r.level == doctor.FAIL and "OLLAMA_HOST=172.17.0.1:11500" in r.fix and "0.0.0.0" not in r.fix, (
        "the bridge address, never every interface: Ollama has no login")
    probe = FakeProbe(platform="linux", answers=answers, env={"OPENASSIST_OLLAMA_PORT": "11500", "OPENASSIST_EXEC_PUBLIC_KEY": "k"})
    doctor.check_model(probe)
    assert probe.ran[-1][-1] == "11500", "the vault is asked on the configured port"


def test_no_model_at_all_warns_with_where_to_add_one():
    r = doctor.check_model(FakeProbe(answers={"providers": (0, PROVIDERS.format(key="—"))}))
    assert r.level == doctor.WARN and "Settings" in r.fix


def test_every_check_short_of_ok_carries_a_one_line_fix():
    """Walk each check through a broken machine; whatever it says short of OK comes with one line to act on."""
    broken = FakeProbe(platform="linux", health=None, port_open=True, home_free=GIB, meminfo=1, env={},
                       answers={"MemTotal": (0, str(2 * GIB)), "df": (1, ""), "ps": (0, ""),
                                "host-gateway": (0, "172.17.0.1\n"), "providers": (1, ""), "daemon_is_short": (1, ""), "doctor --json": (1, ""),
                                "com.docker.compose.project": (0, "fake-checker-1|checker\n")})
    for check in doctor.CHECKS[1:]:
        r = check(broken)
        r = r[0] if isinstance(r, list) else r          # `check_rows`: one row saying the console could not be asked
        if check is doctor.check_window:
            assert r is None, "nothing to read: no line, the console's own check says why"
            continue
        assert r.level in (doctor.WARN, doctor.FAIL), (check.__name__, r)
        assert r.fix and "\n" not in r.fix, (check.__name__, r)


def test_a_stopped_vault_is_named_and_not_blamed_on_ollama():
    answers = {"providers": (0, PROVIDERS.format(key="—")), "HTTPS_PROXY": (1, 'service "vault" is not running')}
    r = doctor.check_model(FakeProbe(answers=answers, on_host_ollama=True))
    assert r.level == doctor.FAIL and "the vault could not be asked" in r.detail and "logs --tail 50 vault" in r.fix


def test_a_missing_runner_key_fails_where_the_stack_would_look_healthy():
    r = doctor.check_runner_key(FakeProbe(env={}))
    assert r.level == doctor.FAIL and "no_public_key" not in r.fix and "mint-secrets.sh" in r.fix and "uv" in r.fix
    r = doctor.check_runner_key(FakeProbe(answers={"EXEC_PUBLIC_KEY": (0, "an-older-key\n")}))
    assert r.level == doctor.FAIL and "another key" in r.detail and r.fix.endswith("up -d --wait runner")
    assert doctor.check_runner_key(FakeProbe()).level == doctor.OK


def test_an_endpoint_off_the_proxy_list_is_named_with_the_fix_and_one_on_it_passes():
    listing = PROVIDERS.format(key="—") + (
        "  custom         custom   openai-compat        not needed   https://llm.example.com/v1 (approved)\n"
        "  lan            custom   openai-compat        not needed   http://host.docker.internal:8000/v1 (approved)\n"
        "  openai         cloud    openai-compat        —            https://api.openai.com/v1 (approved)\n")
    r = doctor.check_endpoints(FakeProbe(answers={"providers": (0, listing)}))
    assert r.level == doctor.WARN
    assert "custom https://llm.example.com/v1: " + doctor.proxy_words.sentence("llm.example.com", 443) in r.detail
    assert "lan http://host.docker.internal:8000/v1: " + doctor.proxy_words.sentence("host.docker.internal", 8000) in r.detail
    assert "openai https://api.openai.com/v1: on the vault's proxy list" in r.detail
    assert "ollama-local http://host.docker.internal:11434/v1: on the vault's proxy list" in r.detail
    assert r.fix == doctor.proxy_words.FIX and "Settings → Models" in r.fix and "Allow" in r.fix and "\n" not in r.fix
    assert doctor.check_endpoints(FakeProbe()).level == doctor.OK
    # A HOST THE OWNER ADDED AND APPROVED is on the list the vault copied for its proxy.
    owned = FakeProbe(answers={"providers": (0, listing), "owner-hosts": (0, json.dumps({"hosts": [{"host": "llm.example.com", "port": 443}]}))})
    assert "custom https://llm.example.com/v1: on the vault's proxy list" in doctor.check_endpoints(owned).detail
    other_box = FakeProbe(env={"OPENASSIST_EXEC_PUBLIC_KEY": "pub-key", "OPENASSIST_MACHINE_HOST_IP": "192.0.2.7"})
    assert "ollama-local http://host.docker.internal:11434/v1: on the vault's proxy list" in doctor.check_endpoints(other_box).detail


def test_a_container_whose_service_the_compose_file_no_longer_has_is_named_with_the_fix():
    """An upgrade can leave a removed service's container (`checker`) crash-looping: nothing said so. The fix removes containers, never volumes or images."""
    left = "fake-console-1|console\nfake-checker-1|checker\n"
    probe = FakeProbe(answers={"com.docker.compose.project": (0, left)})
    r = doctor.check_orphans(probe)
    assert r.level == doctor.WARN and "fake-checker-1 (checker)" in r.detail and "console" not in r.detail
    assert r.fix.startswith("docker compose -p fake up -d --remove-orphans") and "-v" not in r.fix.split() and "--rmi" not in r.fix
    assert ["docker", "ps", "-a", "--filter", "label=com.docker.compose.project=fake"] == probe.ran[-1][:5], "only this project's containers"
    assert doctor.check_orphans in doctor.CHECKS


def test_no_orphan_is_ok_a_warning_line_is_no_service_and_an_unread_compose_says_nothing():
    assert doctor.check_orphans(FakeProbe()).level == doctor.OK
    warned = FakeProbe(answers={"config --services": (0, 'time="x" level=warning msg="The \\"X\\" variable is not set."\nconsole\nsmokescreen\nvolume-init-room\n')})
    assert doctor.check_orphans(warned).level == doctor.OK
    assert doctor.check_orphans(FakeProbe(answers={"config --services": (1, "no compose file")})) is None


def test_every_fix_printed_for_a_second_stack_names_it_and_the_default_stacks_are_plain(monkeypatch):
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)
    rows = json.dumps([{"name": "Vault", "state": "fail", "sentence": "is not answering", "fix": "docker compose -p oa2 up -d --wait vault"}])

    def fixes(project) -> list[str]:
        probe, out = FakeProbe(health=None, answers={"ps": (0, ""), "doctor --json": (0, rows)}), io.StringIO()
        probe.project = project
        doctor.run(probe, out=out)
        return [line for line in out.getvalue().splitlines() if "docker compose" in line or "./install.sh" in line]

    assert any("fix: docker compose up -d --wait (or ./install.sh)" in line for line in fixes(None))
    named = fixes("oa2")
    assert any("fix: docker compose -p oa2 up -d --wait (or COMPOSE_PROJECT_NAME=oa2 ./install.sh)" in line for line in named)
    assert all(line.count("docker compose") == line.count("docker compose -p oa2 ") for line in named), named
    assert not any("-p oa2 -p oa2" in line for line in named), "a row the console already named is named once"
    assert fixes("Not A Name") == fixes(None), "a value that is no project name compose could have made is never printed in a command"


def test_the_project_is_composes_own_name_when_none_is_given(monkeypatch):
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)
    assert doctor._project(doctor.Probe()) == "openassist"
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "second")
    assert doctor._project(doctor.Probe()) == "second"
