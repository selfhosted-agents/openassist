#!/usr/bin/env bash
# install.sh: from a machine with Docker to a running OpenAssist, and safe to run again.
#
#   curl -fsSL https://github.com/selfhosted-agents/openassist/releases/latest/download/install.sh | bash
#                                    a release: downloads that release's bundle (OPENASSIST_VERSION=X.Y.Z names another),
#                                    checks it against SHA256SUMS, unpacks it into ~/openassist (OPENASSIST_DIR), pulls its images
#   ./install.sh                     inside a checkout: install from it, building the images from source
#   OPENASSIST_REPO_URL=<git url> bash install.sh
#                                    anywhere else: clone into ./openassist (OPENASSIST_DIR) first
#   ./install.sh doctor              check a running install (deploy/doctor.py)
#   ./install.sh logs [service]      follow the stack's logs (docker compose logs -f --tail 100)
#   ./install.sh update [--now]      move a running install to the newest release (or commit), or put it back as it was
#                                    (waits up to 10 minutes for running turns; --now does not wait)
#
# Checks Docker and Compose v2, memory, disk and the console's port (8080; OPENASSIST_PORT=<port> picks another); mints the
# services' bearers (deploy/mint-secrets.sh) under ~/.openassist (OPENASSIST_HOME: env, backups and logs); builds the images from
# source, or pulls the release's; writes the host's address for the vault's proxy and this machine's time zone (OPENASSIST_TZ) into .env;
# brings the stack up and waits for it.
# Every step keeps what a previous run made: the bearers, the vault and its key are never replaced.
#
# Windows: run it inside WSL2 (an Ubuntu terminal), never in PowerShell or Git Bash, which it refuses before it changes anything.
# The steps are the install page's "On Windows" section.
#
# Runs under the bash macOS ships (3.2), so no associative arrays and no `mapfile`. A second stack on one machine is
# COMPOSE_PROJECT_NAME=<name> OPENASSIST_PORT=<a free port> ./install.sh in a folder of its own; both are kept in its .env.
set -euo pipefail

# The console's published port: docker-compose.yml, this file and deploy/doctor.py each default it to this, and
# tests/deploy/test_install_script.py holds the three together. OPENASSIST_PORT (the environment, else `.env`) replaces it.
DEFAULT_PORT=8080
PORT="$DEFAULT_PORT"
# The compose project when nothing names one: the `name:` of docker-compose.yml (tests/deploy/test_install_script.py holds the two together).
DEFAULT_PROJECT=openassist
MEM_FAIL_GIB=4            # deploy/doctor.py holds the same floors
MEM_WARN_GIB=6
DISK_FAIL_GIB=4           # a cold build peaked at 2.4 GB of Docker's disk; the rest is room to run
DISK_WARN_GIB=10
COMPOSE_MIN_MINOR=20      # Compose 2.20 or later

# The release this file belongs to. The release pipeline (deploy/release_bundle.py) bakes it in as the next line, whole: the
# repository's copy leaves it empty, and an empty one means a checkout is the install.
RELEASE_VERSION=""
# Where releases are downloaded from: `<base>/download/v<version>/<asset>` and `<base>/latest/download/<asset>`.
# tests/deploy/test_install_release.py points it at a directory of files.
RELEASE_BASE="${OPENASSIST_RELEASE_BASE:-https://github.com/selfhosted-agents/openassist/releases}"

# The install page's Windows section: where a Git Bash run and a run under WSL are pointed to. tests/deploy/test_install_script.py holds that its heading exists.
WINDOWS_DOCS="https://selfhosted-agents.github.io/openassist/get-started/install/#on-windows-community-tested"

say()  { printf '  %-5s %s\n' "$1" "$2"; }
# Both to stderr: `find_checkout` runs inside `$(...)`, and a message on stdout would be swallowed there.
die()  { { say FAIL "$1"; [ -z "${2:-}" ] || printf '        fix: %s\n' "$2"; } >&2; exit 1; }
warn() { { say WARN "$1"; [ -z "${2:-}" ] || printf '        fix: %s\n' "$2"; } >&2; }
is_mac() { [ "$(uname -s)" = Darwin ]; }
as_gib() { awk -v b="$1" 'BEGIN { printf "%.1f", b / 1073741824 }'; }

# Git Bash, MSYS2 and Cygwin have a bash and no Linux Docker engine, so every check below would tell the owner to install one that cannot run here.
# Stops before anything is read or changed, and points to WSL2, where OpenAssist does run.
refuse_git_bash() {
  case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
      die "this is Git Bash on Windows, and OpenAssist runs inside WSL2, not here" \
        "in PowerShell as administrator: wsl --install, then restart; run this again in the Ubuntu terminal. Steps: $WINDOWS_DOCS" ;;
  esac
}

# Whether this Linux is WSL: its kernel's version line names Microsoft (WSL 1 and 2 both do). `$1` is that file, for tests/deploy/test_install_script.py.
is_wsl() { grep -qi microsoft "${1:-/proc/version}" 2>/dev/null; }

# Once, at install: the two things that go wrong under WSL2 that no check here sees.
note_wsl() {
  is_wsl "${1:-}" || return 0
  say NOTE "this is WSL: it stops an idle distro, and OpenAssist with it; and the containers may not reach an Ollama on Windows"
  printf '        the .wslconfig settings for both: %s\n' "$WINDOWS_DOCS"
}

