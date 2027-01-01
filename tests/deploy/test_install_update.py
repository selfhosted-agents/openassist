"""`./install.sh update`, driven with fake `docker`, `git` and `sleep` first on PATH: the order of its steps, the wait for running turns and
its 10-minute cap, `--now`, a rollback when the new version is not healthy, and the volume lists held to the compose file. The database
steps themselves are `tests/backup/test_update_copy.py`'s."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
OLD, NEW = "a" * 40, "b" * 40
DIGEST = "c" * 64

DOCKER = r"""#!/bin/sh
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  "info --format {{.ServerVersion}}") echo 29.6.2 ;;
  "compose version --short") echo v2.32.1 ;;
  "ps -a --filter label=com.docker.compose.project="*" --format {{.ID}}")
    # FAKE_CONTAINERS: one `project|container|the image it names|the image id it was made from` per line
    printf '%s\n' "${FAKE_CONTAINERS-}" | awk -F'|' -v p="${4#label=com.docker.compose.project=}" '$1 == p { print $2 }' ;;
  "inspect -f {{.Config.Image}}|{{.Image}} "*)
    printf '%s\n' "${FAKE_CONTAINERS-}" | awk -F'|' -v c="$4" '$2 == c { print $3 "|" $4 }' ;;
  "image inspect --format {{.Id}} "*:local)
    # a build moves `:local` to the new image: the id the rollback needs is the one `:local` had before it
    if [ -f "$FAKE_STATE/built" ]; then gen=new; else gen=old; fi
    echo "sha256:$gen-${5%:local}" ;;
  "tag sha256:"*":local") [ -z "${FAKE_IDS_GONE-}" ] || { echo "Error: No such image" >&2; exit 1; } ;;
  "image inspect"*|"tag "*) ;;
  "compose config --volumes") printf '%s\n' $FAKE_VOLUMES ;;
  "compose build"*) touch "$FAKE_STATE/built"; exit "${FAKE_BUILD_RC:-0}" ;;
  "compose exec -T console python -m core.cli update busy")
    n=$(cat "$FAKE_STATE/busy" 2>/dev/null || echo 0)
    if [ "$n" = forever ]; then echo 2; elif [ "$n" -gt 0 ]; then echo $((n - 1)) > "$FAKE_STATE/busy"; echo 1; else echo 0; fi ;;
  "compose run --rm --no-deps -T console python -m core.cli update copy") echo "$FAKE_DIGEST" ;;
  "compose run --rm --no-deps -T console python -m core.cli update restore"*) echo 1 ;;
  "compose up"*)
    rcs=$(cat "$FAKE_STATE/up" 2>/dev/null || echo 0); first=${rcs%% *}; rest=${rcs#"$first"}; echo "${rest# }" > "$FAKE_STATE/up"
    exit "${first:-0}" ;;
  "compose stop"*|"compose ps"*) ;;
  *) echo "fake docker: unexpected $*" >&2; exit 99 ;;
esac
"""

GIT = r"""#!/bin/sh
echo "git $*" >> "$FAKE_LOG"
case "$1" in
  rev-parse) cat "$FAKE_STATE/head" ;;
  symbolic-ref) [ -z "${FAKE_TAG-}" ] || exit 1 ;;
  describe) echo "$FAKE_TAG" ;;
  status) printf '%s' "${FAKE_DIRTY-}" ;;
  pull) [ -z "${FAKE_PULL_FAILS-}" ] || exit 1; echo "$FAKE_NEW" > "$FAKE_STATE/head" ;;
  reset) echo "$4" > "$FAKE_STATE/head" ;;
  *) exit 99 ;;
