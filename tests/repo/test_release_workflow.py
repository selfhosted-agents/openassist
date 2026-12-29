""".github/workflows/release.yml: what a tag publishes, which job may write what, and that its image list is the compose file's.

The generic walls (every action pinned by sha, a `permissions:` on every job, no expression in a `run:`, hosted runners only) are
test_workflow_pins.py and test_workflow_hygiene.py, which read this file with the others. This one holds what is this workflow's own."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
TEXT = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
DOC = yaml.safe_load(TEXT)
JOBS = DOC["jobs"]

_spec = importlib.util.spec_from_file_location("release_bundle", REPO / "deploy" / "release_bundle.py")
rb = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("release_bundle", rb)
_spec.loader.exec_module(rb)

#: The org allows GitHub-owned actions, verified creators' and astral-sh/setup-uv: docker/* are Docker, Inc.'s.
ALLOWED_OWNERS = {"actions", "github", "docker"}


def _on() -> dict:
    return DOC.get("on", DOC.get(True))


def _steps(job: str) -> list[dict]:
    return JOBS[job]["steps"]


def _uses(job: str, action: str) -> dict:
    found = [s for s in _steps(job) if str(s.get("uses", "")).startswith(action + "@")]
    assert len(found) == 1, f"{job} should use {action} once, not {len(found)} times"
    return found[0]


def _script(job: str) -> str:
    return "\n".join(str(s.get("run", "")) for s in _steps(job))


# ---------------------------------------------------------------------------------------------- the triggers
def test_a_pushed_version_tag_publishes_and_a_dispatch_only_rehearses():
    on = _on()
    assert on["push"] == {"tags": ["v*"]}, "no branch pushes: only a tag starts a release"
    assert set(on) == {"push", "workflow_dispatch"}
    version = on["workflow_dispatch"]["inputs"]["version"]
    assert version["required"] is True and rb.VERSION_RE.match(str(version["default"]))


def test_one_run_per_ref_and_never_cancelled_half_way():
    assert DOC["concurrency"]["cancel-in-progress"] is False and "github.ref" in DOC["concurrency"]["group"]


# ------------------------------------------------------------------------------------------------ the graph
def test_the_jobs_run_verify_then_scan_then_images_then_bundle_then_publish():
    assert list(JOBS) == ["verify", "scan", "images", "rescan", "tag", "bundle", "publish"]
    assert set(JOBS["rescan"]["needs"]) == {"verify", "images"} and set(JOBS["tag"]["needs"]) == {"verify", "rescan"}
    assert set(JOBS["publish"]["needs"]) == {"verify", "bundle", "tag"}, "no release is published before its images are tagged"
    assert "needs" not in JOBS["verify"]
    assert JOBS["scan"]["needs"] == "verify"
    assert set(JOBS["images"]["needs"]) == {"verify", "scan"}, "no image is pushed until every image passed its scan"
    assert set(JOBS["bundle"]["needs"]) == {"verify", "images"}



def test_each_job_holds_only_the_writes_it_needs():
    assert DOC["permissions"] == {"contents": "read"}
    assert JOBS["verify"]["permissions"] == {"contents": "read", "checks": "read", "actions": "read"}
    assert JOBS["scan"]["permissions"] == {"contents": "read"}
    assert JOBS["rescan"]["permissions"] == {"contents": "read", "packages": "read"}
    assert JOBS["tag"]["permissions"] == {"contents": "read", "packages": "write"}
    assert JOBS["images"]["permissions"] == {"contents": "read", "packages": "write", "id-token": "write", "attestations": "write"}
    assert JOBS["bundle"]["permissions"] == {"contents": "read", "id-token": "write", "attestations": "write"}
    assert JOBS["publish"]["permissions"] == {"contents": "write"}


def test_only_publish_writes_the_repository_and_only_images_and_tag_write_packages():
    writes = {name: {k for k, v in job["permissions"].items() if v == "write"} for name, job in JOBS.items()}
    assert [n for n, w in writes.items() if "contents" in w] == ["publish"]
    assert [n for n, w in writes.items() if "packages" in w] == ["images", "tag"]
    assert {n for n, w in writes.items() if w & {"id-token", "attestations"}} == {"images", "bundle"}


def test_publish_checks_nothing_out_and_never_runs_on_a_rehearsal():
    assert not any(str(s.get("uses", "")).startswith("actions/checkout@") for s in _steps("publish")), "the write token meets none of the tag's code"
    assert JOBS["publish"]["if"] == "needs.verify.outputs.dry != 'true'"


def test_no_secret_but_the_workflow_token_is_read():
    assert set(re.findall(r"secrets\.(\w+)", TEXT)) == {"GITHUB_TOKEN"}


def test_every_action_is_a_github_owned_or_docker_one():
    owners = {re.match(r"([\w.-]+)/", str(s["uses"])).group(1) for job in JOBS for s in _steps(job) if "uses" in s}
    assert owners == ALLOWED_OWNERS - {"github"}, owners


# ------------------------------------------------------------------------------------------------ verify
def test_verify_holds_the_tag_to_the_rules_before_anything_is_built():
    script = _script("verify")
    assert 'git cat-file -t "refs/tags/$tag")" = tag' in script, "an annotated tag"
    assert 'git merge-base --is-ancestor "$commit" origin/master' in script, "a commit on master"
    assert 'release_bundle.py check "$version"' in script and "--dry-run" in script
    # On the server: a tag pushed by hand on a commit that never passed the check publishes nothing.
    assert script.index('python3 -I tools/release.py green "$commit"') < script.index('release_bundle.py check "$version")"')
    assert _steps("verify")[0]["with"]["fetch-depth"] == 0
    assert set(JOBS["verify"]["outputs"]) == {"version", "tag", "prerelease", "dry"}


# ------------------------------------------------------------------------------------------------ images
def test_the_matrix_is_the_images_the_compose_file_builds_by_the_dockerfile_that_builds_them():
    matrix = {entry["image"]: entry["dockerfile"] for entry in JOBS["images"]["strategy"]["matrix"]["include"]}
    assert matrix == rb.built_images((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    assert all((REPO / dockerfile).is_file() for dockerfile in matrix.values())


def test_every_image_is_built_for_both_architectures_with_its_provenance_and_sbom():
    build = _uses("images", "docker/build-push-action")["with"]
    assert build["platforms"] == "linux/amd64,linux/arm64" and build["file"] == "${{ matrix.dockerfile }}" and build["context"] == "."
    assert "sbom" in build and "provenance" in build and "mode=min" in build["provenance"], \
        "mode=max writes the whole event payload into the image: the pusher's account and the tagged commit's author"
    assert build["build-args"] == "VERSION=${{ needs.verify.outputs.tag }}", "the stamp core/version.py reads"
    assert "cache-from" not in build and "cache-to" not in build
    assert _uses("images", "docker/setup-qemu-action")["with"]["cache-image"] is False, "no cached privileged image beside the package token"
    _uses("images", "docker/setup-buildx-action")


def test_every_image_is_scanned_on_both_platforms_before_any_is_pushed_and_a_finding_not_accepted_fails_the_release():
    assert JOBS["scan"]["strategy"]["matrix"] == JOBS["images"]["strategy"]["matrix"], "every image the release pushes is scanned"
    assert JOBS["scan"]["strategy"]["fail-fast"] is True
    for job in ("images", "tag"):
        assert not [s for s in _steps(job) if "trivy" in str(s) or "image_scan" in str(s)], f"{job} may write packages: it runs no scanner"
    (step,) = [s for s in _steps("scan") if "image_scan.sh" in str(s.get("run", ""))]
    run = step["run"]
    assert "for platform in linux/amd64 linux/arm64; do" in run and 'docker buildx build --platform "$platform" --load' in run, \
        "each platform installs its own packages and wheels, so each is scanned"
    assert 'deploy/image_scan.sh "scan/$IMAGE" "$platform"' in run
    assert _uses("scan", "docker/setup-qemu-action")["with"]["cache-image"] is False
    script = (REPO / "deploy" / "image_scan.sh").read_text(encoding="utf-8")
    assert 'echo "${TRIVY_SHA256}  $tgz" | sha256sum -c -' in script
    assert re.search(r'^TRIVY_SHA256="[0-9a-f]{64}"$', script, re.M) and re.search(r'^TRIVY_VERSION="\d+\.\d+\.\d+"$', script, re.M)
    for flag in ("--exit-code 1", "--severity HIGH,CRITICAL", "--ignore-unfixed", "--ignorefile deploy/trivyignore.yaml", "--scanners vuln"):
        assert flag in script, flag


def test_what_is_published_is_the_digest_that_was_scanned():
    """`images` pushes by digest with no tag; `rescan` scans that digest on both platforms; only then does `tag` point the
    release's tags at it, byte for byte, and read each one back."""
    outputs = _uses("images", "docker/build-push-action")["with"]["outputs"]
    assert "push-by-digest=true" in outputs and "name-canonical=true" in outputs and "tags" not in _uses("images", "docker/build-push-action")["with"]
    images = [entry["image"] for entry in JOBS["images"]["strategy"]["matrix"]["include"]]
    assert JOBS["rescan"]["strategy"]["matrix"]["image"] == JOBS["tag"]["strategy"]["matrix"]["image"] == images
    rescan = _script("rescan")
    assert 'ref="$(cat "$RUNNER_TEMP/pushed/$IMAGE.ref")"' in rescan and 'deploy/image_scan.sh "$ref" "$platform"' in rescan
    assert "for platform in linux/amd64 linux/arm64; do" in rescan
    tag = _script("tag")
    assert 'skopeo copy --all --preserve-digests "docker://$ref" "docker://$target"' in tag
    assert '[ "$got" = "$digest" ]' in tag, "each tag is read back as the scanned digest"
    # The shared names are chosen when `tag` runs, one release at a time per image: a re-run of an older release's
    # failed jobs after a newer one went out must not take `latest` back with a list saved at build time.
    assert "git ls-remote --tags --refs" in tag and 'release_bundle.py tags --registry "${name%/*}"' in tag
    assert 'done < "$RUNNER_TEMP/tags.txt"' in tag and ".tags" not in _script("images")
    assert "release_bundle.py tags" not in _script("images")
    assert JOBS["tag"]["concurrency"] == {"group": "release-tags-${{ matrix.image }}", "cancel-in-progress": False}
    assert 'printf \'%s@%s\\n\' "$NAME" "$DIGEST" > "$RUNNER_TEMP/pushed/$IMAGE.ref"' in _script("images")
    for job in ("rescan", "tag"):
        assert JOBS[job]["if"] == "needs.verify.outputs.dry != 'true'", "a rehearsal pushed nothing to scan or tag"


