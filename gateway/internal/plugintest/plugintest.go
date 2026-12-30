// Package plugintest writes a plugin store the way the console does, for tests of what reads it. It is imported from
// _test.go files only (cmd/gateway/layering_test.go): production code never wires a fixture.
//
// The format is the console's (core/plugins/adapters/policystore.py): each file is `{"body":<JSON>,"sha256":"<hex>"}`
// with the hash over the body's bytes as they stand, files are replaced by rename, and `settings.json` is written last
// with the hashes of the other two. A test that wants a store the console would not write (a torn file, a hash that
// does not match) edits the bytes after Install.
//
// THE CONSOLE IS THE HOME OF THE RULES THAT FILL THIS FORMAT, and this package is not. The default position of a tool and its
// default direction below stand in for them so a fixture need not spell out every tool; a test of what either should be belongs
// to the console (`docs/specs/plugins.md`), and a test that needs a particular one says so on the tool.
package plugintest

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
)

// Tool is one advertised tool. A read-only tool is labelled readOnlyHint and starts at Allow and read; every other starts at Ask,
// and is a send when its plugin has a host and a write when it has none, unless Direction says otherwise.
type Tool struct {
	Name, Description string
	ReadOnly          bool
	// Direction is what the spec says the tool does: read, write or send.
	Direction string
	// Properties is the tool's inputSchema.properties, argument name to schema.
	Properties map[string]any
	// NoSchema leaves inputSchema off the entry, as a server that sent none would.
	NoSchema bool
	// CardRequires is the arguments the spec says a card must show before a call to the tool may ask, in the order they are shown.
	CardRequires []string
}

// Plugin is one plugin of the store.
type Plugin struct {
	Name  string
	Hosts []string
	// Lan is the hosts of the owner's own network the plugin's room is pinned to (`lan` in its spec): each is written with a private
	// address, port 8443 and https, as the console seals one. The sentinel reads the names and nothing else of them.
	Lan []string
	// Origin is where the install came from (`origin` in its spec): `package:<url>#sha256=<hex>` for a package, empty for a spec that records none.
	Origin string
	Tools  []Tool
	// Postures overrides the default position of a tool, by name.
	Postures map[string]string
	// Secrets is the vault entries the spec names (`secret_names`): a plugin given one holds the owner's data (the private leg).
	Secrets []string

	specSum, toolsSum string
}

// Dir is where a store sits inside a policy directory.
func Dir(policyDir string) string { return filepath.Join(policyDir, "plugins") }

// Path is one file of one plugin.
func Path(policyDir, plugin, file string) string { return filepath.Join(Dir(policyDir), plugin, file) }

// Seal is the text of a sealed file.
func Seal(body any) []byte {
	raw, err := json.Marshal(body)
	if err != nil {
		panic(err)
	}
	return SealText(string(raw))
}

// SealText seals a body that is already text, for a test that edits one.
func SealText(body string) []byte {
	sum := sha256.Sum256([]byte(body))
	return []byte(`{"body":` + body + `,"sha256":"` + hex.EncodeToString(sum[:]) + `"}`)
}

// Body is the text of a sealed file's body.
func Body(sealed []byte) string {
	const head, mid = `{"body":`, `,"sha256":"`
	text := strings.TrimPrefix(string(sealed), head)
	return text[:strings.LastIndex(text, mid)]
}

// Sum is the hash a sealed file carries.
func Sum(sealed []byte) string {
	const mid = `,"sha256":"`
	text := string(sealed)
	for i := len(text) - len(mid); i >= 0; i-- {
		if text[i:i+len(mid)] == mid {
			return text[i+len(mid) : len(text)-2]
		}
	}
	panic("not a sealed file")
}

func write(t testing.TB, path string, content []byte) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatalf("making the connector's directory: %v", err)
	}
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, content, 0o644); err != nil {
		t.Fatalf("writing %s: %v", tmp, err)
	}
	if err := os.Rename(tmp, path); err != nil {
		t.Fatalf("renaming into %s: %v", path, err)
	}
}

func (p *Plugin) postures() map[string]string {
	out := map[string]string{}
	for _, tool := range p.Tools {
		out[tool.Name] = "ask"
		if tool.ReadOnly {
			out[tool.Name] = "allow"
		}
		if set, ok := p.Postures[tool.Name]; ok {
			out[tool.Name] = set
		}
	}
	return out
}

func (p *Plugin) directions() map[string]string {
	out := map[string]string{}
	for _, tool := range p.Tools {
		switch {
		case tool.Direction != "":
			out[tool.Name] = tool.Direction
		case tool.ReadOnly:
			out[tool.Name] = "read"
		case len(p.Hosts)+len(p.Lan) > 0:
			out[tool.Name] = "send"
		default:
			out[tool.Name] = "write"
		}
	}
	return out
}