esac
"""


IMAGES = ("openassist", "openassist-gateway", "openassist-smokescreen")


def _update(tmp_path: Path, *args: str, busy: str = "0", up: str = "0", build_rc: int = 0, new: str = NEW,
            volumes: str | None = None, record: str | None = None, project: str | None = None,
            ids_gone: bool = False, containers: str = "", **git: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    fakes, state, repo = tmp_path / "bin", tmp_path / "state", tmp_path / "repo"
    for folder in (fakes, state, repo / "deploy"):
        folder.mkdir(parents=True, exist_ok=True)
    for name, body in {"docker": DOCKER, "git": GIT, "sleep": '#!/bin/sh\necho "sleep $*" >> "$FAKE_LOG"\n'}.items():
        (fakes / name).write_text(body, encoding="utf-8")
        (fakes / name).chmod(0o755)
    (repo / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    for script in ("mint-secrets.sh", "keep-logs.sh"):
        (repo / "deploy" / script).write_text("exit 0\n", encoding="utf-8")
    (state / "head").write_text(OLD + "\n", encoding="utf-8")
    if record is not None:
        (repo / ".release-previous-images").write_text(record, encoding="utf-8")
    (state / "busy").write_text(busy, encoding="utf-8")
    (state / "up").write_text(up, encoding="utf-8")
    copy = tmp_path / "install.sh"
    shutil.copy(REPO / "install.sh", copy)
    log = tmp_path / "log"
    log.write_text("", encoding="utf-8")
    known = _lists()
    env = {"PATH": f"{fakes}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path), "FAKE_LOG": str(log), "FAKE_STATE": str(state),
           "FAKE_NEW": new, "FAKE_DIGEST": DIGEST, "FAKE_BUILD_RC": str(build_rc),
           "FAKE_VOLUMES": volumes if volumes is not None else " ".join(sorted(set().union(*known.values())))}
    env |= {"FAKE_CONTAINERS": containers, **git}
    if project:
        env["COMPOSE_PROJECT_NAME"] = project
    if ids_gone:
        env["FAKE_IDS_GONE"] = "1"
    done = subprocess.run(["bash", str(copy), "update", *args], cwd=repo, capture_output=True, text=True, check=False, env=env)
    return done, log.read_text(encoding="utf-8").splitlines()


def _at(log: list[str], start: str) -> int:
    return next(i for i, line in enumerate(log) if line.startswith(start))


def _lists() -> dict[str, set[str]]:
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    return {name: set(re.search(rf'^{name}="([^"]*)"', text, re.M).group(1).split())
            for name in ("UPDATE_WRITES", "UPDATE_LEAVES", "UPDATE_DERIVED")}


def test_the_steps_run_in_the_specs_order(tmp_path):
    done, log = _update(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    order = [_at(log, step) for step in (
        "git pull --ff-only", "docker image inspect --format {{.Id}} openassist:local", "docker compose build console sentinel smokescreen",
        "docker compose exec -T console python -m core.cli update busy", "docker compose stop agent", "docker compose stop",
        "docker compose run --rm --no-deps -T console python -m core.cli update copy", "docker compose up -d")]
    assert order == sorted(order), log
    assert log[_at(log, "docker compose stop agent") + 1] == "docker compose stop", "the agent drains first, then the rest stops"
    assert not any(line.startswith("git reset") for line in log)
    assert f"updated {OLD[:12]} -> {NEW[:12]}" in done.stdout


def test_a_checkout_on_a_tag_is_told_so_and_how_to_follow_the_branch(tmp_path):
    """There is no branch to pull there, so "put aside local changes" names a change nobody made."""
    done, log = _update(tmp_path, FAKE_TAG="v0.2.1")
    assert done.returncode == 1 and "on v0.2.1, not on a branch" in done.stderr and "nothing was changed" in done.stderr
    assert "git switch master" in done.stderr and "git checkout <tag>" in done.stderr and "local changes" not in done.stderr
    assert not any(line.startswith(("git pull", "docker compose build", "docker compose stop")) for line in log), log


def test_a_pull_that_fails_names_local_changes_only_when_there_are_some(tmp_path):
    dirty, _ = _update(tmp_path, FAKE_PULL_FAILS="1", FAKE_DIRTY=" M install.sh")
    assert dirty.returncode == 1 and "commit or put aside local changes" in dirty.stderr
    clean, _ = _update(tmp_path, FAKE_PULL_FAILS="1")
    assert clean.returncode == 1 and "git's lines above" in clean.stderr and "local changes" not in clean.stderr


def test_the_commands_a_checkout_on_a_tag_is_given_work_in_a_clone_of_that_tag_alone(tmp_path):
    """`git clone --depth 1 --branch v1` knows no branch at all, so a bare `git switch master` fails there. Real git, no network."""
    def git(where: Path, *args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-C", str(where), *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "master")
    git(origin, "commit", "-q", "--allow-empty", "-m", "one")
    git(origin, "tag", "v1")
    git(origin, "commit", "-q", "--allow-empty", "-m", "two")
    git(tmp_path, "clone", "-q", "--depth", "1", "--branch", "v1", f"file://{origin}", str(clone))
    script = (REPO / "install.sh").read_text(encoding="utf-8")
    command = re.search(r"git remote set-branches [^;]*?git switch master", script).group(0)
    subprocess.run(["sh", "-c", command], cwd=clone, check=True, capture_output=True)
    git(origin, "commit", "-q", "--allow-empty", "-m", "three")
    git(clone, "pull", "-q", "--ff-only")
    assert git(clone, "rev-parse", "HEAD") == git(origin, "rev-parse", "HEAD")


def test_every_image_the_build_makes_is_kept_by_id_beside_the_install_and_never_as_an_engine_wide_tag(tmp_path):
    done, log = _update(tmp_path)
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "repo" / ".release-previous-images").read_text(encoding="utf-8").splitlines() == [f"{image} sha256:old-{image}" for image in IMAGES]
    assert not any(":previous" in line for line in log), "image names are shared by every install on the engine, so none is made"
    kept = [line for line in log if ":rollback-" in line]
    assert kept == [f"docker tag sha256:old-{image} {image}:rollback-openassist" for image in IMAGES], "each is kept under a tag of this project, which a prune leaves alone"
    assert _at(log, "docker tag sha256:old-openassist openassist:rollback-openassist") < _at(log, "docker compose build")
    assert _at(log, "docker image inspect --format {{.Id}} openassist:local") < _at(log, "docker compose build"), "the ids are read before the build moves :local"


def test_a_no_op_update_leaves_the_last_updates_rollback_target_alone(tmp_path):
    kept = "openassist sha256:" + "d" * 64 + "\n"
    done, log = _update(tmp_path, new=OLD, record=kept)
    assert done.returncode == 0 and "already at the newest commit" in done.stdout
    assert (tmp_path / "repo" / ".release-previous-images").read_text(encoding="utf-8") == kept
    assert not any(line.startswith(("docker tag", "docker image inspect")) for line in log), "a no-op update touches no image name"


def test_a_successful_update_leaves_the_rollback_tags_in_place_and_removes_nothing(tmp_path):
    """The tags are the next update's rollback target: nothing `rmi`s them, and a prune cannot, because they name the image."""
    done, log = _update(tmp_path)
    assert done.returncode == 0, done.stderr
    assert not any(line.startswith(("docker image rm", "docker rmi", "docker image prune")) for line in log)
    assert [line for line in log if ":rollback-" in line] == [f"docker tag sha256:old-{image} {image}:rollback-openassist" for image in IMAGES]