def test_an_accepted_finding_says_why_is_only_in_npms_own_tree_and_expires():
    import datetime
    accepted = yaml.safe_load((REPO / "deploy" / "trivyignore.yaml").read_text(encoding="utf-8"))["vulnerabilities"]
    assert accepted and len({v["id"] for v in accepted}) == len(accepted)
    for entry in accepted:
        assert set(entry) == {"id", "paths", "statement", "expired_at"}, entry
        assert entry["paths"] == ["usr/local/lib/node_modules/npm/**"] and len(entry["statement"]) > 40, entry
        assert entry["expired_at"] <= datetime.date.today() + datetime.timedelta(days=120), "a reviewed exception is read again within four months"


def test_the_image_links_to_its_repository_on_the_image_and_on_the_index():
    script = _script("images")
    assert '"org.opencontainers.image.source=$source"' in script and 'source="$SERVER/$REPOSITORY"' in script
    assert 'echo "index:org.opencontainers.image.source=$source"' in script, "a multi-platform image is linked by its index"
    for label in ("version", "revision", "licenses", "title", "description"):
        assert f"org.opencontainers.image.{label}=" in script
    for entry in JOBS["images"]["strategy"]["matrix"]["include"]:
        assert f'            {entry["image"]}) part="' in TEXT, f"the package page of {entry['image']} says what it is"
    assert "One of three images that run together, never alone: install with the one line in $source" in script