# THE ONE READER OF A `.env` VALUE (the port, the project, the home, the host address...), reading a value as compose does: the last assignment of the
# name wins (an `export ` before it is allowed), a quoted value is what lies between its quotes, and an unquoted one ends at a ` #` comment, trailing
# blanks dropped. Nothing when the file or the name is not there; an empty assignment is the empty value. deploy/doctor.py `dotenv_value` is the same
# reader, and tests/deploy/test_install_script.py runs both on one table of lines.
env_value() {
  [ -f "$1" ] || return 0
  awk -v name="$2" -v q="'" '
    { line = $0; sub(/\r$/, "", line); sub(/^[ \t]*(export[ \t]+)?/, "", line) }
    index(line, name "=") == 1 { value = substr(line, length(name) + 2); seen = 1 }
    END {
      if (!seen) exit
      sub(/^[ \t]+/, "", value)
      first = substr(value, 1, 1)
      if (first == "\"" || first == q) {
        rest = substr(value, 2); end = index(rest, first)
        value = end ? substr(rest, 1, end - 1) : rest
      } else {
        if (value ~ /^#/) value = ""
        else if (match(value, /[ \t]#/)) value = substr(value, 1, RSTART - 1)
        sub(/[ \t]+$/, "", value)
      }
      print value
    }' "$1"
}

# Whether the file `$1` assigns `$2` at all, an empty value included (`env_value` says only what the value is).
env_assigns() {
  [ -f "$1" ] && awk -v name="$2" '{ sub(/^[ \t]*(export[ \t]+)?/, "") } index($0, name "=") == 1 { found = 1 } END { exit !found }' "$1"
}

# The compose project this run is, as compose names it: COMPOSE_PROJECT_NAME from the environment, else the one `.env` in `$1` (default: here) sets,
# else the compose file's own name. A stack named only in `.env` is that stack, whether or not the variable is exported.
compose_project() {
  local name="${COMPOSE_PROJECT_NAME:-}"
  [ -n "$name" ] || name="$(env_value "${1:-.}/.env" COMPOSE_PROJECT_NAME)"
  printf '%s' "${name:-$DEFAULT_PROJECT}"
}

# ---------------------------------------------------------------- where the install is
# A checkout, or a release's directory: both hold the compose file and the scripts.
is_checkout() { [ -f "$1/docker-compose.yml" ] && [ -f "$1/deploy/mint-secrets.sh" ]; }
# A release's directory says so in `VERSION`; a checkout has a `.git` and no such file.
is_release_dir() { [ -f "$1/VERSION" ] && [ ! -e "$1/.git" ]; }

# Where the install is. `install` as the first argument lets a missing one be made: cloned from OPENASSIST_REPO_URL, else
# downloaded as a release (the version baked into this file, or OPENASSIST_VERSION); `doctor` and `update` never make one.
find_checkout() {
  local here="" dir
  # Piped into bash (`curl ... | bash`) there is no script file, so BASH_SOURCE names no checkout.
  if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  fi
  if [ -n "$here" ] && is_checkout "$here"; then echo "$here"; return 0; fi
  if is_checkout "$PWD"; then echo "$PWD"; return 0; fi
  # A clone lands in ./openassist, as it always did; a release in ~/openassist.
  if [ -n "${OPENASSIST_DIR:-}" ]; then dir="$OPENASSIST_DIR"
  elif is_checkout "$PWD/openassist"; then dir="$PWD/openassist"
  elif [ -n "${HOME:-}" ] && is_checkout "$HOME/openassist"; then dir="$HOME/openassist"
  elif [ -n "${OPENASSIST_REPO_URL:-}" ]; then dir="$PWD/openassist"
  else dir="${HOME:-$PWD}/openassist"; fi
  if is_checkout "$dir"; then echo "$dir"; return 0; fi
  if [ -e "$dir" ]; then
    die "$dir exists and is not an OpenAssist checkout" "set OPENASSIST_DIR to an empty or absent directory"
  fi
  if [ "${1:-}" = install ] && [ -n "${OPENASSIST_REPO_URL:-}" ]; then
    command -v git >/dev/null 2>&1 || die "git is not installed" "install git, then run this again"
    git clone --depth 1 "$OPENASSIST_REPO_URL" "$dir" >&2 || die "git clone $OPENASSIST_REPO_URL failed" "check the url and your network"
    echo "$dir"
    return 0
  fi
  if [ "${1:-}" = install ]; then
    local want
    want="$(release_wanted)"
    if [ -n "$want" ]; then release_install "$want" "$dir"; echo "$dir"; return 0; fi
  fi
  die "not inside an OpenAssist checkout, and no repository to clone" \
    "install a release: curl -fsSL $RELEASE_BASE/latest/download/install.sh | bash; or clone the repository and run ./install.sh inside it, or set OPENASSIST_REPO_URL=<its git url>"
}

# ---------------------------------------------------------------- a release instead of a checkout
# A release is the bundle `openassist-X.Y.Z.tar.gz` (deploy/release_bundle.py): the compose file with every image pinned by digest, this
# script, and the few files the stack reads at run time. It is checked against the release's SHA256SUMS before anything is unpacked. That
# catches a damaged or swapped download, not a release made by someone else: `gh attestation verify` does that (docs/maintainers/releasing.md).

valid_version() { printf '%s\n' "$1" | grep -Eq '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-rc\.[1-9][0-9]*)?$'; }

# The version this run installs, without a `v`: OPENASSIST_VERSION, else the one baked into this file. Empty in a checkout's copy.
release_wanted() {
  local v="${OPENASSIST_VERSION:-$RELEASE_VERSION}"
  v="${v#v}"
  if [ -n "$v" ] && ! valid_version "$v"; then
    die "OPENASSIST_VERSION=$v is not a release version" "name one as X.Y.Z or X.Y.Z-rc.N, for example 0.2.0"
  fi
  printf '%s' "$v"
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | awk '{print $1}'
  else die "neither sha256sum nor shasum is installed, so the download cannot be checked" "install coreutils, then run this again"; fi
}

# `curl -f` makes an HTTP error a failure, `-L` follows GitHub's redirect from `latest` to the release.
download() { curl -fsSL --retry 2 --connect-timeout 20 -o "$2" "$1"; }

# What an exit leaves behind: the download's folder, and a directory made for a release that did not finish.
RELEASE_TMP=""
RELEASE_PARTIAL=""
release_cleanup() {
  if [ -n "$RELEASE_TMP" ]; then rm -rf "$RELEASE_TMP"; fi
  if [ -n "$RELEASE_PARTIAL" ]; then rm -rf "$RELEASE_PARTIAL"; fi
}

# Release $1 downloaded, checked and unpacked into the new directory $2: its files (the bundle's one top directory stripped) and
# `.release-files`, their list, which is what a later update replaces or removes.
release_fetch() {
  local version="$1" dest="$2" base asset top want got member
  command -v curl >/dev/null 2>&1 || die "curl is not installed" "install curl, then run this again"
  command -v tar >/dev/null 2>&1 || die "tar is not installed" "install tar, then run this again"
  asset="openassist-$version.tar.gz"
  top="openassist-$version"
  base="$RELEASE_BASE/download/v$version"
  RELEASE_TMP="$(mktemp -d "${TMPDIR:-/tmp}/openassist-release.XXXXXX")" || die "could not make a temporary directory" "check TMPDIR"
  trap release_cleanup EXIT
  download "$base/SHA256SUMS" "$RELEASE_TMP/SHA256SUMS" \
    || die "could not download $base/SHA256SUMS" "is $version a release? $RELEASE_BASE lists them; check your network"
  want="$(awk -v name="$asset" '$2 == name || $2 == "*" name { print $1 }' "$RELEASE_TMP/SHA256SUMS" | head -n 1)"
  printf '%s\n' "$want" | grep -Eq '^[0-9a-f]{64}$' \
    || die "SHA256SUMS does not list $asset" "is $version a release? $RELEASE_BASE lists them"
  echo "  downloading $asset" >&2
  download "$base/$asset" "$RELEASE_TMP/$asset" || die "could not download $base/$asset" "check your network, then run this again"
  got="$(sha256_of "$RELEASE_TMP/$asset")"
  [ "$got" = "$want" ] || die "$asset does not match SHA256SUMS" \
    "run this again; if it fails again do not use the file: report it (SECURITY.md in the repository)"
  say OK "$asset matches SHA256SUMS" >&2
  tar -tzf "$RELEASE_TMP/$asset" > "$RELEASE_TMP/members" || die "$asset is not a readable archive" "run this again"
  # Every member sits in the one top directory: none is absolute and none climbs out of it.
  while IFS= read -r member; do
    case "$member" in
      *..*) die "$asset holds a member that climbs out of its directory: $member" "do not use it: report it (SECURITY.md in the repository)" ;;
      "$top"/*) ;;
      *) die "$asset holds a member outside $top/: $member" "do not use it: report it (SECURITY.md in the repository)" ;;
    esac
  done < "$RELEASE_TMP/members"
  # Only regular files and directories: a link or a device could point a file the install writes (.env) outside it.
  # The listing's first column is the type (GNU tar and bsdtar alike); a hard link may show as `-` but says `link to`.
  tar -tvzf "$RELEASE_TMP/$asset" > "$RELEASE_TMP/listing" || die "$asset is not a readable archive" "run this again"
  if grep -qv '^[-d]' "$RELEASE_TMP/listing" || grep -qE ' link to | -> ' "$RELEASE_TMP/listing"; then
    die "$asset holds a link or a special file" "do not use it: report it (SECURITY.md in the repository)"
  fi
  RELEASE_PARTIAL="$dest"
  mkdir -p "$dest" || die "could not make $dest" "check the path and its permissions"
  tar -xzf "$RELEASE_TMP/$asset" -C "$dest" --strip-components=1 || die "could not unpack $asset into $dest" "check the free space and permissions"
  [ "$(tr -d '[:space:]' < "$dest/VERSION" 2>/dev/null)" = "$version" ] || die "$asset is not release $version's bundle" "do not use it: report it"
  is_checkout "$dest" || die "$asset has no compose file and scripts" "do not use it: report it"
  [ -z "$(find "$dest" ! -type f ! -type d -print -quit)" ] && [ -z "$(find "$dest" -type f -links +1 -print -quit)" ] \
    || die "$asset unpacked a link or a special file" "do not use it: report it (SECURITY.md in the repository)"
  # `.release-files` is one name a line: a name with a line break in it would read as two, one of them any path at all.
  local nl=$'\n' cr=$'\r'
  [ -z "$(find "$dest" \( -name "*$nl*" -o -name "*$cr*" \) -print -quit)" ] \
    || die "$asset holds a file whose name has a line break" "do not use it: report it (SECURITY.md in the repository)"
  (cd "$dest" && find . -type f | sed 's|^\./||' | LC_ALL=C sort) > "$RELEASE_TMP/files"
  cp "$RELEASE_TMP/files" "$dest/.release-files"
  RELEASE_PARTIAL=""
  rm -rf "$RELEASE_TMP"
  RELEASE_TMP=""
}

# How to move a release directory to release $1 by hand. The bundle holds no .env and the data lives in Docker volumes,
# so unpacking it over this directory keeps both.
update_by_hand() {
  local base="$RELEASE_BASE/download/v$1" bundle="openassist-$1.tar.gz" check="sha256sum -c -"
  [ "$(uname -s)" = Darwin ] && check="shasum -a 256 -c -"
  printf '%s' "OPENASSIST_PROJECT=$(compose_project) ./deploy/backup.sh < passphrase.txt "
  printf '%s' "&& curl -fsSLO $base/$bundle && curl -fsSL $base/SHA256SUMS | grep ' $bundle\$' | $check "
  printf '%s' "&& tar -xzf $bundle --strip-components=1 && ./install.sh"
}

# A first install: release $1 into the directory $2, which does not exist yet.
release_install() {
  local version="$1" dir="$2" stage
  echo "  installing release $version into $dir" >&2
  mkdir -p "$(dirname "$dir")" || die "could not make $(dirname "$dir")" "check the path and its permissions"
  stage="$dir.partial.$$"
  rm -rf "$stage"
  release_fetch "$version" "$stage"
  mv "$stage" "$dir" || die "could not move the release into $dir" "check the path and its permissions"
  RELEASE_PARTIAL=""
}

# The newest release that is not a pre-release: GitHub's `latest` names it, and its SHA256SUMS names the bundle, so the version is read from there.
release_latest() {
  local sums
  sums="$(mktemp "${TMPDIR:-/tmp}/openassist-latest.XXXXXX")" || die "could not make a temporary file" "check TMPDIR"
  download "$RELEASE_BASE/latest/download/SHA256SUMS" "$sums" || { rm -f "$sums"; die "could not look up the newest release" \
    "check your network, or name a version: OPENASSIST_VERSION=X.Y.Z ./install.sh update"; }
  sed -n 's/^[0-9a-f]\{64\}  *\**openassist-\(.*\)\.tar\.gz$/\1/p' "$sums" | head -n 1
  rm -f "$sums"
}

# A version as digits that sort as SemVer does: major, minor, patch, then the release candidate's number, a release after its candidates.
version_key() {
  local v="$1" rc=999999 a b c
  case "$v" in *-rc.*) rc="${v##*-rc.}"; v="${v%%-rc.*}" ;; esac
  IFS=. read -r a b c <<EOF
$v
EOF
  printf '%06d%06d%06d%06d' "$a" "$b" "$c" "$rc"
}
version_lt() { local x y; x="$(version_key "$1")"; y="$(version_key "$2")"; [[ "$x" < "$y" ]]; }

# Puts the release unpacked in $1 into the current directory: each of its files by rename, so the script that is running is never
# rewritten in place; then removes what the release now here had and $1 does not. `.release-files` is each release's list.
release_put() {
  local src="$1" f
  [ -f "$src/.release-files" ] || return 1
  # Every name stays inside this directory, whatever wrote the list.
  ! grep -qE '^/|(^|/)\.\.(/|$)' "$src/.release-files" || return 1
  while IFS= read -r f; do
    mkdir -p "$(dirname "$f")" && cp -p "$src/$f" "$f.new.$$" && mv -f "$f.new.$$" "$f" || return 1
  done < "$src/.release-files"
  if [ -f .release-files ]; then
    while IFS= read -r f; do
      grep -qxF -- "$f" "$src/.release-files" || rm -f "$f"
    done < .release-files
  fi
  cp -p "$src/.release-files" .release-files.new.$$ && mv -f .release-files.new.$$ .release-files
}

# Whether $1 and every folder above it inside this directory are no link: a write or a removal through a link lands outside.
plain_path() {
  local d="$1"
  while :; do
    [ ! -L "$d" ] || return 1
    case "$d" in */*) d="${d%/*}" ;; *) return 0 ;; esac
  done
}