def test_a_second_install_on_the_engine_cannot_move_the_first_ones_rollback_tags(tmp_path):
    first, first_log = _update(tmp_path / "one", project="alice-home")
    second, second_log = _update(tmp_path / "two", project="bob-lab")
    assert first.returncode == 0 and second.returncode == 0, first.stderr + second.stderr
    tags = lambda log: {line.split()[-1] for line in log if ":rollback-" in line}   # noqa: E731
    assert tags(first_log) == {f"{image}:rollback-alice-home" for image in IMAGES}
    assert tags(second_log) == {f"{image}:rollback-bob-lab" for image in IMAGES}
    assert not tags(first_log) & tags(second_log), "one install's update names no tag of the other's"


GATEWAY_REF = "ghcr.io/example/openassist-gateway@sha256:" + "e" * 64
ALICE = [("openassist:local", "sha256:alice-console"), (GATEWAY_REF, "sha256:alice-gateway"), ("openassist-smokescreen:local", "sha256:alice-smokescreen")]


def _containers(project: str, made_from: list[tuple[str, str]]) -> str:
    return "\n".join(f"{project}|{project}-{n}|{ref}|{image_id}" for n, (ref, image_id) in enumerate(made_from))


def test_the_rollback_target_is_what_this_projects_containers_run_not_what_the_engines_local_names(tmp_path):
    """Another install moved `:local` (the fake answers `sha256:old-<name>` for it): the record and the rollback tag take the image alice-home runs, by the
    base name of the reference its containers name, registry, tag and digest removed. One of them has no container, so it falls back to `:local`."""
    others = _containers("bob-lab", [("openassist:local", "sha256:bob-console")])
    done, log = _update(tmp_path, project="alice-home", containers=_containers("alice-home", ALICE[:2]) + "\n" + others)
    assert done.returncode == 0, done.stderr
    record = (tmp_path / "repo" / ".release-previous-images").read_text(encoding="utf-8").splitlines()
    assert record == ["openassist sha256:alice-console", "openassist-gateway sha256:alice-gateway", "openassist-smokescreen sha256:old-openassist-smokescreen"]
    assert [line for line in log if ":rollback-" in line] == [f"docker tag {line.split()[1]} {line.split()[0]}:rollback-alice-home" for line in record]
    assert not any("bob-console" in line for line in log), "a container of another project is not this one's image"