def test_the_tags_come_from_the_one_function_that_decides_them():
    assert 'release_bundle.py tags --registry "${name%/*}" --image "$IMAGE" --known "$known" "$VERSION"' in _script("tag")
    for job in ("images", "tag"):
        assert "latest" not in _script(job), "`latest` is decided in release_bundle.image_tags, for a release that is not a pre-release"


def test_nothing_is_pushed_logged_in_or_attested_on_a_rehearsal():
    dry = "needs.verify.outputs.dry != 'true'"
    assert _uses("images", "docker/login-action")["if"] == dry
    assert _uses("images", "actions/attest-build-provenance")["if"] == dry
    assert "push=${{ needs.verify.outputs.dry != 'true' }}" in _uses("images", "docker/build-push-action")["with"]["outputs"]
    assert _uses("bundle", "actions/attest-build-provenance")["if"] == dry
    assert _uses("images", "docker/login-action")["with"]["password"] == "${{ secrets.GITHUB_TOKEN }}"


def test_the_attestation_is_pushed_beside_the_image_it_names():
    attest = _uses("images", "actions/attest-build-provenance")["with"]
    assert attest["push-to-registry"] is True and attest["subject-digest"] == "${{ steps.build.outputs.digest }}"
    assert attest["subject-name"] == "${{ steps.names.outputs.name }}" and attest["create-storage-record"] is False