# Prints the first path that makes putting release $1 here unsafe and returns 1, or returns 0: a link on the way to any
# file it writes or removes, a folder it needs that is a file, or a file only $1 has that is here already (the owner's own:
# a put would overwrite it). So a put changes only files of the two releases, and a rollback removes only what it made.
release_clash() {
  local src="$1" f d
  while IFS= read -r f; do
    plain_path "$f" || { printf '%s' "$f"; return 1; }
    d="$f"
    while case "$d" in */*) d="${d%/*}" ;; *) false ;; esac; do
      [ ! -e "$d" ] || [ -d "$d" ] || { printf '%s' "$d"; return 1; }
    done
    if [ -e "$f" ] && ! { [ -f .release-files ] && grep -qxF -- "$f" .release-files; }; then printf '%s' "$f"; return 1; fi
  done < "$src/.release-files"
  if [ -f .release-files ]; then
    while IFS= read -r f; do plain_path "$f" || { printf '%s' "$f"; return 1; }; done < .release-files
  fi
}

# Removes each file release $1 lists that release $2 does not: what a put of $1 that stopped partway may have added
# (release_clash ran first, so none of them was here before it).
release_drop_new() {
  local f
  while IFS= read -r f; do
    grep -qxF -- "$f" "$2/.release-files" || rm -f "$f"
  done < "$1/.release-files"
}

# Keeps the release that is here in `.release-previous`, laid out as a release is, for a rollback to `release_put`.
release_keep() {
  local f
  rm -rf .release-previous && mkdir .release-previous || return 1
  cp -p .release-files .release-previous/.release-files || return 1
  while IFS= read -r f; do
    mkdir -p ".release-previous/$(dirname "$f")" && cp -p "$f" ".release-previous/$f" || return 1
  done < .release-files
}

# The images a release runs are named by digest in the compose file. The scripts under deploy/ (the doctor, backup and restore, the key
# derivation) use the names a source build makes, so each pulled image is also tagged `<name>:local`.
# Those names belong to the whole engine, not to one project, so a tag that a running container of ANOTHER project was made from, and that
# would point at a different image, is left where it is. Naming the scripts' image per project instead would mean threading a name through
# every one of them; leaving the tag costs only that the helpers run with the image the other stack runs, until it stops.
alias_images() {
  local pairs name ref held
  pairs="$(sed -n 's#^    image: \(ghcr\.io/[^/]*/\([a-z0-9-]*\)@sha256:[0-9a-f]\{64\}\)[[:space:]]*$#\2 \1#p' docker-compose.yml | sort -u)"
  [ -n "$pairs" ] || return 1
  while read -r name ref; do
    held="$(local_tag_held_by "$name" "$ref")"
    if [ -n "$held" ]; then
      warn "$name:local is the image of a running container of another project ($held), and this release's is a different one, so the tag was not moved" \
        "backup, restore and the doctor use $name:local, so until that stack stops they run its image; stop it, then run this again to move the tag"
      continue
    fi
    docker tag "$ref" "$name:local" || return 1
  done <<EOF
$pairs
EOF
}

# The running containers of a project other than this one (or of none) made from `$1:local`, when moving that tag to the image `$2` would change
# it: their names, comma-separated. Nothing when the tag is absent, already is `$2`, or no other project runs it.
local_tag_held_by() {
  local have want
  have="$(docker image inspect --format '{{.Id}}' "$1:local" 2>/dev/null)" || return 0
  want="$(docker image inspect --format '{{.Id}}' "$2" 2>/dev/null)" || return 0
  [ "$have" != "$want" ] || return 0
  docker ps --filter "ancestor=$1:local" --format '{{.Names}} {{.Label "com.docker.compose.project"}}' 2>/dev/null \
    | awk -v me="$(compose_project)" 'NF && $2 != me { printf "%s%s", sep, $1; sep = ", " }' || true
}

# ---------------------------------------------------------------- the checks
check_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    if is_mac; then die "Docker is not installed" "install Docker Desktop (docker.com) or OrbStack (orbstack.dev)"; fi
    die "Docker is not installed" "install Docker Engine: https://docs.docker.com/engine/install/"
  fi
  local err
  if ! err="$(docker info --format '{{.ServerVersion}}' 2>&1)"; then
    if is_mac; then die "Docker is not running" "start Docker Desktop or OrbStack, wait until it says running, then run this again"; fi
    case "$err" in
      *"permission denied"*) die "this user cannot reach Docker" "sudo usermod -aG docker \$USER, then log out and in again" ;;
      *) die "Docker is not running" "sudo systemctl start docker" ;;
    esac
  fi
  say OK "Docker engine $err"
  local compose
  if ! compose="$(docker compose version --short 2>/dev/null)"; then
    die "Docker Compose v2 is missing (\`docker compose\`; the old docker-compose v1 is not enough)" \
      "install the Compose plugin: https://docs.docker.com/compose/install/linux/"
  fi
  compose="${compose#v}"
  local major minor
  major="${compose%%.*}"; minor="${compose#*.}"; minor="${minor%%.*}"
  if [ "${major:-0}" -lt 2 ] || { [ "$major" -eq 2 ] && [ "${minor:-0}" -lt "$COMPOSE_MIN_MINOR" ]; }; then
    die "Docker Compose $compose is too old" "upgrade Docker or its Compose plugin to 2.$COMPOSE_MIN_MINOR or later"
  fi
  say OK "Docker Compose $compose"
}

check_memory() {
  local bytes where gib=$((1024 * 1024 * 1024))
  bytes="$(docker info --format '{{.MemTotal}}')"
  if is_mac; then where="Docker Desktop: Settings > Resources > Memory; OrbStack: Settings > System > Memory limit"
  else where="close other programs or add memory to this machine"; fi
  # Nine tenths of the floor: a VM given 8 GiB reports about 7.7 to the containers.
  if [ "$bytes" -lt $((MEM_FAIL_GIB * gib * 9 / 10)) ]; then
    die "Docker has $(as_gib "$bytes") GiB of memory; OpenAssist needs ${MEM_FAIL_GIB}" "give Docker ${MEM_WARN_GIB} GiB ($where)"
  fi
  if [ "$bytes" -lt $((MEM_WARN_GIB * gib * 9 / 10)) ]; then
    warn "Docker has $(as_gib "$bytes") GiB of memory; ${MEM_WARN_GIB} is comfortable" "$where"
  else
    say OK "Docker has $(as_gib "$bytes") GiB of memory"
  fi
}

