"""`deploy/release_bundle.py`: the release's compose file, its bundle and the rules the release pipeline shares.

No Docker and no network: the compose file is read as text and as YAML, the bundle is built into a temp directory and opened."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "deploy" / "release_bundle.py"
_spec = importlib.util.spec_from_file_location("release_bundle", SCRIPT)
rb = importlib.util.module_from_spec(_spec)
sys.modules["release_bundle"] = rb
_spec.loader.exec_module(rb)

COMPOSE = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
BUILT = {"openassist": "deploy/openassist.Dockerfile", "openassist-gateway": "deploy/gateway.Dockerfile",
         "openassist-smokescreen": "deploy/smokescreen.Dockerfile"}
DIGESTS = {name: "sha256:" + hashlib.sha256(name.encode()).hexdigest() for name in BUILT}

CHANGELOG = """# Changelog

Intro.

## [Unreleased]

### Added
- Something not yet released.

## [0.2.0] - 2026-02-03

### Changed
- A config key moved: rename `a` to `b`.

## [0.1.0] - 2026-01-02

### Added
- The first.

[Unreleased]: https://example.com/compare/v0.2.0...HEAD
[0.2.0]: https://example.com/compare/v0.1.0...v0.2.0
"""


def _make_repo(tmp_path: Path, changelog: str = CHANGELOG) -> Path:
    """A tree holding what `build_release` reads: the real compose file, install.sh and runtime files, and a chosen CHANGELOG.md."""
    root = tmp_path / "tree"
    for relative in ("docker-compose.yml", "install.sh", *rb.RUNTIME_FILES):
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / relative, root / relative)
    (root / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
    return root


# ------------------------------------------------------------------------------------------ versions and tags
@pytest.mark.parametrize("text", ["0.1.0", "1.2.3", "10.20.30", "0.1.0-rc.1", "1.0.0-rc.12"])
def test_a_semver_release_or_release_candidate_parses(text):
    assert rb.parse_version(text)[:3] == tuple(int(n) for n in text.split("-")[0].split("."))


@pytest.mark.parametrize("text", ["v0.1.0", "1.0", "01.0.0", "1.0.0-beta.1", "1.0.0-rc.0", "1.0.0-rc", "1.0.0+build.5", "1.0.0-rc.01", "", "latest"])
def test_anything_else_is_refused(text):
    with pytest.raises(rb.ReleaseError):
        rb.parse_version(text)


def test_precedence_is_semver_order_with_a_candidate_before_its_release():
    order = ["0.1.0-rc.1", "0.1.0-rc.2", "0.1.0-rc.10", "0.1.0", "0.1.1", "0.2.0-rc.1", "0.2.0", "0.10.0", "1.0.0"]
    assert sorted(reversed(order), key=rb.precedence) == order


def test_a_release_gets_its_version_its_minor_line_and_latest():
    assert rb.image_tags("0.2.1", "ghcr.io/acme", "openassist") == [
        "ghcr.io/acme/openassist:0.2.1", "ghcr.io/acme/openassist:0.2", "ghcr.io/acme/openassist:latest"]


def test_an_older_release_that_runs_late_leaves_the_shared_names_where_a_newer_one_put_them():
    known = ("v0.2.0", "v0.2.2", "v0.3.0", "v0.4.0-rc.1")
    assert rb.image_tags("0.2.1", "r", "i", known) == ["r/i:0.2.1"]
    assert rb.image_tags("0.2.3", "r", "i", known) == ["r/i:0.2.3", "r/i:0.2"], "a patch to an older line moves its X.Y only"
    assert rb.image_tags("0.3.1", "r", "i", known) == ["r/i:0.3.1", "r/i:0.3", "r/i:latest"], "a pre-release above does not hold latest back"
    assert rb.is_newest_release("0.3.1", known) and not rb.is_newest_release("0.2.9", known)
    assert not rb.is_newest_release("0.5.0-rc.1", known)


def test_a_pre_release_never_gets_latest():
    tags = rb.image_tags("0.3.0-rc.2", "ghcr.io/acme", "openassist")
    assert tags == ["ghcr.io/acme/openassist:0.3.0-rc.2"], "a pre-release moves neither shared name"
    assert not any(tag.endswith(":latest") for tag in tags)


# -------------------------------------------------------------------------------------------------- changelog
def test_a_section_is_its_body_up_to_the_next_heading_or_the_link_definitions():
    assert rb.changelog_section(CHANGELOG, "0.2.0") == "### Changed\n- A config key moved: rename `a` to `b`."
    assert rb.changelog_section(CHANGELOG, "0.1.0").endswith("- The first.")      # the last section stops at the links
    assert "[Unreleased]:" not in rb.changelog_section(CHANGELOG, "0.1.0")
    assert rb.changelog_section(CHANGELOG, "0.3.0") is None


def test_the_notes_are_that_versions_section_and_a_missing_or_empty_one_is_refused():
    assert rb.release_notes(CHANGELOG, "0.2.0") == "### Changed\n- A config key moved: rename `a` to `b`.\n"
    assert "Something not yet released" in rb.release_notes(CHANGELOG, "0.3.0", unreleased=True)
    with pytest.raises(rb.ReleaseError, match="no `## \\[0.3.0\\]` section"):
        rb.release_notes(CHANGELOG, "0.3.0")
    with pytest.raises(rb.ReleaseError, match="empty"):
        rb.release_notes("## [0.3.0] - 2026-03-01\n\n## [0.2.0] - 2026-02-03\n- x\n", "0.3.0")


def test_a_candidate_without_its_own_section_takes_unreleased_and_one_with_a_section_takes_that():
    assert "Something not yet released" in rb.release_notes(CHANGELOG, "0.3.0-rc.1")
    with_own = CHANGELOG.replace("## [0.2.0] - 2026-02-03", "## [0.3.0-rc.1] - 2026-02-10\n- The candidate.\n\n## [0.2.0] - 2026-02-03")
    assert rb.release_notes(with_own, "0.3.0-rc.1") == "- The candidate.\n"
    with pytest.raises(rb.ReleaseError, match="Unreleased.*empty"):
        rb.release_notes("## [Unreleased]\n\n## [0.2.0] - 2026-02-03\n- x\n", "0.3.0-rc.1")


def test_a_heading_with_a_different_version_is_not_taken_for_this_one():
    text = "## [0.10.0] - 2026-03-01\n- ten\n\n## [0.1.0] - 2026-01-01\n- one\n"
    assert rb.changelog_section(text, "0.1.0") == "- one"


# --------------------------------------------------------------------------------------------- the images
def test_the_built_images_are_the_three_dockerfiles_the_compose_file_builds():
    assert rb.built_images(COMPOSE) == BUILT
    services = yaml.safe_load(COMPOSE)["services"]
    truth = {svc["image"].removesuffix(":local"): svc["build"]["dockerfile"] for svc in services.values() if "build" in svc}
    assert truth == BUILT, "the script reads the compose file as text: it must agree with a real parse"
    for dockerfile in BUILT.values():
        assert (REPO / dockerfile).is_file()


def test_one_image_built_two_ways_is_refused():
    text = ("services:\n  a:\n    build:\n      context: .\n      dockerfile: one.Dockerfile\n    image: x:local\n"
            "  b:\n    build:\n      context: .\n      dockerfile: two.Dockerfile\n    image: x:local\n")
    with pytest.raises(rb.ReleaseError, match="built from"):
        rb.built_images(text)


def test_a_service_that_builds_with_no_image_name_is_refused():
    with pytest.raises(rb.ReleaseError, match="names no `image"):
        rb.built_images("services:\n  a:\n    build:\n      context: .\n      dockerfile: one.Dockerfile\n")


# -------------------------------------------------------------------------------------- the release compose
def _release(version="0.2.0") -> str:
    return rb.release_compose(COMPOSE, rb.REGISTRY, DIGESTS, version)


def test_no_service_builds_and_every_built_one_runs_its_image_by_digest():
    release, source = yaml.safe_load(_release()), yaml.safe_load(COMPOSE)
    assert set(release["services"]) == set(source["services"])
    for name, service in source["services"].items():
        new = release["services"][name]
        assert "build" not in new
        if "build" in service:
            image = service["image"].removesuffix(":local")
            assert new["image"] == f"ghcr.io/selfhosted-agents/{image}@{DIGESTS[image]}"


def test_everything_but_build_and_image_is_the_source_files_own():
    """Same services, networks, volumes, configs and every other key: the release changes how an image is named, not what runs."""
    release, source = yaml.safe_load(_release()), yaml.safe_load(COMPOSE)
    assert {k: v for k, v in release.items() if k != "services"} == {k: v for k, v in source.items() if k != "services"}
    for name, service in source["services"].items():
        assert {k: v for k, v in release["services"][name].items() if k != "image"} == {k: v for k, v in service.items() if k not in ("build", "image")}


def test_the_comments_and_the_rest_of_the_file_survive():
    text = _release()
    assert text.count("\n") > 1000 and "THE FOUR PROCESSES" in text and "logging: *logging" in text
    code = re.sub(r"#.*", "", text)        # a comment may still say `openassist:local`: the file is not run from it
    assert not re.search(r"^\s+(build|dockerfile):", code, re.M) and not re.search(r":local\b", code)
    assert text.startswith("# OpenAssist 0.2.0: the release's compose file, GENERATED by deploy/release_bundle.py")
    assert "STAMPED" not in text, "a comment inside a removed build block goes with it"


def test_the_digests_must_be_exactly_the_built_images_and_well_formed():
    with pytest.raises(rb.ReleaseError, match="digests for"):
        rb.release_compose(COMPOSE, rb.REGISTRY, {"openassist": DIGESTS["openassist"]}, "0.2.0")
    with pytest.raises(rb.ReleaseError, match="digests for"):
        rb.release_compose(COMPOSE, rb.REGISTRY, {**DIGESTS, "extra": DIGESTS["openassist"]}, "0.2.0")
    for bad in ("sha256:abc", "latest", "sha256:" + "G" * 64, DIGESTS["openassist"].upper()):
        with pytest.raises(rb.ReleaseError, match="not sha256"):
            rb.release_compose(COMPOSE, rb.REGISTRY, {**DIGESTS, "openassist": bad}, "0.2.0")


def test_a_local_image_no_build_makes_is_refused():
    stray = COMPOSE + "\n  stray:\n    image: nothing:local\n"
    with pytest.raises(rb.ReleaseError, match="no build in the compose file makes"):
        rb.release_compose(stray, rb.REGISTRY, DIGESTS, "0.2.0")


# ---------------------------------------------------------------------------------------------- the bundle
def _bundle(tmp_path: Path, version="0.2.0", **kwargs):
    root = _make_repo(tmp_path)
    out = tmp_path / "out"
    assets = rb.build_release(root, version, rb.REGISTRY, DIGESTS, out, **kwargs)
    return root, out, assets


def _members(tarball: bytes) -> dict[str, tarfile.TarInfo]:
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
        return {m.name: m for m in tar.getmembers()}


def test_the_release_is_install_sh_the_bundle_and_their_checksums(tmp_path):
    _, out, assets = _bundle(tmp_path)
    assert sorted(path.name for path in out.iterdir()) == ["RELEASE_NOTES.md", "SHA256SUMS", "install.sh", "openassist-0.2.0.tar.gz"]
    assert set(assets) == {"SHA256SUMS", "install.sh", "openassist-0.2.0.tar.gz"}
    sums = (out / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert sums == [f"{hashlib.sha256((out / n).read_bytes()).hexdigest()}  {n}" for n in ("install.sh", "openassist-0.2.0.tar.gz")]
    assert (out / "RELEASE_NOTES.md").read_text(encoding="utf-8") == rb.release_notes(CHANGELOG, "0.2.0")


def test_the_bundle_holds_exactly_the_runtime_files_inside_one_directory(tmp_path):
    _, out, _ = _bundle(tmp_path)
    members = _members((out / "openassist-0.2.0.tar.gz").read_bytes())
    files = {name.split("/", 1)[1] for name, m in members.items() if m.isfile()}
    assert files == {"docker-compose.yml", "install.sh", "VERSION", *rb.RUNTIME_FILES}
    assert all(name == "openassist-0.2.0" or name.startswith("openassist-0.2.0/") for name in members)
    assert not any(".." in name or name.startswith("/") for name in members)
    assert all(m.uid == 0 and m.gid == 0 and m.mtime == 0 and m.uname == "" for m in members.values())


def test_the_bundles_compose_file_is_the_release_compose_and_its_install_script_is_the_asset(tmp_path):
    _, out, _ = _bundle(tmp_path)
    tarball = (out / "openassist-0.2.0.tar.gz").read_bytes()
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
        compose = tar.extractfile("openassist-0.2.0/docker-compose.yml").read().decode("utf-8")
        install = tar.extractfile("openassist-0.2.0/install.sh").read()
        version = tar.extractfile("openassist-0.2.0/VERSION").read()
    assert compose == _release("0.2.0") and install == (out / "install.sh").read_bytes() and version == b"0.2.0\n"
    assert 'RELEASE_VERSION="0.2.0"' in install.decode("utf-8")


def test_scripts_are_executable_and_data_is_not(tmp_path):
    _, out, _ = _bundle(tmp_path)
    modes = {n.split("/", 1)[1]: m.mode for n, m in _members((out / "openassist-0.2.0.tar.gz").read_bytes()).items() if m.isfile()}
    assert modes["install.sh"] == 0o755 and modes["deploy/mint-secrets.sh"] == 0o755 and modes["deploy/keep-logs.sh"] == 0o755
    assert modes["deploy/reset.sh"] == 0o755
    assert modes["docker-compose.yml"] == 0o644 and modes["deploy/uids.table"] == 0o644 and modes["VERSION"] == 0o644


def test_a_second_build_of_the_same_commit_is_byte_for_byte_the_same(tmp_path):
    root = _make_repo(tmp_path)
    first = rb.build_release(root, "0.2.0", rb.REGISTRY, DIGESTS, tmp_path / "one")
    second = rb.build_release(root, "0.2.0", rb.REGISTRY, DIGESTS, tmp_path / "two")
    assert first == second and (tmp_path / "one" / "SHA256SUMS").read_bytes() == (tmp_path / "two" / "SHA256SUMS").read_bytes()


def test_a_dry_run_takes_its_notes_from_unreleased(tmp_path):
    _, out, _ = _bundle(tmp_path, version="0.3.0-rc.1", unreleased=True)
    assert "Something not yet released" in (out / "RELEASE_NOTES.md").read_text(encoding="utf-8")
    assert (out / "openassist-0.3.0-rc.1.tar.gz").is_file()


def test_a_rehearsal_builds_even_when_unreleased_is_empty_and_a_release_does_not(tmp_path):
    """`[Unreleased]` is empty right after a release is prepared: the weekly's upgrade test and a release rehearsal still build."""
    root = _make_repo(tmp_path)
    (root / "CHANGELOG.md").write_text("## [Unreleased]\n\n## [0.2.0] - 2026-02-03\n- x\n", encoding="utf-8")
    rb.build_release(root, "0.0.0-rc.1", rb.REGISTRY, DIGESTS, tmp_path / "rehearsal", unreleased=True)
    assert "holds no notes" in (tmp_path / "rehearsal" / "RELEASE_NOTES.md").read_text(encoding="utf-8")
    with pytest.raises(rb.ReleaseError, match="empty"):
        rb.build_release(root, "0.0.0-rc.1", rb.REGISTRY, DIGESTS, tmp_path / "release")


