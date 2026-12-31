# Releasing

A release is a tag. The maintainer makes it on their own machine with `make release`; pushing the tag starts
`.github/workflows/release.yml`, which builds, attests and publishes everything. No bot cuts a tag and no workflow
creates one.

## Versions

[Semantic Versioning 2.0](https://semver.org/spec/v2.0.0.html), `MAJOR.MINOR.PATCH`, with annotated tags `vX.Y.Z` and
`vX.Y.Z-rc.N` for a candidate. Until 1.0 the version is `0.y.z`: a breaking change bumps the **minor**. After 1.0 it
bumps the major.

| The release holds | Bump | Examples |
| --- | --- | --- |
| A breaking change | minor (major after 1.0) | a key removed or renamed in `config/policy.json` (the loader refuses a key it does not define, so an old file stops the service); a migration or a change to a volume, the vault's format or an `.env` variable that an installed instance must do something about; a change to the wire contract (`contracts/`, a route the UI, a plugin or a channel calls); a service, volume or port an install depends on moving |
| A new feature | minor | a screen, a tool, a channel, a plugin, a config key with a default that changes nothing |
| Fixes only | patch | a bug fix, a docs fix, a dependency bump with no change in behaviour |
| A security fix | patch, **at once** | cut it as soon as master is green, never batched |

A breaking change always has a migration note under "Changed" in the changelog that says what the owner does, in the
form already there ("A `config/policy.json` carrying X now stops Y: delete X").

The changelog is [Keep a Changelog](https://keepachangelog.com/en/1.1.0/): changes go under `## [Unreleased]` in the PR
that makes them; a release moves that section to `## [X.Y.Z] - <date>`. Those words are the release notes.

## When to cut

- `Unreleased` holds a change an owner can see, and master is green: `check` (or `check-full`) passed on HEAD and no
  `ci-nightly` issue is open.
- A security fix: immediately. So is a landed change to a shipped image (a base-image or dependency bump): a patch.
  Such a PR passed the full-stack journey before it landed (`journey` in ci.yml, required by `make merge`).
- There is no cadence. A release with nothing user-visible in it is not made.
- Before 1.0 there is one line: fixes ship in the next version from master, with no backport branches (`make release`
  refuses a version that is not above every tag). A change that is risky to migrate goes out as `-rc.N` first.
- Before each minor release, walk the install page's [Windows steps](../get-started/install.md#on-windows-community-tested)
  once on a clean Windows machine (WSL2, Docker Engine, the one-liner). It is a manual check: a hosted Windows runner has
  no WSL2 and cannot run Linux containers, so CI (`install-windows.yml`) shows only that Git Bash stops and names WSL2.
- A candidate needs no `release-prep`: with no `## [X.Y.Z-rc.N]` section its notes are `Unreleased`, the preview of
  X.Y.Z. Tag it from master with `make release VERSION=X.Y.Z-rc.N`; prep and tag `X.Y.Z` once the candidate holds.

## How

1. From a clean, current `master`: `make release-prep VERSION=0.3.0`. It makes the branch `release/v0.3.0`, moves
   `Unreleased` under `## [0.3.0] - <today, UTC>`, updates the compare links at the foot of `CHANGELOG.md` and commits.
   It pushes nothing.
2. Push the branch, open the PR and land it as any other (`make merge PR=<n>`).
3. From `master` once that has landed: `make release VERSION=0.3.0`. It refuses unless:
   - the version is SemVer (`X.Y.Z` or `X.Y.Z-rc.N`, no `v`), above every `v*` tag, and not itself a tag, here or on origin;
   - you are on `master`, HEAD is `origin/master`, and no tracked file is changed;
   - `CHANGELOG.md` at HEAD has a non-empty section for the version;
   - `check` or `check-full` passed on HEAD (read with `gh`), nothing else failed or still runs (CodeQL, which only
     reports, aside), and no `ci-nightly` issue is open. A squashed landing has no run on HEAD: dispatch
     `gh workflow run check-full.yml --ref master -f ref=<sha>` and run `make release` again when it passes;
   - `git config user.name` is one word and `user.email` ends in `@users.noreply.github.com`.

   It then sweeps the tag message with `deploy/no-identity.py --message` (the private list from
   `OPENASSIST_SCRUB_DENYLIST` or `scrub-denylist.txt`, which must exist; its contents are never printed), makes the
   annotated tag in UTC with the changelog section as its message, reads it back, and only then runs
   `git push origin vX.Y.Z`.
4. `gh run watch`, then `gh release view v0.3.0`. Install it on a clean machine with the `curl` line in
   [Install](../get-started/install.md).

A new workflow or Dockerfile change can be rehearsed first: `gh workflow run release.yml -f version=0.0.0-rc.1` builds
all three images for both platforms and assembles the bundle, and pushes, attests and publishes nothing.

## What CI does

`release.yml` runs on the tag, with one job after another:

1. **verify** (read-only): the tag is annotated, its commit is on `master` and passed `check` or `check-full`
   (`tools/release.py green`, so a tag pushed by hand on an untested commit publishes nothing), the version is SemVer
   and the changelog has its section.
2. **scan** (one job per image, read-only): builds each image for `linux/amd64` and `linux/arm64` and scans both with
   Trivy. A fixable HIGH or CRITICAL CVE that `deploy/trivyignore.yaml` does not accept stops the release here.
3. **images** (one job per image), once every scan passed: builds `linux/amd64` and `linux/arm64` and pushes
   `ghcr.io/selfhosted-agents/<image>` **by digest, with no tag**, with the source label
   `org.opencontainers.image.source`, buildx's provenance (`mode=min`: `max` would embed the event, with the pusher's
   account and the commit's author) and SBOM, and a build attestation. The images are `openassist`,
   `openassist-gateway` and `openassist-smokescreen`.
4. **rescan** (one job per image, read-only): scans that pushed digest on both platforms with the same Trivy
   (`deploy/image_scan.sh`), so what is published is what was scanned, even where a second build resolved a package
   differently.
5. **tag** (one job per image; with **images**, the only ones that may write packages, and it runs no scanner): points
   `X.Y.Z` at the scanned digest, and `X.Y` and `latest` unless a newer release holds them (never a candidate), copying
   every digest as it is (`skopeo copy --preserve-digests`), and reads each tag back as that digest. Which shared names
   move is decided when it runs, one release at a time per image, so re-running an older release's failed jobs never
   takes them back.
6. **bundle**: `deploy/release_bundle.py` writes `docker-compose.yml` with every `build:` replaced by
   `image: ghcr.io/…@sha256:<digest>` of what was just pushed, and packs it with `install.sh` (the version baked in),
   `VERSION`, `LICENSE` and what a running install reads: `deploy/` scripts, the smokescreen host lists in
   `config/smokescreen/` and the two modules the doctor loads. It writes `SHA256SUMS` over `install.sh` and
   `openassist-X.Y.Z.tar.gz`, and attests both.
7. **publish** (the only job with `contents: write`), once every image is tagged: `gh release create` with the notes and those three assets.
   A candidate is marked a pre-release, so `releases/latest` never serves it.

**When the scan stops a release**, nothing was pushed; when the rescan does, nothing was tagged or published, and the pushed digest is an untagged version nobody pulls by name. Bump the base image or the pin that carries the package; accept a
finding in `deploy/trivyignore.yaml` only when no release has the fix, or the fix needs a larger move tracked in an issue
the entry links, with the reason and a date at most four months out,
and cut the next patch from the fixed commit.

If a job fails, re-run the failed jobs: the images are rebuilt from the same commit and the bundle pins the digests that
run pushed. A tag is never moved, so a release that cannot be built is skipped and the next patch ships the fix.

## Verifying a release

The owner's steps are on the install page, [Verify a release](../get-started/install.md#verify-a-release).

## Before the first release (once, in the GitHub UI)

- **Package visibility.** A package first pushed by a workflow is private, and the source label does not change that.
  For each of the three packages, Package settings, Danger Zone, Change visibility, Public. It cannot be undone, and the
  organization's Packages setting must allow public packages for the flip, and can go back to private ones afterwards:
  a package once public stays public. Until then `docker compose pull` needs a login.
- The organization's Actions policy must allow `docker/*` (verified creator) beside `actions/*`.

## What never happens

- A tag is never moved, deleted or re-pushed; the tag ruleset refuses it and so does `tools/release.py`.
- No workflow creates a tag, no bot opens the release PR, and nothing releases from a branch or a PR.
- A candidate never becomes `latest`.
- A release never builds from anything but the tagged commit, and no secret reaches a build.