check_disk() {
  # Docker's own disk where it is on this machine (Engine); on a Mac the VM's disk image grows on the home disk.
  local where free_kb
  where="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
  if is_mac || [ ! -d "$where" ]; then where="$HOME"; fi
  free_kb="$(df -Pk "$where" | awk 'NR==2 {print $4}')"
  local gib=$((free_kb / 1024 / 1024))
  if [ "$gib" -lt "$DISK_FAIL_GIB" ]; then
    die "${gib} GiB free on the disk holding $where; the build needs ${DISK_FAIL_GIB}" \
      "free some space (docker system prune removes unused images; never add --volumes)"
  fi
  if [ "$gib" -lt "$DISK_WARN_GIB" ]; then
    warn "${gib} GiB free on the disk holding $where" "docker system prune (never add --volumes)"
  else
    say OK "${gib} GiB free on the disk holding $where"
  fi
}

port_in_use() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

# The first of the twenty ports after $1 that nothing answers on: the one the fix for a taken port offers. Nothing when all are taken.
next_free_port() {
  local p=$(($1 + 1)) end=$(($1 + 20))
  while [ "$p" -le "$end" ] && [ "$p" -le 65535 ]; do
    if ! port_in_use "$p"; then echo "$p"; return 0; fi
    p=$((p + 1))
  done
}

# The words that make a command the owner is told to run reach this stack and not the default one: `COMPOSE_PROJECT_NAME=<name> ` before
# an install.sh command, `-p <name> ` after `docker compose`. Both are empty for the default project, which `.env` may name as well as the environment.
project_env()  { local p; p="$(compose_project)"; [ "$p" = "$DEFAULT_PROJECT" ] || printf 'COMPOSE_PROJECT_NAME=%s ' "$p"; }
project_flag() { local p; p="$(compose_project)"; [ "$p" = "$DEFAULT_PROJECT" ] || printf -- '-p %s ' "$p"; }

# The console already running on this port is no conflict; one running on another is moving to this one, which must be free.
check_port() {
  local other fix published=""
  if [ -n "$(docker compose ps --status running -q console 2>/dev/null)" ]; then
    published="$(docker compose port console 8080 2>/dev/null | awk -F: 'NR == 1 { print $NF }' || true)"
    [ -n "$published" ] || published="$PORT"   # compose could not say: the old reading, that the running console holds it
  else
    published="none"
  fi
  if [ "$published" = "$PORT" ]; then
    say OK "port $PORT is this install's console, already running"
  elif port_in_use "$PORT"; then
    fix="stop it (lsof -nP -iTCP:$PORT -sTCP:LISTEN names it), then run this again"
    other="$(next_free_port "$PORT")"
    if [ -n "$other" ]; then
      fix="$fix; or leave it and publish the console on $other: $(project_env)OPENASSIST_PORT=$other ./install.sh (in $PWD)"
    else
      fix="$fix; or pick a free port: $(project_env)OPENASSIST_PORT=<port> ./install.sh (in $PWD)"
    fi
    die "port $PORT is in use by another program" "$fix"
  else
    say OK "port $PORT is free"
  fi
}

# ---------------------------------------------------------------- the steps
# Sets PORT, the console's published port: OPENASSIST_PORT from the environment, else the one a previous run kept in `.env`, else the
# default. A value that is not a port number stops the install here, before compose is handed it.
resolve_port() {
  local want="${OPENASSIST_PORT:-}"
  [ -n "$want" ] || want="$(env_value "$1/.env" OPENASSIST_PORT)"
  [ -n "$want" ] || return 0
  local ok=1
  case "$want" in *[!0-9]*|0*|??????*) ok=0 ;; esac
  { [ "$ok" -eq 1 ] && [ "$want" -le 65535 ]; } \
    || die "OPENASSIST_PORT=$want is not a port number" "name one from 1 to 65535, for example OPENASSIST_PORT=8081 ./install.sh"
  PORT="$want"
}

# A port named in the environment goes into `.env` once the port is known to be free, where compose and every later run (the doctor, an update)
# read it; the default is never written. The environment's choice replaces an older line, so naming another port moves the console.
settle_port() {
  local env_file="$1/.env" have
  [ -n "${OPENASSIST_PORT:-}" ] || return 0
  have="$(env_value "$env_file" OPENASSIST_PORT)"
  [ "$have" != "$PORT" ] || return 0
  # Every assignment goes before the new one is written, an empty `OPENASSIST_PORT=` too: two lines are two answers.
  if env_assigns "$env_file" OPENASSIST_PORT; then
    drop_env_line "$env_file" OPENASSIST_PORT || die "could not replace OPENASSIST_PORT in .env" "edit .env to say OPENASSIST_PORT=$PORT, then run this again"
  fi
  [ "$PORT" = "$DEFAULT_PORT" ] || { append_line "OPENASSIST_PORT=$PORT" "$env_file"; say OK "OPENASSIST_PORT=$PORT written to .env"; }
}

# A project named in the environment goes into `.env` as the port does: without the line a plain `docker compose` in this folder is the DEFAULT project on this
# stack's port and home. Never the default, nor a name compose would refuse. A folder that is already another project's, by its `.env` or by the
# containers started from it, keeps its plain commands: the line would turn them on this stack.
settle_project() {
  local env_file="$1/.env" name="${COMPOSE_PROJECT_NAME:-}" have other
  local ok=abcdefghijklmnopqrstuvwxyz0123456789_-   # spelled out: in some locales `a-z` takes capitals too
  have="$(env_value "$env_file" COMPOSE_PROJECT_NAME)"
  case "$name" in ""|[_-]*|*[!$ok]*) return 0 ;; esac
  [ "$name" != "${have:-$DEFAULT_PROJECT}" ] || return 0
  other="$have"
  [ -n "$other" ] || other="$(docker ps -a --filter "label=com.docker.compose.project.working_dir=$1" \
    --format '{{.Label "com.docker.compose.project"}}' 2>/dev/null | grep -vxF -- "$name" | head -n 1 || true)"
  if [ -n "$other" ]; then
    warn "this folder is the project $other's, so .env was not changed to say $name" \
      "give $name a folder of its own, or name it on every command: docker compose -p $name ..., COMPOSE_PROJECT_NAME=$name ./install.sh ..."
    return 0
  fi
  if env_assigns "$env_file" COMPOSE_PROJECT_NAME; then drop_env_line "$env_file" COMPOSE_PROJECT_NAME || return 0; fi
  append_line "COMPOSE_PROJECT_NAME=$name" "$env_file"
  say OK "COMPOSE_PROJECT_NAME=$name written to .env"
}

# `OPENASSIST_HOME` belongs in `.env`, where compose and every later run read it. Exported to
# mint-secrets.sh it would count as a one-off choice, and the exec public key would never be written.
settle_home() {
  local env_file="$1/.env" have=""
  [ -n "${OPENASSIST_HOME:-}" ] || return 0
  have="$(env_value "$env_file" OPENASSIST_HOME)"
  if [ -z "$have" ]; then
    append_line "OPENASSIST_HOME=$OPENASSIST_HOME" "$env_file"
    say OK "OPENASSIST_HOME=$OPENASSIST_HOME written to .env"
  elif [ "$have" != "$OPENASSIST_HOME" ]; then
    die "this checkout already keeps its state in $have, not $OPENASSIST_HOME" \
      "unset OPENASSIST_HOME, or edit .env if you mean to move the install"
  fi
  unset OPENASSIST_HOME
}

# 0 minted; 1 every file written but no exec public key yet (mint-secrets.sh exits 3: no image yet to derive it, and in a release uv has no project to run in);
# anything else stops the install.
# The first attempt (`first`) runs before the build: on exit 3 its FAILED lines are expected, so they become one note.
mint() {
  local out rc=0
  out="$(env -u OPENASSIST_HOME bash deploy/mint-secrets.sh 2>&1)" || rc=$?
  if [ "$rc" -eq 3 ] && [ "${1:-}" = first ]; then
    out="$(printf '%s\n' "$out" | grep -v FAILED || true)"
    out="$out
note     the image derives the runner's key, once its images are ready"
  fi
  printf '%s\n' "$out" | sed 's/^ */        /'
  [ "$rc" -eq 0 ] && return 0
  [ "$rc" -eq 3 ] && return 1
  die "minting the services' bearers failed (exit $rc)"
}

# NO LINE WITHOUT uv: the install does not need it (the image derives the runner's key, and the README names uv only for checking a plugin
# you wrote), so a missing uv is not a warning, and a warning printed on every run is one a newcomer learns to skip.
check_uv() {
  if command -v uv >/dev/null 2>&1; then
    say OK "uv $(uv --version 2>/dev/null | awk '{print $2}')"
  fi
}