def test_a_version_with_no_changelog_section_builds_nothing(tmp_path):
    root = _make_repo(tmp_path)
    with pytest.raises(rb.ReleaseError, match="no `## \\[0.3.0\\]` section"):
        rb.build_release(root, "0.3.0", rb.REGISTRY, DIGESTS, tmp_path / "out")
    assert not (tmp_path / "out" / "openassist-0.3.0.tar.gz").exists()


def test_a_file_the_bundle_names_that_the_tree_lacks_is_refused(tmp_path):
    root = _make_repo(tmp_path)
    (root / "deploy" / "doctor.py").unlink()
    with pytest.raises(rb.ReleaseError, match="deploy/doctor.py"):
        rb.build_release(root, "0.2.0", rb.REGISTRY, DIGESTS, tmp_path / "out")


# ---------------------------------------------------------------------------------------------- install.sh
def test_install_sh_has_exactly_the_one_line_the_release_bakes_and_it_is_empty_here():
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    assert text.splitlines().count(rb.BAKED_LINE) == 1
    baked = rb.bake_install(text, "1.4.0-rc.2")
    assert baked.splitlines().count('RELEASE_VERSION="1.4.0-rc.2"') == 1 and rb.BAKED_LINE not in baked.splitlines()
    assert baked.replace('RELEASE_VERSION="1.4.0-rc.2"', rb.BAKED_LINE) == text, "the bake changes that one line and nothing else"


