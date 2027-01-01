"""`install.sh` from a release: the download, its check, the unpack, the pull, and `update` between releases.

A fake release is served from a temp directory (`OPENASSIST_RELEASE_BASE=file://...`) and made by the real `deploy/release_bundle.py`
from the real compose file and scripts; `docker` and `python3` are shims first on PATH, as in test_install_update.py. Nothing needs Docker,
the network, or a free port 8080 (the shim says the console already runs, as it does on a second run)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("release_bundle", REPO / "deploy" / "release_bundle.py")
rb = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("release_bundle", rb)
_spec.loader.exec_module(rb)

OLD_VOLUMES = "state policy audit roomslog memory secrets memwrite anchor fileindex skills documents runner hops proxylist"

DOCKER = r"""#!/bin/sh
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  "info --format {{.ServerVersion}}") echo 29.6.2 ;;
  "info --format {{.MemTotal}}") echo 8589934592 ;;
  "info --format {{.DockerRootDir}}") echo /nonexistent ;;
  "info --format {{.OperatingSystem}}") echo "Docker Desktop" ;;
  "compose version --short") echo v2.32.1 ;;
  "compose ps --status running -q console") echo abc123 ;;
  "compose pull"*) echo "pull COMPOSE_PROGRESS=${COMPOSE_PROGRESS-}" >> "$FAKE_STATE/progress"; [ "${FAKE_PULL_RC:-0}" -eq 0 ] && : > "$FAKE_STATE/pulled"; exit "${FAKE_PULL_RC:-0}" ;;
  "image inspect --format {{.Id}} "*) case "$5" in *:local) echo "${FAKE_LOCAL_ID-sha256:id-${5%:local}}" ;; *) echo "${FAKE_RELEASE_ID-}" ;; esac ;;
  "ps --filter ancestor="*) printf '%s\n' "${FAKE_PS-}" ;;
  "ps -a --filter label="*) ;;
  "compose port console 8080") [ -z "${FAKE_PUBLISHED-}" ] || echo "127.0.0.1:$FAKE_PUBLISHED" ;;
  "compose logs"*|"compose -p "*" logs"*) ;;
  "image inspect"*|"tag "*) ;;
  "run --rm -i --pull never --network none openassist:local python -c"*) [ -f "$FAKE_STATE/pulled" ] || exit 1; cat >/dev/null; echo public-half ;;
  "run --rm --pull never --network none --add-host"*) echo 192.168.65.254 ;;
  "compose config --volumes") printf '%s\n' $FAKE_VOLUMES ;;
  "compose exec -T console python -m core.cli update busy") echo 0 ;;
  "compose run --rm --no-deps -T console python -m core.cli update copy") echo "$FAKE_DIGEST" ;;
  "compose run --rm --no-deps -T console python -m core.cli update restore"*) echo 1 ;;
  "compose up"*)
    echo "up COMPOSE_PROGRESS=${COMPOSE_PROGRESS-}" >> "$FAKE_STATE/progress"
    rcs=$(cat "$FAKE_STATE/up" 2>/dev/null || echo 0); first=${rcs%% *}; rest=${rcs#"$first"}; echo "${rest# }" > "$FAKE_STATE/up"
    exit "${first:-0}" ;;
  "compose stop"*|"ps -a"*) ;;
  *) echo "fake docker: unexpected $*" >&2; exit 99 ;;