# What `host.docker.internal` means inside a container on THIS engine: 192.168.65.254 on Docker
# Desktop, 172.17.0.1 on Docker Engine, 0.250.250.254 on OrbStack. The vault's proxy maps the name
# to it and allows that one address (docker-compose.yml, `smokescreen`). A value already in `.env`
# is kept: it was set by hand.
settle_host_ip() {
  local env_file="$1/.env" have ip
  have="$(env_value "$env_file" OPENASSIST_MACHINE_HOST_IP)"
  ip="$(docker run --rm --pull never --network none --add-host host.docker.internal:host-gateway \
        openassist:local python -c "import socket; print(socket.gethostbyname('host.docker.internal'))" 2>/dev/null \
        | tail -n 1 || true)"
  # Only an IPv4 address goes into `.env` (deploy/doctor.py reads the engine's answer the same way).
  printf '%s' "$ip" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' || ip=""
  if [ -n "$have" ]; then
    if [ -n "$ip" ] && [ "$ip" != "$have" ]; then
      warn "keeping OPENASSIST_MACHINE_HOST_IP=$have from .env; this engine's host is $ip" \
        "delete that line from .env and run this again if Ollama on this machine is refused"
    else
      say OK "the host's address for local models: $have"
    fi
  elif [ -n "$ip" ]; then
    append_line "OPENASSIST_MACHINE_HOST_IP=$ip" "$env_file"
    say OK "the host's address for local models: $ip (written to .env)"
  else
    warn "could not ask the engine for the host's address; local models assume Docker Desktop's" \
      "set OPENASSIST_MACHINE_HOST_IP in .env to what host.docker.internal resolves to in a container"
  fi
}

# Appends one line to a file, first ending its last line when a hand edit left it open: else the two join into one (`LAST=1NAME=…`), and
# the next run, finding no `NAME=` line, appends again. `deploy/mint-secrets.sh` has the same helper: it runs on its own, and this file may
# run piped into bash before any checkout exists to share one from.
append_line() {
  if [ -s "$2" ] && [ -n "$(tail -c 1 "$2")" ]; then printf '\n' >> "$2"; fi
  printf '%s\n' "$1" >> "$2"
}

# Removes every `$2=` line (indented, or after `export`, too) from the file `$1`, or leaves it byte for byte as it was and says so (status 1). The new file is written beside
# the old one as a copy of it (`cp -p`, so a 0600 `.env` stays 0600) and renamed over it only when grep finished: its exit 1 (no line left)
# is success, anything else (a full disk, an unreadable file) is not, and neither is an empty result from a file that had other lines.
drop_env_line() {
  local file="$1" name="$2" tmp="$1.tmp.$$" rc=0
  if cp -p "$file" "$tmp" 2>/dev/null; then
    grep -v -e "^[[:space:]]*$name=" -e "^[[:space:]]*export[[:space:]]\{1,\}$name=" "$file" > "$tmp" 2>/dev/null || rc=$?
  else
    rc=2
  fi
  if [ "$rc" -le 1 ] && { [ "$rc" -eq 1 ] || [ -s "$tmp" ]; } && mv "$tmp" "$file"; then
    return 0
  fi
  rm -f "$tmp"
  warn "could not rewrite $file to drop $name; it was left as it was" "remove the $name line from it by hand"
  return 1
}

# Whether `docker` here talks to an engine on another machine: a DOCKER_HOST that is not a socket, or else a context picked with
# `docker context use` (or DOCKER_CONTEXT) whose endpoint is not one. DOCKER_HOST outranks the context, as it does for docker itself. A context
# that cannot be read is the local engine: the default context is this machine's socket.
remote_engine() {
  local host="${DOCKER_HOST:-}"
  [ -n "$host" ] || host="$(docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null || true)"
  case "$host" in ""|unix://*) return 1 ;; *) return 0 ;; esac
}

# Says whether an Ollama is already running on this machine. It names what is there and never what the install did: the install does not
# install or start Ollama, and loads no model; the console finds one that is running. `deploy/doctor.py` says whether the containers reach it.
note_ollama() {
  local port
  command -v curl >/dev/null 2>&1 || return 0
  # The port compose reads: the environment first, then `.env` (quotes and an inline comment dropped); anything but digits is the default.
  port="${OPENASSIST_OLLAMA_PORT:-$(sed -n 's/^OPENASSIST_OLLAMA_PORT=//p' "$1/.env" 2>/dev/null | sed "s/[[:space:]]#.*//; s/[\"']//g; s/[[:space:]]//g" | head -n 1 || true)}"
  case "$port" in ""|*[!0-9]*) port=11434 ;; esac
  if curl -fsS --max-time 2 "http://127.0.0.1:$port/api/version" >/dev/null 2>&1; then
    say OK "found Ollama running on this machine at 127.0.0.1:$port (the install did not start it and loads no model)"
  else
    say note "no Ollama answered on 127.0.0.1:$port; if it listens on the Docker bridge instead, the doctor checks it after the start. The install adds none"
  fi
}

# The Docker bridge's gateway, kept in `.env` as OPENASSIST_OLLAMA_BIND_IP ONLY WHEN it is the host address above: then it is where Ollama on
# this machine must listen, and the console names it in that fix (core/inference/ollama_reach.py). Docker Engine on this machine only: on a
# Mac, Docker Desktop or a remote engine the line is removed, so no other address reaches the sentence. Rewritten each run, since it is derived.
settle_bridge_ip() {
  local env_file="$1/.env" host="" gateways="" have want=""
  have="$(env_value "$env_file" OPENASSIST_OLLAMA_BIND_IP)"
  if ! is_mac && ! remote_engine \
     && ! docker info --format '{{.OperatingSystem}}' 2>/dev/null | grep -q "Docker Desktop"; then
    host="$(env_value "$env_file" OPENASSIST_MACHINE_HOST_IP)"
    gateways="$(docker network inspect bridge --format '{{range .IPAM.Config}}{{.Gateway}} {{end}}' 2>/dev/null || true)"
    case " $gateways " in *" $host "*) [ -z "$host" ] || want="$host" ;; esac
  fi
  [ "$want" = "$have" ] && return 0
  if [ -n "$have" ]; then
    drop_env_line "$env_file" OPENASSIST_OLLAMA_BIND_IP || return 0
  fi
  if [ -n "$want" ]; then
    append_line "OPENASSIST_OLLAMA_BIND_IP=$want" "$env_file"
    say OK "the Docker bridge, where Ollama on this machine listens: $want (written to .env)"
  fi
}

# The rooms broker reaches the engine through its socket, which Docker Engine gives to the `docker` group: the broker's container user joins
# that group by number (`OPENASSIST_DOCKER_GID`, docker-compose.yml `rooms`). Without it the stack comes up and the console cannot reach rooms.
# Docker Desktop and OrbStack give a container the socket as root's, which the compose file's default (0) already covers, so nothing is
# written there. A value already in `.env` is kept. `$2` is the socket, for tests/deploy/test_install_script.py.
settle_docker_gid() {
  local env_file="$1/.env" sock="${2:-/var/run/docker.sock}" have gid
  is_mac && return 0
  if remote_engine; then
    say OK "docker talks to a remote engine (DOCKER_HOST or docker context use), so this machine's socket group is not written to .env"
    return 0
  fi
  case "$(docker info --format '{{.OperatingSystem}}' 2>/dev/null || true)" in *"Docker Desktop"*) return 0 ;; esac
  [ -e "$sock" ] || return 0
  have="$(env_value "$env_file" OPENASSIST_DOCKER_GID)"
  gid="$(stat -c %g "$sock" 2>/dev/null || true)"
  printf '%s' "$gid" | grep -Eq '^[0-9]+$' || gid=""
  if [ -n "$have" ]; then
    if [ -n "$gid" ] && [ "$gid" != "$have" ]; then
      warn "keeping OPENASSIST_DOCKER_GID=$have from .env; the Docker socket's group is $gid" \
        "delete that line from .env and run this again if connectors cannot start"
    else
      say OK "the Docker socket's group for connectors: $have"
    fi
  elif [ -n "$gid" ]; then
    append_line "OPENASSIST_DOCKER_GID=$gid" "$env_file"
    say OK "the Docker socket's group for connectors: $gid (written to .env)"
  else
    warn "could not read the Docker socket's group; connectors will not start" \
      "echo \"OPENASSIST_DOCKER_GID=\$(stat -c %g $sock)\" >> .env, then run this again"
  fi
}

# The zone this machine keeps time in, as an IANA name (`Area/City`), read the way the system says it and never with sudo: the zoneinfo file `/etc/localtime`
# points at (macOS, and Linux with systemd), else the first line of `/etc/timezone` (Debian, Ubuntu, a container). Nothing when neither says one or the name
# is not shaped like a zone: only letters, digits and `_ + -` in one to three parts, or UTC, so nothing odd reaches `.env`. `$1` and `$2` are the two paths,
# for tests/deploy/test_install_script.py. It never fails: an unreadable file is "nothing".
host_zone() {
  local link="${1:-/etc/localtime}" file="${2:-/etc/timezone}" zone="" target=""
  target="$(readlink "$link" 2>/dev/null || true)"
  case "$target" in */zoneinfo/*) zone="${target#*zoneinfo/}"; zone="${zone#posix/}"; zone="${zone#right/}" ;; esac
  if [ -z "$zone" ] && [ -r "$file" ]; then
    zone="$(head -n 1 "$file" 2>/dev/null | sed 's/^[[:space:]]*//; s/[[:space:]]*$//' || true)"
  fi
  zone_name "$zone" || zone=""
  printf '%s' "$zone"
}