def test_baking_into_a_script_without_the_line_or_with_two_is_refused():
    with pytest.raises(rb.ReleaseError):
        rb.bake_install("#!/bin/sh\n", "1.0.0")
    with pytest.raises(rb.ReleaseError):
        rb.bake_install(f"\n{rb.BAKED_LINE}\n{rb.BAKED_LINE}\n", "1.0.0")


# --------------------------------------------------- the file list is what the install reads, held to its readers
def test_every_file_the_compose_file_mounts_from_the_checkout_is_in_the_bundle():
    configs = yaml.safe_load(COMPOSE)["configs"]
    mounted = {entry["file"] for entry in configs.values()}
    assert mounted and mounted <= set(rb.RUNTIME_FILES), sorted(mounted - set(rb.RUNTIME_FILES))
    assert not re.search(r"^\s*-\s*\.{1,2}/|source: \.", COMPOSE, re.M), "a bind mount of the checkout would need a file the bundle lacks"


def test_every_script_install_sh_runs_from_the_install_directory_is_in_the_bundle():
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    runs = set(re.findall(r"\b(deploy/[A-Za-z0-9_.-]+\.(?:sh|py))\b", re.sub(r"^\s*#.*$", "", text, flags=re.M)))
    assert {"deploy/mint-secrets.sh", "deploy/keep-logs.sh", "deploy/doctor.py"} <= runs
    assert runs <= set(rb.RUNTIME_FILES), sorted(runs - set(rb.RUNTIME_FILES))