def test_two_projects_each_roll_back_to_their_own_image_though_local_points_elsewhere(tmp_path):
    bob = [(ref, image_id.replace("alice", "bob")) for ref, image_id in ALICE]
    everyone = _containers("alice-home", ALICE) + "\n" + _containers("bob-lab", bob)
    for project in ("alice-home", "bob-lab"):
        done, log = _update(tmp_path / project, up="1 0", project=project, containers=everyone)
        who = project.split("-")[0]
        assert done.returncode == 1 and "Rolled back" in done.stderr, done.stderr
        after = log[_at(log, "docker compose up -d") + 1:]
        assert [line for line in after if line.startswith("docker tag")] == [
            f"docker tag sha256:{who}-{name} {image}:local" for image, name in zip(IMAGES, ("console", "gateway", "smokescreen"), strict=True)]


def test_a_rollback_goes_back_by_the_projects_tag_when_the_recorded_id_is_gone(tmp_path):
    """A `docker image prune` between the update and the rollback removed the id; the tag held the image."""
    done, log = _update(tmp_path, up="1 0", project="alice-home", ids_gone=True)
    assert done.returncode == 1 and "Rolled back" in done.stderr, done.stderr
    after = log[_at(log, "docker compose up -d") + 1:]
    tags = [line for line in after if line.startswith("docker tag")]
    assert tags == [line for image in IMAGES for line in (f"docker tag sha256:old-{image} {image}:local", f"docker tag {image}:rollback-alice-home {image}:local")]
    assert "could not put the previous images back" not in done.stderr


def test_the_uninstall_steps_remove_this_projects_rollback_tags():
    """There is no uninstall command, only the page's: it must name the tags an update leaves, or they keep the old images for ever."""
    page = (REPO / "docs" / "get-started" / "update.md").read_text(encoding="utf-8")
    steps = page.split("## Uninstall", 1)[1]
    assert ":rollback-<project>" in steps


def test_a_new_update_replaces_the_target_of_the_one_before_it(tmp_path):
    done, _ = _update(tmp_path, record="openassist sha256:" + "d" * 64 + "\n")
    assert done.returncode == 0, done.stderr
    assert "d" * 64 not in (tmp_path / "repo" / ".release-previous-images").read_text(encoding="utf-8"), "a rollback reaches back one update"


def test_it_waits_for_running_turns_and_goes_on_when_they_end(tmp_path):
    done, log = _update(tmp_path, busy="3")
    assert done.returncode == 0, done.stderr
    assert log.count("sleep 10") == 3
    assert "updating anyway" not in done.stderr