# Whether `$1` is shaped like a time zone name (`host_zone`): `UTC`, or `Area/City` with a third part allowed (`America/Argentina/Salta`).
zone_name() {
  printf '%s' "$1" | grep -Eq '^([A-Za-z]{2,10}|[A-Za-z]{2,10}/[A-Za-z0-9_+-]{1,40}(/[A-Za-z0-9_+-]{1,40})?)$'
}

# OPENASSIST_TZ is the zone a new install keeps time in until its owner picks one in Settings; without it a new task runs in UTC, a morning task hours off.
# The environment's value (the owner's word) is written to `.env`, replacing what was there; else a value already in `.env` is kept; else this machine's
# zone (`host_zone`) is written. Never fails the install: a zone that cannot be read is said in a line, and the first-run steps take this browser's zone
# when the owner has chosen none. `$2` and `$3` are `host_zone`'s paths, for tests/deploy/test_install_script.py.
settle_tz() {
  local env_file="$1/.env" have want="${OPENASSIST_TZ:-}"
  have="$(env_value "$env_file" OPENASSIST_TZ)"
  if [ -n "$want" ]; then
    zone_name "$want" || { warn "OPENASSIST_TZ=$want is not a time zone name, so it is not used" "name one like Europe/London, then run this again"; return 0; }
  elif [ -n "$have" ]; then
    say OK "time zone for new tasks: $have (from .env)"
    return 0
  else
    want="$(host_zone "${2:-}" "${3:-}")"
    [ -n "$want" ] || { say note "this machine's time zone could not be read; the first-run steps use this browser's"; return 0; }
  fi
  if [ "$want" = "$have" ]; then
    say OK "time zone for new tasks: $want"
    return 0
  fi
  if [ -n "$have" ]; then
    drop_env_line "$env_file" OPENASSIST_TZ || return 0
  fi
  append_line "OPENASSIST_TZ=$want" "$env_file"
  say OK "time zone for new tasks: $want (written to .env; Settings › You changes it)"
}

# ONE SERVICE PER IMAGE. Compose labels an image with the service that built it, so eight services building openassist:local race for
# the tag and an unchanged tree gets a new image id, which restarts every container on a rerun. For the same reason, no provenance
# attestation: it carries the build's time. tests/deploy/test_install_script.py holds that these three cover every image the compose file
# builds. `$1` may be `OPENASSIST_EXEC_PUBLIC_KEY=`: before the key is derived, compose warns for every service that names it, and the build uses none.
build_images() {
  # shellcheck disable=SC2086  # $1 is one optional NAME= word or nothing: quoted, an empty one would be a bad env argument
  env ${1:-} BUILDX_NO_DEFAULT_ATTESTATIONS=1 docker compose build console sentinel smokescreen || return 1
}

# COMPOSE'S PROGRESS WHEN NO ONE WATCHES IT. To a pipe or a log file (a script, `| tee`, a CI run) compose prints a line for every layer it pulls and every
# state each container passes through: thousands of lines to scroll past before the line this script says. With no terminal on stdout the pull is told
# `--quiet` and the start `COMPOSE_PROGRESS=quiet`; what this script says, and any error compose raises, is still printed. At a terminal nothing changes.
# Asked once, here: inside `$(...)` fd 1 is the substitution's own pipe, so a `[ -t 1 ]` in these two would say "no terminal" at a terminal too.
if [ -t 1 ]; then STDOUT_IS_TTY=1; else STDOUT_IS_TTY=0; fi
quiet_pull() { [ "$STDOUT_IS_TTY" -eq 1 ] || printf '%s' '--quiet'; }
quiet_up()   { [ "$STDOUT_IS_TTY" -eq 1 ] || printf '%s' 'COMPOSE_PROGRESS=quiet'; }

# A release's counterpart of `build_images`: the same three services, one per image, pulled by the digests the compose file names, then
# tagged the way a build tags them (`alias_images`). `$1` is as for `build_images`.
pull_images() {
  # shellcheck disable=SC2086,SC2046  # $1 is one optional NAME= word or nothing, as in build_images; quiet_pull is one flag or nothing
  env ${1:-} docker compose pull console sentinel smokescreen $(quiet_pull) || return 1
  alias_images || return 1
}

# Docker runs the credential helper its config names (`"credsStore"`) before every pull, a public image's too: one that is not on PATH
# (Docker Desktop's tools folder missing from it, or a switch to OrbStack or Colima that left the setting) fails every pull with
# `docker-credential-<name>: executable file not found`. Said here, before any pull, with its fix.
cred_helper_ok() {
  local cfg="${DOCKER_CONFIG:-$HOME/.docker}/config.json" name
  [ -f "$cfg" ] || return 0
  # Joined onto one line first, so a value on the line after its key is read too.
  name="$(tr -d '\n\r' < "$cfg" | sed -n 's/.*"credsStore"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')"
  if [ -n "$name" ] && ! command -v "docker-credential-$name" >/dev/null 2>&1; then
    die "Docker's config names the credential helper docker-credential-$name, which is not on PATH, so every pull fails" \
      "add Docker Desktop's tools to PATH (export PATH=\"\$PATH:/Applications/Docker.app/Contents/Resources/bin\"), or, if Docker Desktop is not what runs Docker here, remove the \"credsStore\" entry from $cfg (and the comma that joins it, so the file stays valid JSON); then run this again"
  fi
}

# ---------------------------------------------------------------- update
# `./install.sh update [--now]`, in this order (docs/specs/basics-1.md, A): record the commit; once a newer one is known, write the ids of the
# running images beside `.release-previous` (UPDATE_IMAGES_FILE); pull and build while the stack serves; wait until no turn or task runs,
# at most UPDATE_IDLE_MAX_S, then go on anyway (`--now` does not wait: the rows it reads are the agent's, so a compromised agent can delay an update, never stop it); stop the agent
# (its drain: running turns finish or stop with a sentence), then the rest; copy the state database with SQLite's backup call into its own
# volume (`openassist update copy`, 0600, `core/db/update.py`); start and wait for health. A failure after the stop puts back the
# commit, the images and the database copy, carries every approval spent since the copy forward, starts again and names the step that
# failed. Rollback reaches back one update. tests/deploy/test_install_update.py drives it with fake `docker` and `git`.

#: Decision A2 (b): how long an update waits for running turns and tasks before it goes on anyway, and how often it asks.
UPDATE_IDLE_MAX_S=600
UPDATE_IDLE_EVERY_S=10
#: The images the build makes; their ids, as the update starts, are the rollback's target.
UPDATE_IMAGES="openassist openassist-gateway openassist-smokescreen"
#: One line per image, `<name> <image id>`, in the install's folder: the rollback's record. Each id is also tagged `<name>:rollback-<project>`, because
#: an image `:local` has moved off is untagged and `docker image prune` deletes it. The tag carries the project, so a second install on the same engine
#: cannot move it (a bare `:previous` was shared by all). tests/deploy/test_install_update.py holds both.
UPDATE_IMAGES_FILE=".release-previous-images"
# THE VOLUMES A ROLLBACK KNOWS. A new version's start may write only UPDATE_WRITES: `state` (the copy puts it back), `policy` (additive,
# kept), `audit` and the rooms broker's journal `roomslog` (append-only, kept). UPDATE_LEAVES are not migrated by a start and are left as
# they are; UPDATE_DERIVED are sockets and a derived host list, made again at every start. An update whose new compose file names a volume
# in none of the three is refused before anything stops (tests/deploy/test_install_update.py holds the lists to docker-compose.yml).
UPDATE_WRITES="state policy audit roomslog"
UPDATE_LEAVES="memory secrets memwrite anchor fileindex skills documents"
UPDATE_DERIVED="runner hops proxylist"
UPDATE_FROM=""
# 1 in a release's directory (VERSION, no .git): the files come from the release's bundle and the images from a pull, and UPDATE_FROM is the
# version running; in a checkout it is the commit. tests/deploy/test_install_release.py drives that path.
UPDATE_RELEASE=0

# `<base name> <image id>` for each container of project `$1`, newest first: the image a container of THIS project was made from, not what an engine-wide
# name such as `openassist:local` points at now (another install may have moved it). The base name is the reference without registry, tag or digest, so
# `openassist:local` and `ghcr.io/x/openassist-gateway@sha256:...` give `openassist` and `openassist-gateway`.
update_project_images() {
  local c
  for c in $(docker ps -a --filter "label=com.docker.compose.project=$1" --format '{{.ID}}' 2>/dev/null); do
    docker inspect -f '{{.Config.Image}}|{{.Image}}' "$c" 2>/dev/null || true
  done | awk -F'|' 'NF == 2 { ref = $1; sub(/@.*/, "", ref); sub(/:[^\/]*$/, "", ref); n = split(ref, part, "/"); print part[n], $2 }'
}

