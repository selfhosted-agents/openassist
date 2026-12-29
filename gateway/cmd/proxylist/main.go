// Command proxylist starts the vault's smokescreen with the shipped host list plus the model hosts the
// owner added, and starts it again when the owner's list changes.
//
// The vault writes the owner's list (`hostd/proxylist.py`) to a volume this container mounts read-only:
// only rows the owner saved with the account password and approved on a card. This process checks
// every row again, as a separate process (`checkRow`, held to contracts/proxy-hosts.vectors.json
// with hostd's twin), resolves the names, and turns the rows into smokescreen's own inputs: the name on
// the ACL's `allowed_domains`, and for a private address the exact `address:port` as an
// `--allow-address`, nothing wider. A row resolving to loopback, link-local or this container's own
// networks is refused whole, because a smokescreen allow entry beats its own refusal of those.
//
// The pinned smokescreen cannot reload: every signal means quit. So a changed list kills it and starts it
// again here, cutting the calls in flight; nobody is given the Docker socket for it. If smokescreen
// exits on its own, so does this, and Docker restarts the container.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log"
	"net"
	"net/netip"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"
)

// machine is the host machine as a container names it; the proxy resolves it from its own extra_hosts.
const machine = "host.docker.internal"

var (
	label = `[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?`
	name  = regexp.MustCompile(`^` + label + `(?:\.` + label + `)*$`)
	ipv4  = regexp.MustCompile(`^\d{1,3}(?:\.\d{1,3}){3}$`)
	cgnat = netip.MustParsePrefix("100.64.0.0/10")
)

// row is one owner host as the vault writes it.
type row struct {
	Slug   string `json:"slug"`
	Scheme string `json:"scheme"`
	Host   string `json:"host"`
	Port   int    `json:"port"`
}

// refused is a row the proxy must never carry; why matches the vectors' `why`.
type refused struct{ why, detail string }

func (r refused) Error() string { return r.why + ": " + r.detail }

// checkRow refuses what hostd's check_row refuses, in the same order, before any name is resolved.
func checkRow(r row) error {
	switch {
	case (r.Scheme != "http" && r.Scheme != "https") || r.Port <= 0 || r.Port >= 65536:
		return refused{"scheme", "not an http(s) endpoint with a port"}
	case strings.Contains(r.Host, "*"):
		return refused{"wildcard", "a wildcard"}
	case strings.Contains(r.Host, ":"):
		return refused{"ipv6", "an IPv6 address"}
	case r.Host == "localhost" || strings.HasSuffix(r.Host, ".localhost"):
		return refused{"loopback", "loopback"}
	case ipv4.MatchString(r.Host):
		ip, err := netip.ParseAddr(r.Host)
		if err != nil {
			return refused{"name", "not an IPv4 address"}
		}
		if err := classify(ip); err != nil {
			return err
		}
		if r.Scheme == "http" && !private(ip) {
			return refused{"plain-http", "plain http to a public address"}
		}
		return nil
	case !name.MatchString(r.Host):
		return refused{"name", "not a lowercase host name"}
	}
	return nil
}

// classify refuses the addresses no model server answers at.
func classify(ip netip.Addr) error {
	switch {
	case ip.IsLoopback():
		return refused{"loopback", ip.String()}
	case ip.IsLinkLocalUnicast():
		return refused{"link-local", ip.String()}
	case ip.IsMulticast() || ip.IsUnspecified() || (ip.Is4() && ip.As4()[0] >= 240):
		return refused{"special", ip.String()}
	}
	return nil
}

func private(ip netip.Addr) bool { return ip.IsPrivate() || cgnat.Contains(ip) }

// plan is what one start of smokescreen is given beyond its shipped inputs.
type plan struct {
	domains   []string
	addresses []string
}

type lookupFunc func(ctx context.Context, host string) ([]netip.Addr, error)

// planFor turns the owner's file into domains and exact private addresses, logging each row refused.
// own is this container's networks: an address on one is refused, or the proxy would chain to its neighbours.
func planFor(raw []byte, lookup lookupFunc, own []netip.Prefix) plan {
	var p plan
	if len(bytes.TrimSpace(raw)) == 0 {
		return p
	}
	var file struct {
		Hosts []row `json:"hosts"`
	}
	if err := json.Unmarshal(raw, &file); err != nil {
		log.Printf("proxylist: the owner's list does not parse (%v); only the shipped list is carried", err)
		return p
	}
	for _, r := range file.Hosts {
		addresses, err := admit(r, lookup, own)
		if err != nil {
			log.Printf("proxylist: refused %s %s://%s:%d: %v", r.Slug, r.Scheme, r.Host, r.Port, err)
			continue
		}
		p.domains = append(p.domains, r.Host)
		p.addresses = append(p.addresses, addresses...)
	}
	return p
}