def test_rows_that_say_busy_for_ever_delay_the_update_ten_minutes_and_no_longer(tmp_path):
    """The rows are the agent's: a compromised one can delay an update, never stop it."""
    done, log = _update(tmp_path, busy="forever")
    assert done.returncode == 0, done.stderr
    assert sum(int(line.split()[1]) for line in log if line.startswith("sleep ")) == 600
    assert "updating anyway" in done.stderr
    assert _at(log, "docker compose stop agent") > _at(log, "sleep ")


def test_now_does_not_wait(tmp_path):
    done, log = _update(tmp_path, "--now", busy="forever")
    assert done.returncode == 0, done.stderr
    assert not any(line.startswith("sleep") or "update busy" in line for line in log)
    assert "docker compose stop agent" in log


def test_an_unhealthy_new_version_is_rolled_back_commit_images_and_database(tmp_path):
    done, log = _update(tmp_path, up="1 0")
    assert done.returncode == 1
    first_up = _at(log, "docker compose up -d")
    after = log[first_up + 1:]
    steps = [f"git reset -q --keep {OLD}", "docker tag sha256:old-openassist openassist:local",
             f"docker compose run --rm --no-deps -T console python -m core.cli update restore --sha256 {DIGEST}", "docker compose up -d"]
    where = [next(i for i, line in enumerate(after) if line.startswith(step)) for step in steps]
    assert where == sorted(where), after
    assert after[0] == "docker compose stop", "the failed version is stopped before anything is put back"
    assert [line for line in after if line.startswith("docker tag")] == [f"docker tag sha256:old-{image} {image}:local" for image in IMAGES], \
        "the images the update started from, by the ids written down, not whatever :local or :previous names now"
    assert "the update failed at: starting the new version" in done.stderr and "Rolled back" in done.stderr
    assert "1 approval(s) spent since were kept spent" in done.stdout
    assert (tmp_path / "state" / "head").read_text().strip() == OLD


def test_a_failed_build_changes_nothing_that_runs(tmp_path):
    done, log = _update(tmp_path, build_rc=1)
    assert done.returncode == 1 and "the build failed" in done.stderr
    assert f"git reset -q --keep {OLD}" in log and "docker tag sha256:old-openassist openassist:local" in log
    assert not any(line.startswith(("docker compose stop", "docker compose up", "docker compose run")) for line in log)


def test_a_new_version_with_a_volume_no_list_names_is_refused_before_anything_stops(tmp_path):
    done, log = _update(tmp_path, volumes="state policy brandnew")
    assert done.returncode == 1 and "brandnew" in done.stderr
    assert f"git reset -q --keep {OLD}" in log
    assert not any(line.startswith(("docker compose build", "docker compose stop")) for line in log)


def test_already_current_does_nothing(tmp_path):
    done, log = _update(tmp_path, new=OLD)
    assert done.returncode == 0 and "already at the newest commit" in done.stdout
    assert not any(line.startswith(("docker compose build", "docker compose stop", "docker tag")) for line in log)
    assert not (tmp_path / "repo" / ".release-previous-images").exists()


def test_an_unknown_update_argument_is_refused(tmp_path):
    done, _ = _update(tmp_path, "--yes")
    assert done.returncode == 1 and "unknown argument to update: --yes" in done.stderr


def test_the_volume_lists_name_every_volume_of_the_compose_file_once():
    lists = _lists()
    compose = set(yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))["volumes"])
    named = [v for names in lists.values() for v in names]
    assert len(named) == len(set(named)), "a volume is in two lists"
    assert set(named) == compose, f"compose has {sorted(compose - set(named))} no list names; the lists name {sorted(set(named) - compose)} it lacks"


def test_a_new_versions_start_may_write_only_state_policy_audit_and_the_brokers_journal():
    assert _lists()["UPDATE_WRITES"] == {"state", "policy", "audit", "roomslog"}