# Writes the id of each UPDATE_IMAGES image this project runs to UPDATE_IMAGES_FILE and tags it `<image>:rollback-<project>`. An image none of this project's
# containers was made from falls back to `<image>:local`, and one with neither is left out. A successful update leaves the tags: they are the next
# rollback's target.
update_images_keep() {
  local image id project held
  project="$(compose_project)"
  held="$(update_project_images "$project")"
  : > "$UPDATE_IMAGES_FILE" || return 1
  for image in $UPDATE_IMAGES; do
    id="$(printf '%s\n' "$held" | awk -v n="$image" '$1 == n { print $2; exit }')"
    [ -n "$id" ] || id="$(docker image inspect --format '{{.Id}}' "$image:local" 2>/dev/null)" || continue
    [ -n "$id" ] || continue
    printf '%s %s\n' "$image" "$id" >> "$UPDATE_IMAGES_FILE" || return 1
    docker tag "$id" "$image:rollback-$project" || return 1
  done
}

# Tags each image UPDATE_IMAGES_FILE names `:local` again, by the id written there, or by its `:rollback-<project>` tag when the id is gone.
# Fails when there is no file or an image is in neither place.
update_images_back() {
  local image id rc=0 project
  [ -f "$UPDATE_IMAGES_FILE" ] || return 1
  project="$(compose_project)"
  while read -r image id; do
    docker tag "$id" "$image:local" || docker tag "$image:rollback-$project" "$image:local" || rc=1
  done < "$UPDATE_IMAGES_FILE"
  return "$rc"
}

# Prints the first volume of this checkout's compose file that no update list names, and fails; quiet and 0 when every one is known.
update_unknown_volume() {
  local volumes v
  volumes="$(docker compose config --volumes)" || { echo "(the compose file could not be read)"; return 1; }
  for v in $volumes; do
    case " $UPDATE_WRITES $UPDATE_LEAVES $UPDATE_DERIVED " in *" $v "*) ;; *) echo "$v"; return 1 ;; esac
  done
}

update_wait_for_idle() {
  local waited=0 going
  while :; do
    going="$(docker compose exec -T console python -m core.cli update busy 2>/dev/null | tail -n 1 || true)"
    case "$going" in
      ""|*[!0-9]*) say NOTE "could not ask the console what is running; going on"; return 0 ;;
    esac
    if [ "$going" -eq 0 ]; then say OK "nothing is running"; return 0; fi
    if [ "$waited" -ge "$UPDATE_IDLE_MAX_S" ]; then
      warn "$going turn(s) or task(s) still running after $((UPDATE_IDLE_MAX_S / 60)) minutes; updating anyway" \
        "the agent finishes or stops each one cleanly, and every one stopped says so in its chat"
      return 0
    fi
    [ "$waited" -gt 0 ] || say WAIT "$going turn(s) or task(s) running; waiting up to $((UPDATE_IDLE_MAX_S / 60)) minutes (--now does not wait)"
    sleep "$UPDATE_IDLE_EVERY_S"
    waited=$((waited + UPDATE_IDLE_EVERY_S))
  done
}

# A checkout on a tag or a bare commit has no branch to pull (`git symbolic-ref` exits 1 there and on nothing else). `set-branches` first, because a clone
# made of one tag knows no branch to switch to.
update_on_a_branch() {
  local at rc=0
  git symbolic-ref -q HEAD >/dev/null || rc=$?
  [ "$rc" -eq 1 ] || return 0
  at="$(git describe --tags --exact-match 2>/dev/null || true)"
  die "this checkout is on ${at:-${UPDATE_FROM:0:12}}, not on a branch, so there is nothing to pull; nothing was changed" \
    "for a newer release: back up, git fetch --tags, git checkout <tag>, then ./install.sh; or to follow master, which is not released yet: git remote set-branches --add origin master && git fetch origin && git switch master, then run this again"
}

# Puts the files of the version that was running back: the commit in a checkout, the previous release's files in a release's directory.
update_files_back() {
  if [ "$UPDATE_RELEASE" -eq 1 ]; then
    release_put .release-previous || warn "could not put release $UPDATE_FROM's files back" "copy them from .release-previous/ over this directory by hand"
  else
    git reset -q --keep "$UPDATE_FROM" || warn "could not put the checkout back at $UPDATE_FROM" "git reset --keep $UPDATE_FROM"
  fi
}

# Puts back the commit (or the release's files), the images and (given its sha256) the database copy, carries spent approvals forward,
# starts the old version, and exits naming the step that failed.
update_back() {
  local step="$1" digest="${2:-}" carried kind=commit
  [ "$UPDATE_RELEASE" -eq 0 ] || kind="release's files"
  warn "the update failed at: $step; rolling back to ${UPDATE_FROM:0:12}"
  docker compose stop || true
  update_files_back
  update_images_back || warn "could not put the previous images back as :local" \
    "docker tag <name>:rollback-$(compose_project) <name>:local, for each image of $UPDATE_IMAGES"
  if [ -n "$digest" ]; then
    carried="$(docker compose run --rm --no-deps -T console python -m core.cli update restore --sha256 "$digest" | tail -n 1)" \
      || die "the database copy could not be put back, so the stack is left stopped" \
        "the copy is update/before-update.db in the state volume; docker compose logs shows why the restore refused"
    say OK "the database is back as it was before the update; ${carried:-0} approval(s) spent since were kept spent"
  fi
  # The failed version's logs, before the old version's `up` recreates its containers and drops them.
  bash deploy/keep-logs.sh "$(compose_project)" || true
  docker compose up -d --remove-orphans --wait --wait-timeout 600 \
    || die "rolled back, but the old version did not come up healthy either" "docker compose $(project_flag)ps; then $(project_env)./install.sh logs <the unhealthy one>"
  die "the update failed at: $step. Rolled back to ${UPDATE_FROM:0:12}: its $kind, its images and its database" \
    "the failed version's logs are in <OPENASSIST_HOME>/logs/<project>/last, ~/.openassist by default (deploy/keep-logs.sh)"
}

# The release an update moves to: the one named by OPENASSIST_VERSION, else the newest that is not a pre-release (never an older one than
# the one running: a pre-release is newer than the stable release before it). Prints its version.
update_target() {
  local want
  if [ -n "${OPENASSIST_VERSION:-}" ]; then
    want="${OPENASSIST_VERSION#v}"
    valid_version "$want" || die "OPENASSIST_VERSION=$want is not a release version" "name one as X.Y.Z or X.Y.Z-rc.N, for example 0.2.0"
  else
    want="$(release_latest)"
    valid_version "$want" || die "could not read the newest release's version" "name one: OPENASSIST_VERSION=X.Y.Z ./install.sh update"
    if version_lt "$want" "$UPDATE_FROM"; then
      die "the newest release, $want, is older than the one running, $UPDATE_FROM; nothing was changed" \
        "to go to a named release: OPENASSIST_VERSION=X.Y.Z ./install.sh update"
    fi
  fi
  printf '%s' "$want"
}

# Release $1 fetched and put in place of the one here, which is kept in `.release-previous`. `.env` and everything else that is not a file of a
# release stays as it is. Nothing is changed unless the release was fetched and checked first.
update_swap() {
  local clash
  rm -rf .release-next
  release_fetch "$1" .release-next
  if ! clash="$(release_clash .release-next)"; then
    rm -rf .release-next
    die "release $1 would write over or through $clash, which is a link or not a file of the release here; nothing was changed" \
      "move $clash out of the way, then run ./install.sh update again"
  fi
  release_keep || return 1
  if ! release_put .release-next; then release_drop_new .release-next .release-previous; release_put .release-previous || true; return 1; fi
  rm -rf .release-next
}

# `./install.sh logs [service]`: the stack's logs, followed, the last 100 lines first. The project is named, so a second stack's are not the default's.
logs() {
  local repo project
  command -v docker >/dev/null 2>&1 || die "Docker is not installed" "install Docker Desktop or Docker Engine, then run this again"
  repo="$(find_checkout)"
  cd "$repo"
  project="$(compose_project)"
  if [ "$project" != "$DEFAULT_PROJECT" ]; then
    exec docker compose -p "$project" logs -f --tail 100 "$@"
  fi
  exec docker compose logs -f --tail 100 "$@"
}