def test_each_image_leaves_its_digest_in_the_file_the_bundle_reads():
    script = _script("images")
    assert 'printf \'%s\\n\' "$DIGEST" > "$RUNNER_TEMP/digest-$IMAGE.txt"' in script
    uploads = {s["with"]["name"]: s["with"] for s in _steps("images") if str(s.get("uses", "")).startswith("actions/upload-artifact@")}
    assert uploads["digest-${{ matrix.image }}"]["path"] == "${{ runner.temp }}/digest-${{ matrix.image }}.txt"
    assert uploads["pushed-${{ matrix.image }}"]["path"] == "${{ runner.temp }}/pushed", "what rescan scans and tag names"
    download = _uses("bundle", "actions/download-artifact")["with"]
    assert download["pattern"] == "digest-*" and download["merge-multiple"] is True
    assert "digest-*.txt" in Path(rb.__file__).read_text(encoding="utf-8"), "release_bundle.read_digests reads `digest-<image>.txt`"


# ------------------------------------------------------------------------------------------------ bundle and publish
def test_the_bundle_is_made_by_the_script_checked_and_attested_through_its_checksums():
    script = _script("bundle")
    assert "release_bundle.py bundle" in script and "sha256sum -c SHA256SUMS" in script
    assert _uses("bundle", "actions/attest-build-provenance")["with"]["subject-checksums"] == "dist/SHA256SUMS"
    assert _uses("bundle", "actions/upload-artifact")["with"]["name"] == "release-assets"
    assert "--unreleased" in script, "a rehearsal has no changelog section yet"


def test_the_release_is_made_from_the_tag_with_the_changelog_as_notes_and_three_assets():
    script = _script("publish")
    assert "gh release create" in script and "--verify-tag" in script and "--notes-file dist/RELEASE_NOTES.md" in script
    assert 'dist/install.sh "dist/openassist-$VERSION.tar.gz" dist/SHA256SUMS' in script
    assert "--prerelease" in script and "--latest" in script
    publish = _steps("publish")
    assert publish[-1]["env"]["GH_TOKEN"] == "${{ github.token }}" and publish[-1]["env"]["GH_REPO"] == "${{ github.repository }}"


def test_the_assets_it_publishes_are_the_ones_the_script_makes():
    """`build_release` writes install.sh, the tarball and SHA256SUMS (and RELEASE_NOTES.md, which is the notes, not an asset)."""
    made = {"install.sh", "SHA256SUMS", "RELEASE_NOTES.md"}
    source = Path(rb.__file__).read_text(encoding="utf-8")
    assert all(name in source for name in made) and 'f"openassist-{version}.tar.gz"' in source