func (p *Plugin) tools() []map[string]any {
	var out []map[string]any
	for _, tool := range p.Tools {
		props := tool.Properties
		if props == nil {
			props = map[string]any{}
		}
		entry := map[string]any{"name": tool.Name, "description": tool.Description}
		if !tool.NoSchema {
			entry["inputSchema"] = map[string]any{"type": "object", "properties": props}
		}
		if tool.ReadOnly {
			entry["annotations"] = map[string]any{"readOnlyHint": true}
		}
		out = append(out, entry)
	}
	return out
}

// settings is settings.json's body for the postures given, sealed to the spec and tool list this plugin was installed with.
func (p *Plugin) settings(postures map[string]string) any {
	return map[string]any{"tools": postures, "tier_override": nil, "runtime": nil, "files": []any{},
		"seals": map[string]string{"spec": p.specSum, "tools": p.toolsSum}}
}

// SettingsFile is settings.json as it stands for the postures this plugin holds, sealed to the spec and tool list it was installed with.
func (p *Plugin) SettingsFile() []byte { return Seal(p.settings(p.postures())) }

// Install writes the plugin's three files under policyDir/plugins, tools first and settings last, each by rename.
func (p *Plugin) Install(t testing.TB, policyDir string) {
	t.Helper()
	names := make([]string, 0, len(p.Tools))
	for _, tool := range p.Tools {
		names = append(names, tool.Name)
	}
	sort.Strings(names)
	hosts := append([]string{}, p.Hosts...)
	sort.Strings(hosts)
	directions, irreversible := p.directions(), []string{}
	for _, name := range names {
		if directions[name] != "read" {
			irreversible = append(irreversible, name)
		}
	}
	requires := map[string][]string{}
	for _, tool := range p.Tools {
		if len(tool.CardRequires) > 0 {
			requires[tool.Name] = tool.CardRequires
		}
	}
	spec := map[string]any{
		"identity":      map[string]string{"name": p.Name, "version": "1.0", "digest": fmt.Sprintf("%064x", 1)},
		"workload_type": "third-party-mcp", "trust": "untrusted", "isolation": "room", "tools": names,
		"egress": hosts, "fs": []any{}, "secret_names": append([]string{}, p.Secrets...), "irreversible": irreversible,
		"deny_url_classes": []string{}, "caveat": "A synthetic connector for a test.", "directions": directions,
		"scope": map[string]string{"kind": "install", "ref": p.Name},
		"tier":  "medium", "runtime": "runc",
	}
	if len(requires) > 0 {
		spec["card_requires"] = requires
	}
	if p.Origin != "" {
		spec["origin"] = p.Origin
	}
	if len(p.Lan) > 0 {
		lan := []map[string]any{}
		for _, host := range p.Lan {
			lan = append(lan, map[string]any{"host": host, "address": "10.123.0.10", "port": 8443, "scheme": "https",
				"tls": map[string]string{"pin": "sha256:" + strings.Repeat("ab", 32)}})
		}
		spec["lan"] = lan
	}
	tools, specFile := Seal(p.tools()), Seal(spec)
	p.toolsSum, p.specSum = Sum(tools), Sum(specFile)
	write(t, Path(policyDir, p.Name, "tools.json"), tools)
	write(t, Path(policyDir, p.Name, "spec.json"), specFile)
	write(t, Path(policyDir, p.Name, "settings.json"), Seal(p.settings(p.postures())))
}

// Flip replaces settings.json alone with one tool's position changed, as the console does for an owner's tap: one
// rename, the recorded seals carried forward.
func (p *Plugin) Flip(t testing.TB, policyDir, tool, posture string) {
	t.Helper()
	if p.Postures == nil {
		p.Postures = map[string]string{}
	}
	p.Postures[tool] = posture
	write(t, Path(policyDir, p.Name, "settings.json"), Seal(p.settings(p.postures())))
}

// Tamper rewrites one file of the store with text, by rename.
func Tamper(t testing.TB, policyDir, plugin, file string, content []byte) {
	t.Helper()
	write(t, Path(policyDir, plugin, file), content)
}

// ReadFile is one file of the store as the reader sees it.
func ReadFile(t testing.TB, policyDir, plugin, file string) []byte {
	t.Helper()
	raw, err := os.ReadFile(Path(policyDir, plugin, file))
	if err != nil {
		t.Fatalf("reading the store: %v", err)
	}
	return raw
}
