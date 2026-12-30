#!/usr/bin/env bash
# Keep a compose project's container logs across a redeploy. Docker's json-file log goes with its container, and an `up` that
# recreates one (or a `down`) drops it, so every path that does runs this first. Each container's log lands gzipped in
# $OPENASSIST_LOG_DIR/<project>/last/ (default <OPENASSIST_HOME>/logs: the environment's, else the checkout's `.env`'s, else ~/.openassist),
# and the redeploy before moves to before/: two redeploys kept, each at most `x-logging`'s 30 MB a container. It never fails the
# redeploy it runs ahead of.
# The logs carry the owner's data (query strings, an OAuth callback's code, errors that quote notes), so the folder is 0700.
# Usage: keep-logs.sh <compose project>
set -u
umask 077
PROJECT="${1:?usage: keep-logs.sh <compose project>}"
# `install.sh` keeps OPENASSIST_HOME in `.env` and does not export it, so this reads the file as `deploy/mint-secrets.sh` does.
STATE_HOME="${OPENASSIST_HOME:-}"
if [ -z "$STATE_HOME" ] && [ -f "$(dirname "${BASH_SOURCE[0]}")/../.env" ]; then
  STATE_HOME="$(grep -m1 '^OPENASSIST_HOME=' "$(dirname "${BASH_SOURCE[0]}")/../.env" | cut -d= -f2- || true)"
fi
ROOT="${OPENASSIST_LOG_DIR:-${STATE_HOME:-$HOME/.openassist}/logs}"
DIR="$ROOT/$PROJECT"
names="$(docker ps -a --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Names}}' 2>/dev/null)" || exit 0
[ -n "$names" ] || exit 0
mkdir -p "$DIR" && chmod 700 "$ROOT" || exit 0
rm -rf "$DIR/incoming" && mkdir "$DIR/incoming" || exit 0
for name in $names; do
  docker logs --timestamps "$name" 2>&1 | gzip > "$DIR/incoming/$name.log.gz" || true
done
rm -rf "$DIR/before" && { [ ! -d "$DIR/last" ] || mv "$DIR/last" "$DIR/before"; } && mv "$DIR/incoming" "$DIR/last"
echo "keep-logs: $PROJECT's container logs kept in $DIR/last"
exit 0
