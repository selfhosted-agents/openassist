#!/usr/bin/env bash
# THE RELEASE'S IMAGE SCAN, one image on one platform: `deploy/image_scan.sh <image> <platform>`.
#
# .github/workflows/release.yml runs it twice, never in a job that can write packages: `scan` on a local build before
# anything is pushed, and `rescan` on the very digest `images` pushed, before `tag` points a release's tags at it. The
# second is what makes the published bytes the scanned ones; an `apt` or `npm` install that resolved differently in
# the second build is caught there.
#
# A fixable HIGH or CRITICAL finding that deploy/trivyignore.yaml does not accept exits non-zero. Trivy is pinned by
# version and checksum; a remote image (`<name>@sha256:...`) is read with TRIVY_USERNAME and TRIVY_PASSWORD when set.
set -euo pipefail

TRIVY_VERSION="0.77.0"
TRIVY_SHA256="c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6"

if [ $# -ne 2 ]; then
  echo "usage: deploy/image_scan.sh <image> <linux/amd64|linux/arm64>" >&2
  exit 2
fi
image="$1"
platform="$2"

trivy="${RUNNER_TEMP:-${TMPDIR:-/tmp}}/trivy-$TRIVY_VERSION/trivy"
if [ ! -x "$trivy" ]; then
  mkdir -p "$(dirname "$trivy")"
  tgz="$(dirname "$trivy")/trivy.tar.gz"
  curl -fsSL -o "$tgz" "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz"
  echo "${TRIVY_SHA256}  $tgz" | sha256sum -c -
  tar -xzf "$tgz" -C "$(dirname "$trivy")" trivy
fi

# A local build is one platform already; a pushed index holds both, so the platform picks one.
pick=()
case "$image" in *@sha256:*) pick=(--platform "$platform") ;; esac
"$trivy" image --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --ignorefile deploy/trivyignore.yaml \
  --exit-code 1 "${pick[@]}" "$image"