// admit checks one row and answers the exact `address:port` pairs it needs, or why it is refused.
func admit(r row, lookup lookupFunc, own []netip.Prefix) ([]string, error) {
	if err := checkRow(r); err != nil {
		return nil, err
	}
	var ips []netip.Addr
	if ip, err := netip.ParseAddr(r.Host); err == nil {
		ips = []netip.Addr{ip}
	} else {
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		found, err := lookup(ctx, r.Host)
		cancel()
		if err != nil && r.Host == machine {
			return nil, refused{"unresolved", "the host machine's name does not resolve here"}
		}
		if len(found) == 0 && r.Scheme == "http" {
			// Plain http is allowed only to a private address, and only an answer can show the address is private: a name that does
			// not resolve now could resolve public later and send the key in clear. https may be carried by name.
			return nil, refused{"plain-http-unresolved", r.Host + " does not resolve here, and plain http goes only to a private address"}
		}
		ips = found // a public https name that does not resolve now is carried by name; smokescreen resolves it per connection
	}
	var out []string
	for _, ip := range ips {
		ip = ip.Unmap()
		if err := classify(ip); err != nil {
			return nil, err
		}
		for _, net := range own {
			if net.Contains(ip) {
				return nil, refused{"own-network", ip.String() + " is on the proxy's own network"}
			}
		}
		if !ip.Is4() {
			continue // smokescreen's own rules decide a v6 answer: public goes, private is refused
		}
		if !private(ip) {
			if r.Scheme == "http" {
				return nil, refused{"plain-http", r.Host + " answers at a public address over plain http"}
			}
			continue
		}
		out = append(out, netip.AddrPortFrom(ip, uint16(r.Port)).String())
	}
	return out, nil
}

// withOwnerDomains puts each domain under the shipped ACL's `allowed_domains:`, at the indentation of the
// shipped entries, skipping one the list already carries.
func withOwnerDomains(acl string, domains []string) (string, error) {
	lines := strings.Split(acl, "\n")
	for i, line := range lines {
		if strings.TrimSpace(line) != "allowed_domains:" {
			continue
		}
		indent := strings.Repeat(" ", len(line)-len(strings.TrimLeft(line, " "))+2)
		if i+1 < len(lines) && strings.HasPrefix(strings.TrimSpace(lines[i+1]), "- ") {
			next := lines[i+1]
			indent = next[:len(next)-len(strings.TrimLeft(next, " "))]
		}
		have := map[string]bool{}
		for _, l := range lines[i+1:] {
			if t := strings.TrimSpace(l); strings.HasPrefix(t, "- ") {
				have[strings.Trim(strings.TrimSpace(t[2:]), `"`)] = true
			} else if t != "" && !strings.HasPrefix(t, "#") {
				break
			}
		}
		var added []string
		for _, d := range domains {
			if !have[d] {
				have[d] = true
				added = append(added, fmt.Sprintf("%s- %q", indent, d))
			}
		}
		return strings.Join(append(append(append([]string{}, lines[:i+1]...), added...), lines[i+1:]...), "\n"), nil
	}
	return "", errors.New("the shipped ACL has no allowed_domains")
}

// ownNetworks is every network this container has an address on.
func ownNetworks() []netip.Prefix {
	var out []netip.Prefix
	addrs, err := net.InterfaceAddrs()
	if err != nil {
		return out
	}
	for _, a := range addrs {
		if n, ok := a.(*net.IPNet); ok {
			if p, err := netip.ParsePrefix(n.String()); err == nil {
				out = append(out, p.Masked())
			}
		}
	}
	return out
}

func systemLookup(ctx context.Context, host string) ([]netip.Addr, error) {
	return net.DefaultResolver.LookupNetIP(ctx, "ip", host)
}

// argsFor writes the merged ACL and answers smokescreen's arguments for one start.
func argsFor(base []string, aclPath, outDir string, p plan) ([]string, error) {
	shipped, err := os.ReadFile(aclPath)
	if err != nil {
		return nil, err
	}
	merged, err := withOwnerDomains(string(shipped), p.domains)
	if err != nil {
		return nil, err
	}
	out := filepath.Join(outDir, "acl.yaml")
	if err := os.WriteFile(out, []byte(merged), 0o600); err != nil {
		return nil, err
	}
	args := append(append([]string{}, base...), "--egress-acl-file", out)
	for _, a := range p.addresses {
		args = append(args, "--allow-address", a)
	}
	return args, nil
}

func readOwner(path string) []byte {
	raw, err := os.ReadFile(path)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		log.Printf("proxylist: the owner's list could not be read (%v); only the shipped list is carried", err)
	}
	return raw
}

func main() {
	owner := flag.String("owner", "/proxylist/owner-hosts.json", "the owner's list the vault writes")
	acl := flag.String("acl", "/etc/smokescreen/acl.yaml", "the shipped ACL")
	outDir := flag.String("out", "/tmp", "where the merged ACL is written")
	binary := flag.String("smokescreen", "/smokescreen", "the proxy")
	poll := flag.Duration("poll", 500*time.Millisecond, "how often the owner's list is read")
	flag.Parse()
	base := flag.Args()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGTERM, syscall.SIGINT)
	tick := time.NewTicker(*poll)
	defer tick.Stop()
	for {
		raw := readOwner(*owner)
		args, err := argsFor(base, *acl, *outDir, planFor(raw, systemLookup, ownNetworks()))
		if err != nil {
			log.Fatalf("proxylist: %v", err)
		}
		cmd := exec.Command(*binary, args...)
		cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
		if err := cmd.Start(); err != nil {
			log.Fatalf("proxylist: smokescreen did not start: %v", err)
		}
		done := make(chan error, 1)
		go func() { done <- cmd.Wait() }()
	watch:
		for {
			select {
			case err := <-done:
				log.Printf("proxylist: smokescreen exited (%v)", err)
				os.Exit(1)
			case sig := <-stop:
				_ = cmd.Process.Signal(sig)
				<-done
				os.Exit(0)
			case <-tick.C:
				if now := readOwner(*owner); !bytes.Equal(now, raw) {
					log.Printf("proxylist: the owner's list changed; starting smokescreen again")
					_ = cmd.Process.Kill()
					<-done
					break watch
				}
			}
		}
	}
}
