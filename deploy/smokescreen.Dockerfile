# The egress proxy (Stripe's smokescreen, MIT): allows by hostname, refuses private addresses.
#
# BUILT HERE AND NOT PULLED: the health and proxylist binaries below share this build, and building lets a library with a
# known vulnerability move ahead of the release that pins it. Every module is checked against the Go checksum database, so
# the versions on the `go get` line are the pin. Bump the smokescreen tag together with config/vendors.json and
# tests/fixtures/smokescreen/ (tests/rooms/test_crossing_read.py); drop a raised library once the release requires it.
#
# Static, on `scratch`, like the gateway image: no shell, no libc, no package manager. Smokescreen
# only tunnels, so it needs no root certificates. It has no health flag of its own and there is no
# curl in here, so a dial-only binary does the compose healthcheck.

# Pinned by digest (rt-32): a moved tag cannot change what this builds. The digest is the tag's
# multi-arch index, read with `docker buildx imagetools inspect`; a bump is a reviewed PR.
# Keep the tag golang:1.26.10-alpine at or above the `go` line of gateway/go.mod: the image sets GOTOOLCHAIN=local, so an
# older image fails the build instead of fetching the toolchain.
FROM golang:1.27.5-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS build
ENV CGO_ENABLED=0 GOFLAGS=-trimpath
# golang.org/x/net is raised past v1.0.1's own requirement for CVE-2026-97044.
WORKDIR /smokescreen
RUN go mod init build \
 && go get github.com/stripe/smokescreen@v1.0.1 golang.org/x/net@v0.64.0 \
 && go build -ldflags="-s -w" -o /go/bin/smokescreen github.com/stripe/smokescreen
WORKDIR /health
RUN <<'SH'
cat > main.go <<'GO'
package main

import (
	"net"
	"os"
	"time"
)

func main() {
	c, err := net.DialTimeout("tcp", "127.0.0.1:4750", 2*time.Second)
	if err != nil {
		os.Exit(1)
	}
	c.Close()
}
GO
go mod init health
go build -ldflags="-s -w" -o /go/bin/health .
SH
# The vault's instance starts behind this launcher (docker-compose.yml `entrypoint`): the owner's model hosts, checked again here.
# Stdlib only, so the module's own requirements are not fetched for it.
WORKDIR /src/gateway
COPY gateway/go.mod gateway/go.sum ./
COPY gateway/cmd/proxylist ./cmd/proxylist
RUN go build -ldflags="-s -w" -o /go/bin/proxylist ./cmd/proxylist

FROM scratch
COPY --from=build /go/bin/smokescreen /smokescreen
COPY --from=build /go/bin/health /health
COPY --from=build /go/bin/proxylist /usr/local/bin/proxylist
# Compose runs it as its own uid (deploy/uids.table); a bare uid is all `scratch` needs.
USER 65532:65532
EXPOSE 4750
ENTRYPOINT ["/smokescreen"]
CMD ["--listen-ip", "0.0.0.0", "--listen-port", "4750"]