def test_the_files_the_doctor_loads_by_path_are_in_the_bundle():
    doctor = (REPO / "deploy" / "doctor.py").read_text(encoding="utf-8")
    loaded = {f"core/{area}/{name}" for area, name in re.findall(r'"core" / "(inference|util)" / "(\w+\.py)"', doctor)}
    assert loaded == {"core/inference/ollama_reach.py", "core/inference/proxy_refusal.py", "core/util/stack.py"}
    assert loaded <= set(rb.RUNTIME_FILES)
    assert 'HOSTD_ACL = Path("config") / "smokescreen" / "hostd.acl.yaml"' in doctor and "config/smokescreen/hostd.acl.yaml" in rb.RUNTIME_FILES
    for module in sorted(loaded):
        text = (REPO / module).read_text(encoding="utf-8")
        assert not re.search(r"^(?:from|import) (?:core|hostd)\b", text, re.M), f"{module} is loaded alone, so it imports no other file of the tree"


def test_nothing_else_is_in_the_list():
    """Each entry has a reader (above) or is named here with its reason: the licence and the three scripts a release's owner backs up, resets and restores with."""
    explained = {"LICENSE": "the MIT notice travels with the code", "deploy/backup.sh": "no `make` in a release's directory",
                 "deploy/reset.sh": "no `make` in a release's directory", "deploy/restore.sh": "no `make` in a release's directory"}
    mounted = {entry["file"] for entry in yaml.safe_load(COMPOSE)["configs"].values()}
    doctor_loads = {"core/inference/ollama_reach.py", "core/inference/proxy_refusal.py", "core/util/stack.py", "config/smokescreen/hostd.acl.yaml"}
    scripts = {"deploy/mint-secrets.sh", "deploy/keep-logs.sh", "deploy/doctor.py"}
    restore_reads = {"deploy/archive_members.py", "core/db/backup/archive.py"}
    assert set(rb.RUNTIME_FILES) == set(explained) | mounted | doctor_loads | scripts | restore_reads
    assert list(rb.RUNTIME_FILES) == sorted(rb.RUNTIME_FILES)