update() {
  local now=0 arg new digest stranger
  for arg in "$@"; do
    case "$arg" in
      --now) now=1 ;;
      *) die "unknown argument to update: $arg" "./install.sh update, or ./install.sh update --now" ;;
    esac
  done
  echo "OpenAssist update"
  check_docker
  local repo
  repo="$(find_checkout)"
  cd "$repo"
  if is_release_dir "$repo"; then
    UPDATE_RELEASE=1
    UPDATE_FROM="$(tr -d '[:space:]' < VERSION)"
  else
    command -v git >/dev/null 2>&1 || die "git is not installed" "install git, then run this again"
    UPDATE_FROM="$(git rev-parse HEAD 2>/dev/null)" || die "this checkout is not a git repository, so there is no commit to update from" \
      "update by hand: replace the checkout, then ./install.sh"
  fi
  say OK "running ${UPDATE_FROM:0:12}"

  if [ "$UPDATE_RELEASE" -eq 1 ]; then
    echo "  fetching the new release and pulling its images (the stack keeps serving)"
    new="$(update_target)"
    if [ "$new" = "$UPDATE_FROM" ]; then say OK "already at the newest release"; return 0; fi
    update_swap "$new" || die "could not put release $new's files in place; nothing was changed" "docker compose still runs $UPDATE_FROM"
  else
    echo "  fetching and building the new version (the stack keeps serving)"
    update_on_a_branch
    if ! git pull --ff-only; then
      [ -z "$(git status --porcelain --untracked-files=no 2>/dev/null || true)" ] \
        || die "git pull --ff-only failed; nothing was changed" "commit or put aside local changes, then run this again"
      die "git pull --ff-only failed; nothing was changed" "git's lines above say why; once that is settled, run this again"
    fi
    new="$(git rev-parse HEAD)"
    if [ "$new" = "$UPDATE_FROM" ]; then say OK "already at the newest commit"; return 0; fi
  fi
  if ! stranger="$(update_unknown_volume)"; then
    update_files_back
    die "the new version names a volume this update cannot roll back: $stranger; nothing was changed" \
      "read the release notes, then update by hand$([ "$UPDATE_RELEASE" -eq 1 ] && printf '%s' ", passphrase.txt holding your backup passphrase: $(update_by_hand "$new")" || echo ": git pull, then ./install.sh")"
  fi
  # Only now, with a newer version known: a no-op update leaves the last one's target where it is.
  if ! update_images_keep; then
    update_files_back
    die "could not keep the running images for a rollback ($UPDATE_IMAGES_FILE and their :rollback- tags); nothing was changed" "./install.sh doctor checks Docker itself"
  fi
  say OK "the running images are kept for a rollback"
  mint first >/dev/null || true
  if [ "$UPDATE_RELEASE" -eq 1 ]; then
    if ! pull_images; then
      update_files_back
      update_images_back || true
      die "the pull failed; the files and the images are back at release ${UPDATE_FROM}, which never stopped" "read the lines above"
    fi
    say OK "pulled release ${new}"
  else
    if ! build_images; then
      update_files_back
      update_images_back || true
      die "the build failed; the checkout and the images are back at ${UPDATE_FROM:0:12}, which never stopped" "read the lines above"
    fi
    say OK "built ${new:0:12}"
  fi

  if [ "$now" -eq 1 ]; then say OK "--now: not waiting for running turns"; else update_wait_for_idle; fi
  echo "  stopping: the agent first (it lets running turns finish, up to a minute, and stops the rest with a sentence)"
  docker compose stop agent || true
  docker compose stop || true
  echo "  copying the database (SQLite's backup, mode 0600, inside its own volume)"
  digest="$(docker compose run --rm --no-deps -T console python -m core.cli update copy | tail -n 1)" || update_back "copying the database"
  printf '%s' "$digest" | grep -Eq '^[0-9a-f]{64}$' || update_back "copying the database"
  echo "  starting ${new:0:12} (it migrates the database; waits for every service to report healthy)"
  bash deploy/keep-logs.sh "$(compose_project)" || true
  # shellcheck disable=SC2046  # quiet_up is one NAME=value word or nothing
  env $(quiet_up) docker compose up -d --remove-orphans --wait --wait-timeout 600 || update_back "starting the new version" "$digest"
  say OK "updated ${UPDATE_FROM:0:12} -> ${new:0:12}; ./install.sh doctor checks it"
}

main() {
  refuse_git_bash
  if [ "${1:-}" = update ]; then
    shift
    update "$@"
    return
  fi
  if [ "${1:-}" = logs ]; then
    shift
    logs "$@"
  fi
  if [ "${1:-}" = doctor ]; then
    shift
    local repo
    repo="$(find_checkout)"
    cd "$repo"
    command -v python3 >/dev/null 2>&1 || die "python3 is needed for the doctor" "install python3"
    exec python3 deploy/doctor.py "$@"
  fi
  case "${1:-}" in
    "") ;;
    -h|--help) awk 'NR > 1 && /^set -/ { exit } NR > 1' "${BASH_SOURCE[0]:-/dev/null}" 2>/dev/null || true; exit 0 ;;
    *) die "unknown argument: $1" "./install.sh, ./install.sh doctor, ./install.sh logs or ./install.sh update" ;;
  esac

  echo "OpenAssist install"
  echo "  checking this machine"
  note_wsl
  check_docker
  check_memory
  check_disk
  check_uv

  local repo release=0 want
  repo="$(find_checkout install)"
  cd "$repo"
  if is_release_dir "$repo"; then
    release=1
    say OK "release $(tr -d '[:space:]' < VERSION): $repo"
    want="$(release_wanted)"
    if [ -n "$want" ] && [ "$want" != "$(tr -d '[:space:]' < VERSION)" ]; then
      warn "this directory runs release $(tr -d '[:space:]' < VERSION), not $want" "./install.sh update moves it (OPENASSIST_VERSION=X.Y.Z names a release)"
    fi
  else
    say OK "checkout: $repo"
  fi
  resolve_port "$repo"
  check_port

  echo "  minting the services' bearers (kept if they exist)"
  settle_port "$repo"
  settle_project "$repo"
  settle_home "$repo"
  local minted=1
  mint first || minted=0
  settle_tz "$repo"

  local t0=$SECONDS
  local quiet=""
  [ "$minted" -eq 1 ] || quiet="OPENASSIST_EXEC_PUBLIC_KEY="
  cred_helper_ok
  if [ "$release" -eq 1 ]; then
    echo "  pulling the release's images (the first pull takes a few minutes)"
    pull_images $quiet || die "the images could not be pulled" \
      "the lines above name the cause; the images are public, so no login is needed. Check your network, then run this again"
    say OK "pulled in $((SECONDS - t0)) s"
  else
    echo "  building the images from source (the first build takes a few minutes)"
    build_images $quiet || die "the build failed" "read the lines above; ./install.sh doctor checks Docker itself"
    say OK "built in $((SECONDS - t0)) s"
  fi

  # The first mint could not derive the exec public key without the image; it can now.
  if [ "$minted" -eq 0 ]; then
    mint || die "could not derive OPENASSIST_EXEC_PUBLIC_KEY" "install uv (https://docs.astral.sh/uv/) and run this again"
  fi
  settle_host_ip "$repo"
  settle_bridge_ip "$repo"
  settle_docker_gid "$repo"
  note_ollama "$repo"

  echo "  starting (waits for every service to report healthy)"
  bash deploy/keep-logs.sh "$(compose_project)"
  # --remove-orphans: an upgrade takes away the containers of services this compose file no longer has (a removed service's container crash-looped
  # on after one). It removes containers of this project only, never a volume or an image (tests/deploy/test_remove_orphans.py).
  # shellcheck disable=SC2046  # quiet_up is one NAME=value word or nothing
  env $(quiet_up) docker compose up -d --remove-orphans --wait --wait-timeout 600 \
    || die "the stack did not come up healthy" "docker compose $(project_flag)ps; then $(project_env)./install.sh logs <the unhealthy one>"

  echo "  checking the result"
  if command -v python3 >/dev/null 2>&1; then
    python3 deploy/doctor.py || true
  else
    warn "python3 is missing, so the doctor did not run" "install python3, then: ./install.sh doctor"
  fi

  # A second stack's commands carry its project name, or they would reach the default stack (or none).
  cat <<EOF

OpenAssist is running at http://127.0.0.1:$PORT

  1. Open that address. The first screen makes your account (username and password) and signs you in;
     only the first account can be made that way.
  2. Walk the setup steps it opens next. Step 3 adds a model: paste a provider key, or pick Ollama on
     this machine, if it is already running (no key). Settings > Setup and data runs them again.

  Check it any time:  $(project_env)./install.sh doctor
  Watch its logs:     $(project_env)./install.sh logs [service]      (Ctrl-C stops watching, not the stack)
  First ten minutes:  https://selfhosted-agents.github.io/openassist/get-started/first-ten-minutes/
  Stop it:            docker compose $(project_flag)down      (never add -v: it deletes the vault and its only key)
EOF
  if [ "$release" -eq 1 ]; then
    printf '  Update it:          %s./install.sh update      (run these from %s)\n' "$(project_env)" "$repo"
  fi
}

# Sourced (tests/deploy/test_install_script.py), it only defines the steps; run or piped into bash, it installs.
if [ -z "${BASH_SOURCE[0]:-}" ] || [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
fi