esac
"""
PYTHON3 = '#!/bin/sh\necho "python3 $*" >> "$FAKE_LOG"\n'
SLEEP = '#!/bin/sh\necho "sleep $*" >> "$FAKE_LOG"\n'


def _digests(version: str) -> dict[str, str]:
    return {name: "sha256:" + hashlib.sha256(f"{version}/{name}".encode()).hexdigest() for name in rb.built_images((REPO / "docker-compose.yml").read_text("utf-8"))}


def _changelog(versions) -> str:
    return "# Changelog\n\n## [Unreleased]\n\n" + "".join(f"## [{v}] - 2026-01-02\n\n### Added\n- Release {v}.\n\n" for v in versions)


def _publish(tmp_path: Path, *versions: str, latest: str | None = None, extra: dict[str, dict[str, bytes]] | None = None) -> str:
    """Releases `versions` into tmp/releases as GitHub lays them out; `latest` (the last by default) is also at latest/download.
    `extra` maps a version to files its bundle holds besides the runtime ones. Returns the base URL."""
    tree = tmp_path / "tree"
    for relative in ("docker-compose.yml", "install.sh", *rb.RUNTIME_FILES):
        (tree / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / relative, tree / relative)
    (tree / "CHANGELOG.md").write_text(_changelog(versions), encoding="utf-8")
    base = tmp_path / "releases"
    for version in versions:
        out = base / "download" / f"v{version}"
        rb.build_release(tree, version, rb.REGISTRY, _digests(version), out)
        if extra and version in extra:
            _repack(out, version, extra[version])
    shutil.copytree(base / "download" / f"v{latest or versions[-1]}", base / "latest" / "download")
    return f"file://{base}"


def _repack(out: Path, version: str, files: dict[str, bytes]) -> None:
    name = f"openassist-{version}.tar.gz"
    with tarfile.open(out / name, "r:gz") as tar:
        held = {m.name.split("/", 1)[1]: (tar.extractfile(m).read(), m.mode) for m in tar.getmembers() if m.isfile()}
    held.update({path: (data, 0o644) for path, data in files.items()})
    (out / name).write_bytes(rb.make_tarball(f"openassist-{version}", held))
    (out / "SHA256SUMS").write_bytes(rb.sha256sums({"install.sh": (out / "install.sh").read_bytes(), name: (out / name).read_bytes()}).encode())


class Box:
    """One fake machine: shims on PATH, a HOME, a log of what they were asked, and a place for the install."""

    def __init__(self, tmp_path: Path, base: str) -> None:
        self.root = tmp_path
        self.home, self.state, self.tmp, self.dir = tmp_path / "home", tmp_path / "state", tmp_path / "tmp", tmp_path / "home" / "openassist"
        self.log = tmp_path / "log"
        fakes = tmp_path / "bin"
        for folder in (fakes, self.home, self.state, self.tmp):
            folder.mkdir(exist_ok=True)
        for name, body in {"docker": DOCKER, "python3": PYTHON3, "sleep": SLEEP}.items():
            (fakes / name).write_text(body, encoding="utf-8")
            (fakes / name).chmod(0o755)
        self.log.write_text("", encoding="utf-8")
        (self.state / "up").write_text("0", encoding="utf-8")
        self.env = {"PATH": f"{fakes}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(self.home), "TMPDIR": str(self.tmp), "FAKE_LOG": str(self.log),
                    "FAKE_STATE": str(self.state), "FAKE_DIGEST": "c" * 64, "FAKE_VOLUMES": OLD_VOLUMES, "OPENASSIST_RELEASE_BASE": base,
                    "OPENASSIST_DIR": str(self.dir)}

    def run(self, script: Path | str, *args: str, piped: bool = False, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        merged = {**self.env, **env}
        if piped:   # `curl ... | bash`: the script arrives on stdin, so BASH_SOURCE names no file
            return subprocess.run(["bash", "-s", "--", *args], input=Path(script).read_text(encoding="utf-8"), cwd=cwd or self.root,
                                  capture_output=True, text=True, check=False, env=merged)
        return subprocess.run(["bash", str(script), *args], cwd=cwd or self.root, capture_output=True, text=True, check=False, env=merged)

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def version(self) -> str:
        return (self.dir / "VERSION").read_text(encoding="utf-8").strip()


def _asset(tmp_path: Path, version: str, name: str = "install.sh") -> Path:
    return tmp_path / "releases" / "download" / f"v{version}" / name


def _at(log: list[str], start: str, after: int = 0) -> int:
    return next(i for i, line in enumerate(log) if i >= after and line.startswith(start))


# ------------------------------------------------------------------------------------------------ first install
def test_curl_to_bash_downloads_checks_unpacks_pulls_and_starts_the_release(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    done = box.run(_asset(tmp_path, "0.2.0"), piped=True)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "installing release 0.2.0" in done.stderr and "openassist-0.2.0.tar.gz matches SHA256SUMS" in done.stderr
    assert box.version() == "0.2.0" and (box.dir / "docker-compose.yml").is_file() and not (box.dir / ".git").exists()
    assert (box.dir / "deploy" / "mint-secrets.sh").is_file() and (box.dir / ".release-files").is_file()
    compose = (box.dir / "docker-compose.yml").read_text(encoding="utf-8")
    assert f"openassist@{_digests('0.2.0')['openassist']}" in compose and "build:" not in compose.replace("# ", "")
    log = box.calls()
    pulled = _at(log, "docker compose pull console sentinel smokescreen")
    tags = [i for i, line in enumerate(log) if line.startswith("docker tag ghcr.io/selfhosted-agents/")]
    assert len(tags) == 3 and all(line.endswith(":local") for line in log if line.startswith("docker tag ")) and min(tags) > pulled
    assert pulled < _at(log, "docker compose up -d --remove-orphans --wait --wait-timeout 600")
    # THIS RUN'S OUTPUT IS PIPED (no terminal): compose is asked for no progress, one line per layer being thousands in a log.
    assert log[pulled].endswith(" --quiet"), log[pulled]
    assert (box.state / "progress").read_text(encoding="utf-8").splitlines() == ["pull COMPOSE_PROGRESS=", "up COMPOSE_PROGRESS=quiet"]
    assert not any(line.startswith("docker compose build") for line in log), "a release builds nothing"
    assert any(line.startswith("python3 deploy/doctor.py") for line in log)
    assert "release 0.2.0" in done.stdout and "./install.sh update" in done.stdout


def test_the_first_key_derivation_waits_for_the_pull_and_the_second_succeeds(tmp_path):
    """No uv and no image yet (a release's directory has no project for uv): the first mint is told so, the pull makes the image, the second mint writes the key."""
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    done = box.run(_asset(tmp_path, "0.2.0"), piped=True)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "the image derives the runner's key, once its images are ready" in done.stdout and "no uv here" not in done.stdout
    env = (box.dir / ".env").read_text(encoding="utf-8")
    assert f"OPENASSIST_HOME={box.home}/.openassist" in env and "OPENASSIST_EXEC_PUBLIC_KEY=public-half" in env
    assert sorted(p.name for p in (box.home / ".openassist" / "env").iterdir()) == ["agent.env", "console.env", "sentinel.env", "vault.env"]


def test_a_script_in_a_file_does_the_same_and_a_second_run_downloads_nothing(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    script = tmp_path / "somewhere" / "install.sh"
    script.parent.mkdir()
    shutil.copy(_asset(tmp_path, "0.2.0"), script)
    first = box.run(script)
    assert first.returncode == 0, first.stdout + first.stderr
    again = box.run(script, OPENASSIST_RELEASE_BASE=f"file://{tmp_path}/nowhere")
    assert again.returncode == 0, again.stdout + again.stderr
    assert "installing release" not in again.stderr and box.version() == "0.2.0"
    assert not list(box.tmp.iterdir()), "no download folder is left behind"


def test_the_default_directory_is_openassist_in_the_home_folder_whatever_the_working_directory(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    env = {k: v for k, v in box.env.items() if k != "OPENASSIST_DIR"}
    done = subprocess.run(["bash", "-s"], input=_asset(tmp_path, "0.2.0").read_text(encoding="utf-8"), cwd=elsewhere, capture_output=True,
                          text=True, check=False, env=env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (box.home / "openassist" / "VERSION").is_file() and not (elsewhere / "openassist").exists()


def test_the_repositorys_copy_installs_a_release_only_when_told_which(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.1.0", "0.2.0"))
    copy = tmp_path / "copy" / "install.sh"
    copy.parent.mkdir()
    shutil.copy(REPO / "install.sh", copy)
    plain = box.run(copy)
    assert plain.returncode == 1 and "not inside an OpenAssist checkout" in plain.stderr
    assert "releases/latest/download/install.sh | bash" in plain.stderr and "OPENASSIST_REPO_URL" in plain.stderr
    assert not box.dir.exists()
    named = box.run(copy, OPENASSIST_VERSION="v0.1.0")
    assert named.returncode == 0, named.stdout + named.stderr
    assert box.version() == "0.1.0", "OPENASSIST_VERSION names the release, with or without a v"


def test_a_baked_script_installs_another_release_when_told_to(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.1.0", "0.2.0"))
    done = box.run(_asset(tmp_path, "0.2.0"), OPENASSIST_VERSION="0.1.0")
    assert done.returncode == 0, done.stdout + done.stderr
    assert box.version() == "0.1.0"


def test_a_directory_running_another_release_is_told_so_and_left_alone(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.1.0", "0.2.0"))
    assert box.run(_asset(tmp_path, "0.1.0")).returncode == 0
    done = box.run(_asset(tmp_path, "0.2.0"))
    assert done.returncode == 0, done.stdout + done.stderr
    assert "this directory runs release 0.1.0, not 0.2.0" in done.stderr and box.version() == "0.1.0"


# ------------------------------------------------------------------------------------------------- refusals
def _refused(tmp_path: Path, box: Box, done: subprocess.CompletedProcess, message: str) -> None:
    assert done.returncode == 1, done.stdout + done.stderr
    assert message in done.stderr, done.stderr
    assert not box.dir.exists(), "nothing is unpacked into the install directory"
    assert not [p for p in box.home.iterdir() if p.name.startswith("openassist")], "no half-made directory beside it"
    assert not list(box.tmp.iterdir()), "the download folder is removed"
    assert not any(line.startswith(("docker compose pull", "docker compose up")) for line in box.calls())


def test_a_download_that_does_not_match_its_checksum_is_not_unpacked(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    bundle = _asset(tmp_path, "0.2.0", "openassist-0.2.0.tar.gz")
    bundle.write_bytes(bundle.read_bytes() + b"x")
    _refused(tmp_path, box, box.run(_asset(tmp_path, "0.2.0")), "openassist-0.2.0.tar.gz does not match SHA256SUMS")


def test_a_bundle_the_checksums_do_not_list_is_refused(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    _asset(tmp_path, "0.2.0", "SHA256SUMS").write_text(f"{'0' * 64}  something-else.tar.gz\n", encoding="utf-8")
    _refused(tmp_path, box, box.run(_asset(tmp_path, "0.2.0")), "SHA256SUMS does not list openassist-0.2.0.tar.gz")


def test_a_release_that_is_not_there_says_so(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    _refused(tmp_path, box, box.run(_asset(tmp_path, "0.2.0"), OPENASSIST_VERSION="9.9.9"), "could not download")


@pytest.mark.parametrize("version", ["latest", "1.0", "v1.0.0-beta.1", "01.2.3", "1.2.3; rm -rf x"])
def test_a_version_that_is_not_semver_is_refused_before_anything_is_fetched(tmp_path, version):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    _refused(tmp_path, box, box.run(_asset(tmp_path, "0.2.0"), OPENASSIST_VERSION=version), "is not a release version")


def _forge(tmp_path: Path, member: str, kind: bytes = tarfile.REGTYPE, target: str = "") -> None:
    """A bundle whose checksum is right and whose one member is `member`: the check passes, the unpack must still refuse."""
    out = tmp_path / "releases" / "download" / "v0.2.0"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo(member)
        info.type, info.linkname = kind, target
        info.size = 4 if kind == tarfile.REGTYPE else 0
        tar.addfile(info, io.BytesIO(b"evil") if kind == tarfile.REGTYPE else None)
    (out / "openassist-0.2.0.tar.gz").write_bytes(buffer.getvalue())
    (out / "SHA256SUMS").write_text(f"{hashlib.sha256(buffer.getvalue()).hexdigest()}  openassist-0.2.0.tar.gz\n", encoding="utf-8")


@pytest.mark.parametrize("member, message", [("openassist-0.2.0/../../evil.txt", "climbs out"), ("evil.txt", "outside openassist-0.2.0/"),
                                              ("/tmp/evil.txt", "outside openassist-0.2.0/")])
def test_a_bundle_with_a_member_outside_its_directory_is_refused_unread(tmp_path, member, message):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    _forge(tmp_path, member)
    _refused(tmp_path, box, box.run(_asset(tmp_path, "0.2.0")), message)
    assert not (tmp_path / "evil.txt").exists() and not (box.home / "evil.txt").exists()


@pytest.mark.parametrize("kind, target", [(tarfile.SYMTYPE, "/etc/hosts"), (tarfile.LNKTYPE, "openassist-0.2.0/VERSION"),
                                          (tarfile.FIFOTYPE, "")])
def test_a_bundle_with_a_link_or_a_special_member_is_refused_unread(tmp_path, kind, target):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    _forge(tmp_path, "openassist-0.2.0/.env", kind, target)
    _refused(tmp_path, box, box.run(_asset(tmp_path, "0.2.0")), "holds a link or a special file")
    assert not box.dir.exists()


def test_a_bundle_with_a_line_break_in_a_name_is_refused_before_its_list_is_written(tmp_path):
    # Read one name a line, "x<newline>openassist-0.2.0/y" would pass the member check as two names inside the bundle.
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    _repack(tmp_path / "releases" / "download" / "v0.2.0", "0.2.0", {"x\nopenassist-0.2.0/y": b"evil"})
    done = box.run(_asset(tmp_path, "0.2.0"))
    assert done.returncode == 1 and "has a line break" in done.stderr, done.stderr
    assert not box.dir.exists() and not any(line.startswith("docker compose up") for line in box.calls())


def test_a_bundle_that_is_another_versions_is_refused(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.1.0", "0.2.0"))
    out = tmp_path / "releases" / "download" / "v0.2.0"
    shutil.copy(tmp_path / "releases" / "download" / "v0.1.0" / "openassist-0.1.0.tar.gz", out / "openassist-0.2.0.tar.gz")
    (out / "SHA256SUMS").write_text(f"{hashlib.sha256((out / 'openassist-0.2.0.tar.gz').read_bytes()).hexdigest()}  openassist-0.2.0.tar.gz\n", encoding="utf-8")
    _refused(tmp_path, box, box.run(_asset(tmp_path, "0.2.0")), "outside openassist-0.2.0/")


def test_a_directory_in_the_way_is_not_touched(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    box.dir.mkdir()
    (box.dir / "mine.txt").write_text("keep", encoding="utf-8")
    done = box.run(_asset(tmp_path, "0.2.0"))
    assert done.returncode == 1 and "is not an OpenAssist checkout" in done.stderr
    assert (box.dir / "mine.txt").read_text(encoding="utf-8") == "keep" and not (box.dir / "VERSION").exists()


def test_images_that_cannot_be_pulled_stop_the_install_before_anything_starts(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    done = box.run(_asset(tmp_path, "0.2.0"), FAKE_PULL_RC="1")
    assert done.returncode == 1 and "the images could not be pulled" in done.stderr and "no login is needed" in done.stderr
    assert not any(line.startswith(("docker compose up", "docker tag")) for line in box.calls())



def test_a_credential_helper_docker_cannot_find_stops_the_install_before_any_pull(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    (box.home / ".docker").mkdir(parents=True, exist_ok=True)
    (box.home / ".docker" / "config.json").write_text('{"credsStore": "desktop"}\n', encoding="utf-8")
    done = box.run(_asset(tmp_path, "0.2.0"))
    assert done.returncode == 1 and "docker-credential-desktop, which is not on PATH" in done.stderr
    assert not any(line.startswith(("docker compose pull", "docker compose build", "docker compose up")) for line in box.calls())

# ------------------------------------------------------------------------------------------------- update
def _installed(tmp_path: Path, versions=("0.1.0", "0.2.0"), at="0.1.0", latest=None, **publish) -> Box:
    box = Box(tmp_path, _publish(tmp_path, *versions, latest=latest, **publish))
    assert box.run(_asset(tmp_path, at)).returncode == 0
    box.log.write_text("", encoding="utf-8")
    return box


def test_update_moves_a_release_install_to_the_newest_release_in_the_specs_order(tmp_path):
    box = _installed(tmp_path)
    (box.dir / ".env").write_text((box.dir / ".env").read_text(encoding="utf-8") + "MINE=1\n", encoding="utf-8")
    (box.dir / "notes.txt").write_text("not a release file", encoding="utf-8")
    inode = (box.dir / "install.sh").stat().st_ino
    done = box.run(box.dir / "install.sh", "update", cwd=box.dir)
    assert done.returncode == 0, done.stdout + done.stderr
    assert box.version() == "0.2.0" and "updated 0.1.0 -> 0.2.0" in done.stdout
    assert f"openassist@{_digests('0.2.0')['openassist']}" in (box.dir / "docker-compose.yml").read_text(encoding="utf-8")
    assert 'RELEASE_VERSION="0.2.0"' in (box.dir / "install.sh").read_text(encoding="utf-8")
    assert (box.dir / "install.sh").stat().st_ino != inode, "the script that ran was replaced by rename, never written in place"
    assert "MINE=1" in (box.dir / ".env").read_text(encoding="utf-8") and (box.dir / "notes.txt").is_file()
    assert (box.dir / ".release-previous" / "VERSION").read_text(encoding="utf-8").strip() == "0.1.0"
    assert (box.dir / ".release-previous-images").read_text(encoding="utf-8").splitlines() == [
        f"{name} sha256:id-{name}" for name in ("openassist", "openassist-gateway", "openassist-smokescreen")], "the rollback's images, by id, beside .release-previous"
    assert not any(":previous" in line for line in box.calls()), "no engine-wide :previous tag is made"
    assert "docker tag sha256:id-openassist openassist:rollback-openassist" in box.calls(), "each is also held by a tag of this project, which a prune leaves alone"
    assert not (box.dir / ".release-next").exists()
    log = box.calls()
    order = [_at(log, step) for step in (
        "docker image inspect --format {{.Id}} openassist:local", "docker compose pull console sentinel smokescreen", "docker tag ghcr.io/selfhosted-agents/openassist@",
        "docker compose exec -T console python -m core.cli update busy", "docker compose stop agent", "docker compose stop",
        "docker compose run --rm --no-deps -T console python -m core.cli update copy", "docker compose up -d")]
    assert order == sorted(order), log
    assert not any(line.startswith(("docker compose build", "git")) for line in log)


def test_update_with_nothing_newer_changes_nothing(tmp_path):
    box = _installed(tmp_path, at="0.2.0")
    done = box.run(box.dir / "install.sh", "update", cwd=box.dir)
    assert done.returncode == 0 and "already at the newest release" in done.stdout
    assert not any(line.startswith(("docker compose pull", "docker compose stop", "docker compose up")) for line in box.calls())
    assert not (box.dir / ".release-previous").exists() and not (box.dir / ".release-previous-images").exists()
    assert not any(line.startswith(("docker tag", "docker image inspect")) for line in box.calls()), "a no-op update touches no image name"


def test_a_no_op_update_leaves_the_last_updates_rollback_target_alone(tmp_path):
    box = _installed(tmp_path, at="0.2.0")
    kept = "openassist sha256:" + "d" * 64 + "\n"
    (box.dir / ".release-previous-images").write_text(kept, encoding="utf-8")
    done = box.run(box.dir / "install.sh", "update", cwd=box.dir)
    assert done.returncode == 0 and "already at the newest release" in done.stdout
    assert (box.dir / ".release-previous-images").read_text(encoding="utf-8") == kept


def test_update_drops_a_file_the_new_release_no_longer_has_and_keeps_every_other(tmp_path):
    box = _installed(tmp_path, extra={"0.1.0": {"deploy/old-only.sh": b"#!/bin/sh\n"}})
    assert (box.dir / "deploy" / "old-only.sh").is_file()
    assert box.run(box.dir / "install.sh", "update", cwd=box.dir).returncode == 0
    assert not (box.dir / "deploy" / "old-only.sh").exists() and (box.dir / "deploy" / "doctor.py").is_file()
    assert (box.dir / ".release-previous" / "deploy" / "old-only.sh").is_file(), "kept for the rollback"


def test_update_never_goes_back_to_an_older_latest_but_goes_where_it_is_told(tmp_path):
    box = _installed(tmp_path, versions=("0.1.0", "0.3.0-rc.1"), at="0.3.0-rc.1", latest="0.1.0")
    done = box.run(box.dir / "install.sh", "update", cwd=box.dir)
    assert done.returncode == 1 and "is older than the one running" in done.stderr and "OPENASSIST_VERSION=X.Y.Z" in done.stderr
    assert box.version() == "0.3.0-rc.1" and not any(line.startswith("docker compose pull") for line in box.calls())
    named = box.run(box.dir / "install.sh", "update", cwd=box.dir, OPENASSIST_VERSION="0.1.0")
    assert named.returncode == 0, named.stdout + named.stderr
    assert box.version() == "0.1.0"


def test_a_release_candidate_is_older_than_its_release_and_newer_than_the_one_before(tmp_path):
    box = _installed(tmp_path, versions=("0.2.0-rc.1", "0.2.0-rc.2", "0.2.0"), at="0.2.0-rc.1", latest="0.2.0")
    assert box.run(box.dir / "install.sh", "update", cwd=box.dir).returncode == 0
    assert box.version() == "0.2.0"


def test_an_unhealthy_new_release_is_rolled_back_files_images_and_database(tmp_path):
    box = _installed(tmp_path)
    (box.state / "up").write_text("1 0", encoding="utf-8")
    done = box.run(box.dir / "install.sh", "update", cwd=box.dir)
    assert done.returncode == 1
    assert "the update failed at: starting the new version" in done.stderr and "Rolled back to 0.1.0" in done.stderr and "its release's files" in done.stderr
    assert box.version() == "0.1.0"
    assert f"openassist@{_digests('0.1.0')['openassist']}" in (box.dir / "docker-compose.yml").read_text(encoding="utf-8")
    assert 'RELEASE_VERSION="0.1.0"' in (box.dir / "install.sh").read_text(encoding="utf-8")
    log = box.calls()
    first_up = _at(log, "docker compose up -d")
    after = log[first_up + 1:]
    steps = ["docker compose stop", "docker tag sha256:id-openassist openassist:local",
             f"docker compose run --rm --no-deps -T console python -m core.cli update restore --sha256 {'c' * 64}", "docker compose up -d"]
    where = [next(i for i, line in enumerate(after) if line.startswith(step)) for step in steps]
    assert where == sorted(where), after
    assert "1 approval(s) spent since were kept spent" in done.stdout


def test_a_failed_pull_changes_nothing_that_runs(tmp_path):
    box = _installed(tmp_path)
    done = box.run(box.dir / "install.sh", "update", cwd=box.dir, FAKE_PULL_RC="1")
    assert done.returncode == 1 and "the pull failed" in done.stderr
    assert box.version() == "0.1.0" and f"openassist@{_digests('0.1.0')['openassist']}" in (box.dir / "docker-compose.yml").read_text(encoding="utf-8")
    assert "docker tag sha256:id-openassist openassist:local" in box.calls()
    assert not any(line.startswith(("docker compose stop", "docker compose up", "docker compose run")) for line in box.calls())


def test_a_new_release_with_a_volume_no_list_names_is_refused_before_anything_stops(tmp_path):
    box = _installed(tmp_path)
    done = box.run(box.dir / "install.sh", "update", cwd=box.dir, FAKE_VOLUMES=f"{OLD_VOLUMES} brandnew")
    assert done.returncode == 1 and "brandnew" in done.stderr and "v0.2.0/openassist-0.2.0.tar.gz" in done.stderr \
        and "&& tar -xzf openassist-0.2.0.tar.gz --strip-components=1 && ./install.sh" in done.stderr \
        and "grep ' openassist-0.2.0.tar.gz$' |" in done.stderr
    command = done.stderr.split("holding your backup passphrase: ")[1].splitlines()[0]
    assert command.startswith("OPENASSIST_PROJECT=openassist ./deploy/backup.sh < passphrase.txt && curl ") and ";" not in command
    assert box.version() == "0.1.0"
    assert not any(line.startswith(("docker compose pull", "docker compose stop")) for line in box.calls())


def test_a_damaged_download_stops_an_update_before_a_file_changes(tmp_path):
    box = _installed(tmp_path)
    bundle = _asset(tmp_path, "0.2.0", "openassist-0.2.0.tar.gz")
    bundle.write_bytes(bundle.read_bytes() + b"x")
    shutil.copy(bundle, tmp_path / "releases" / "latest" / "download" / "openassist-0.2.0.tar.gz")
    before = (box.dir / "docker-compose.yml").read_bytes()
    done = box.run(box.dir / "install.sh", "update", cwd=box.dir)
    assert done.returncode == 1 and "does not match SHA256SUMS" in done.stderr
    assert (box.dir / "docker-compose.yml").read_bytes() == before and box.version() == "0.1.0"
    assert not (box.dir / ".release-next").exists() and not (box.dir / ".release-previous").exists() and not list(box.tmp.iterdir())


def _unchanged(box: Box, done: subprocess.CompletedProcess, before: bytes) -> None:
    assert done.returncode == 1 and "nothing was changed" in done.stderr, done.stderr
    assert (box.dir / "docker-compose.yml").read_bytes() == before and box.version() == "0.1.0"
    assert not (box.dir / ".release-next").exists() and not (box.dir / ".release-previous").exists()
    assert not any(line.startswith(("docker compose pull", "docker compose stop")) for line in box.calls())


@pytest.mark.parametrize("owners", ["docs/brand-new.md", "zz"])
def test_an_update_that_would_write_over_the_owners_own_file_is_refused_before_any_change(tmp_path, owners):
    box = _installed(tmp_path, extra={"0.2.0": {"docs/brand-new.md": b"new\n", "zz/blocked.txt": b"new\n"}})
    (box.dir / owners).parent.mkdir(parents=True, exist_ok=True)
    (box.dir / owners).write_text("the owner's own\n")
    before = (box.dir / "docker-compose.yml").read_bytes()
    done = box.run(box.dir / "install.sh", "update", cwd=box.dir)
    _unchanged(box, done, before)
    assert f"over or through {owners}," in done.stderr and (box.dir / owners).read_text() == "the owner's own\n"


def test_an_update_through_a_linked_folder_is_refused_and_writes_nothing_outside(tmp_path):
    box = _installed(tmp_path)
    outside = tmp_path / "outside-deploy"
    shutil.move(box.dir / "deploy", outside)
    (box.dir / "deploy").symlink_to(outside)
    kept = {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}
    before = (box.dir / "docker-compose.yml").read_bytes()
    done = box.run(box.dir / "install.sh", "update", cwd=box.dir)
    _unchanged(box, done, before)
    assert "through deploy" in done.stderr
    assert {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()} == kept


@pytest.mark.skipif(os.geteuid() == 0, reason="a read-only folder stops nobody running as root")
def test_a_put_that_stops_partway_rolls_back_and_removes_only_what_it_made(tmp_path):
    box = _installed(tmp_path, extra={"0.2.0": {"aaa/brand-new.md": b"new\n"}})
    (box.dir / "notes.txt").write_text("the owner's own\n")
    (box.dir / "deploy").chmod(0o555)  # the put writes aaa/brand-new.md, then cannot write into deploy/
    try:
        done = box.run(box.dir / "install.sh", "update", cwd=box.dir)
    finally:
        (box.dir / "deploy").chmod(0o755)
    assert done.returncode == 1 and "nothing was changed" in done.stderr, done.stderr
    assert not (box.dir / "aaa" / "brand-new.md").exists(), "the file only the failed release had is gone"
    assert (box.dir / "notes.txt").read_text() == "the owner's own\n" and box.version() == "0.1.0"
    assert "aaa/brand-new.md" not in (box.dir / ".release-files").read_text()


def test_update_run_from_a_pipe_updates_the_install_it_finds(tmp_path):
    """`curl .../install.sh | bash -s update`: no file, so the install is found at OPENASSIST_DIR."""
    box = _installed(tmp_path)
    done = box.run(_asset(tmp_path, "0.2.0"), "update", piped=True)
    assert done.returncode == 0, done.stdout + done.stderr
    assert box.version() == "0.2.0"


def test_doctor_runs_the_release_directorys_own_script(tmp_path):
    box = _installed(tmp_path)
    done = box.run(box.dir / "install.sh", "doctor", cwd=box.dir)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "python3 deploy/doctor.py" in box.calls()


# --------------------------------------------------------------------------------------- a second stack, its port and its logs
def test_a_port_named_for_the_install_is_published_kept_and_shown_on_every_run(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    first = box.run(_asset(tmp_path, "0.2.0"), OPENASSIST_PORT="8123")
    assert first.returncode == 0, first.stdout + first.stderr
    assert "port 8123 is this install's console" in first.stdout and "OPENASSIST_PORT=8123 written to .env" in first.stdout
    assert "OpenAssist is running at http://127.0.0.1:8123" in first.stdout
    lines = (box.dir / ".env").read_text(encoding="utf-8").splitlines()
    assert "OPENASSIST_PORT=8123" in lines and any(ln.startswith("OPENASSIST_HOME=") for ln in lines)
    again = box.run(box.dir / "install.sh", cwd=box.dir)     # no variable now: `.env` remembers
    assert again.returncode == 0 and "http://127.0.0.1:8123" in again.stdout
    assert (box.dir / ".env").read_text(encoding="utf-8").count("OPENASSIST_PORT=") == 1
    moved = box.run(box.dir / "install.sh", cwd=box.dir, OPENASSIST_PORT="8124")
    assert "http://127.0.0.1:8124" in moved.stdout and "OPENASSIST_PORT=8124" in (box.dir / ".env").read_text(encoding="utf-8")
    assert "OPENASSIST_PORT=8123" not in (box.dir / ".env").read_text(encoding="utf-8")
    back = box.run(box.dir / "install.sh", cwd=box.dir, OPENASSIST_PORT="8080")
    assert "http://127.0.0.1:8080" in back.stdout and "OPENASSIST_PORT" not in (box.dir / ".env").read_text(encoding="utf-8")


def test_a_value_that_is_no_port_stops_the_install_before_it_changes_anything(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    done = box.run(_asset(tmp_path, "0.2.0"), OPENASSIST_PORT="http")
    assert done.returncode == 1 and "OPENASSIST_PORT=http is not a port number" in done.stderr
    assert not any(line.startswith(("docker compose pull", "docker compose up")) for line in box.calls())


def test_the_closing_box_of_a_second_stack_carries_its_project_name(tmp_path):
    (tmp_path / "second").mkdir()
    box = Box(tmp_path / "second", _publish(tmp_path / "second", "0.2.0"))
    done = box.run(_asset(tmp_path / "second", "0.2.0"), COMPOSE_PROJECT_NAME="oa2", OPENASSIST_PORT="8124")
    assert done.returncode == 0, done.stdout + done.stderr
    for line in ("COMPOSE_PROJECT_NAME=oa2 ./install.sh doctor", "COMPOSE_PROJECT_NAME=oa2 ./install.sh logs [service]",
                 "docker compose -p oa2 down", "COMPOSE_PROJECT_NAME=oa2 ./install.sh update"):
        assert line in done.stdout, done.stdout
    assert "docker compose down" not in done.stdout
    assert "COMPOSE_PROJECT_NAME=oa2\n" in (box.dir / ".env").read_text(encoding="utf-8")


def test_the_closing_box_of_the_default_stack_lists_logs_beside_check_and_stop_with_no_project(tmp_path):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    done = box.run(_asset(tmp_path, "0.2.0"))
    assert done.returncode == 0, done.stdout + done.stderr
    box_text = done.stdout[done.stdout.index("Check it any time:"):]
    assert "Check it any time:  ./install.sh doctor\n" in box_text and "Watch its logs:     ./install.sh logs [service]" in box_text
    assert "Stop it:            docker compose down  " in box_text and "COMPOSE_PROJECT_NAME" not in box_text and " -p " not in box_text
    assert box_text.index("Check it any time") < box_text.index("Watch its logs") < box_text.index("Stop it")
    assert "COMPOSE_PROJECT_NAME" not in (box.dir / ".env").read_text(encoding="utf-8")


def test_logs_follows_the_stack_with_the_last_hundred_lines_and_names_the_project(tmp_path):
    box = _installed(tmp_path)
    plain = box.run(box.dir / "install.sh", "logs", cwd=box.dir)
    assert plain.returncode == 0, plain.stdout + plain.stderr
    assert "docker compose logs -f --tail 100" in box.calls()
    named = box.run(box.dir / "install.sh", "logs", "console", "vault", cwd=box.dir, COMPOSE_PROJECT_NAME="oa2")
    assert named.returncode == 0, named.stdout + named.stderr
    assert "docker compose -p oa2 logs -f --tail 100 console vault" in box.calls()


@pytest.mark.parametrize("local, release, running, project, moved", [
    ("sha256:aaa", "sha256:bbb", "other-console-1 other", "", False),            # another project runs the tag's image, and the release's is another
    ("sha256:aaa", "sha256:bbb", "stray-console-1", "", False),                  # a container no compose project made counts as another's
    ("sha256:aaa", "sha256:bbb", "openassist-console-1 openassist", "oa2", False),   # as a second stack, the default stack's containers are another's
    ("sha256:aaa", "sha256:bbb", "openassist-console-1 openassist", "", True),   # this project's own containers are recreated by the install
    ("sha256:aaa", "sha256:bbb", "", "", True),                                  # nothing runs the tag
    ("sha256:aaa", "sha256:aaa", "other-console-1 other", "", True),             # the tag already is the release's image: moving it changes nothing
    ("", "", "other-console-1 other", "", True),                                 # no such tag yet
])
def test_a_local_tag_another_project_runs_is_not_moved_under_it(tmp_path, local, release, running, project, moved):
    box = Box(tmp_path, _publish(tmp_path, "0.2.0"))
    done = box.run(_asset(tmp_path, "0.2.0"), FAKE_LOCAL_ID=local, FAKE_RELEASE_ID=release, FAKE_PS=running,
                   **({"COMPOSE_PROJECT_NAME": project} if project else {}))
    assert done.returncode == 0, done.stdout + done.stderr
    tagged = [line for line in box.calls() if line.startswith("docker tag ghcr.io/selfhosted-agents/")]
    assert len(tagged) == (3 if moved else 0), tagged
    assert ("another project" in done.stderr) == (not moved)
    if not moved:
        assert "so the tag was not moved" in done.stderr and "stop it, then run this again" in done.stderr