def test_every_file_backup_and_restore_run_or_load_by_path_is_in_the_bundle():
    runs = set()
    for script in ("backup.sh", "restore.sh"):
        text = re.sub(r"^\s*#.*$", "", (REPO / "deploy" / script).read_text(encoding="utf-8"), flags=re.M)
        runs |= {f"deploy/{name}" for name in re.findall(r"\b([A-Za-z0-9_-]+\.py)\b", text)}
    assert "deploy/archive_members.py" in runs and runs <= set(rb.RUNTIME_FILES), sorted(runs - set(rb.RUNTIME_FILES))
    for helper in sorted(runs):
        text = (REPO / helper).read_text(encoding="utf-8")
        loaded = re.findall(r'"core" / "([\w/" ]+?\.py)"', text)
        for found in loaded:
            path = "core/" + found.replace('" / "', "/")
            assert path in rb.RUNTIME_FILES, f"{helper} loads {path} by path"
            module = (REPO / path).read_text(encoding="utf-8")
            assert not re.search(r"^(?:from|import) (?:core|hostd)\b", module, re.M), f"{path} is loaded alone"
        assert loaded or "core" not in text


HOST_PYTHON = [relative for relative in rb.RUNTIME_FILES if relative.endswith(".py")]
#: Loads a file as the oldest host would: `datetime.UTC` came with Python 3.11, so it is taken away where the interpreter has it.
_LOAD = "import datetime, runpy, sys; vars(datetime).pop('UTC', None); runpy.run_path(sys.argv[1], run_name='loaded')"


def _old_python() -> str | None:
    """A system python3 older than 3.11 (macOS ships 3.9), which proves more than the stand-in; None on a machine without one."""
    found = shutil.which("python3", path="/usr/bin:/bin")
    old = found and subprocess.run([found, "-c", "import sys; sys.exit(sys.version_info >= (3, 11))"], check=False).returncode == 0
    return found if old else None


@pytest.mark.parametrize("relative", HOST_PYTHON)
def test_the_bundles_python_loads_on_the_python_3_9_a_mac_ships(relative):
    """`doctor.py` states the floor; it and `archive_members.py` run on the host's own python3, with the files they load by path."""
    ast.parse((REPO / relative).read_text(encoding="utf-8"), feature_version=(3, 9))
    for python in filter(None, (sys.executable, _old_python())):
        done = subprocess.run([python, "-I", "-c", _LOAD, str(REPO / relative)], capture_output=True, text=True, check=False)
        assert done.returncode == 0, f"{relative} on {python}: {done.stderr}"


def test_reset_runs_from_a_release_directory_with_no_make_no_uv_and_no_checkout():
    """`reset.sh` calls one sibling script and `docker compose` in the directory it is run from, both of which a release holds."""
    text = re.sub(r"^\s*#.*$", "", (REPO / "deploy" / "reset.sh").read_text(encoding="utf-8"), flags=re.M)
    assert set(re.findall(r"\b([A-Za-z0-9_-]+\.(?:sh|py))\b", text)) - {"reset.sh"} == {"keep-logs.sh"} and "deploy/keep-logs.sh" in rb.RUNTIME_FILES
    assert not re.search(r"\bnpm\b|\bpython3?\b|\buv run\b|\bgit (?:rev-parse|log)\b|^\s*make\b", text, re.M)
    assert "docker compose -p" in text and not re.search(r"docker compose [^\n]*\s-f\s", text), "a compose file comes from the directory or COMPOSE_FILE"


def test_backup_and_restore_need_nothing_but_docker_and_the_tree_they_sit_in():
    for script in ("backup.sh", "restore.sh"):
        text = (REPO / "deploy" / script).read_text(encoding="utf-8")
        assert "openassist:local" in text, "they run the image under the name `alias_images` gives a release's images"
        assert not re.search(r"\b(?:uv|npm|git)\b run|\buv run\b|\bgit (?:rev-parse|log)\b", text)


# --------------------------------------------------------------------------------------------- the command line
def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True, check=False)


def test_the_tags_command_prints_one_tag_a_line_in_lower_case():
    done = _run("tags", "--registry", "ghcr.io/Acme", "--image", "openassist", "1.2.3")
    assert done.returncode == 0 and done.stdout.splitlines() == [
        "ghcr.io/acme/openassist:1.2.3", "ghcr.io/acme/openassist:1.2", "ghcr.io/acme/openassist:latest"]


def test_the_check_command_refuses_a_bad_version_and_a_version_without_a_changelog_section():
    assert _run("check", "v1.0.0").returncode == 1
    done = _run("check", "9.9.9")
    assert done.returncode == 1 and "no `## [9.9.9]` section" in done.stderr
    dry = _run("check", "9.9.9-rc.1", "--dry-run")
    assert dry.returncode == 0 and dry.stdout == "prerelease=true\n"
    assert _run("check", "9.9.9", "--dry-run").stdout == "prerelease=false\n"


def test_the_bundle_command_builds_into_a_directory_from_digest_files(tmp_path):
    """From the newest released section, which a release never empties: `[Unreleased]` is empty right after one."""
    released = re.search(r"^## \[(\d+\.\d+\.\d+)\] - ", (REPO / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)[1]
    digests = tmp_path / "digests"
    digests.mkdir()
    for name, digest in DIGESTS.items():
        (digests / f"digest-{name}.txt").write_text(digest + "\n", encoding="utf-8")
    done = _run("bundle", "--version", released, "--digests", str(digests), "--out", str(tmp_path / "out"))
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["RELEASE_NOTES.md", "SHA256SUMS", "install.sh", f"openassist-{released}.tar.gz"]
    (digests / "digest-openassist.txt").write_text("sha256:short\n", encoding="utf-8")
    bad = _run("bundle", "--version", released, "--digests", str(digests), "--out", str(tmp_path / "again"))
    assert bad.returncode == 1 and "not sha256" in bad.stderr
