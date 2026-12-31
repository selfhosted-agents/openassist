package policy

import (
	"fmt"
	"io/fs"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/effects"
	"openassist/gateway/internal/egress"
)

// A PLUGIN'S POSTURES ARE LIVE AND ITS SPEC AND TOOLS ARE LOADED (`docs/specs/plugins.md`). `spec.json` and `tools.json` change on an
// install, which is followed by a /reload, so they are read once per load. `settings.json` is the owner's Allow, Ask or Off
// per tool, flipped from the UI, and a flip that waited for a reload would be a tool the owner switched off still running.
// So each decision about a plugin tool does one stat of that plugin's settings file and reads it again only when the file
// is not the one it last read.
//
// A file the owner flipped a moment ago is read again whatever its stat says. A stat is (inode, size, modification time),
// and a filesystem keeps time in ticks of milliseconds or seconds and reuses a freed inode, so two flips within one tick
// can leave a stat that matches the first. A file whose time is within racyWindow of when it was last read is therefore
// read again until it is older than that.

// racyWindow is how long after a file's modification time a matching stat is not enough to skip reading it.
const racyWindow = 2 * time.Second

// pluginStore is every plugin directory found at load. Its map is fixed after load; what each plugin's settings last
// said is guarded by mu.
type pluginStore struct {
	mu      sync.Mutex
	plugins map[string]*plugin
}

type plugin struct {
	name         string
	settingsPath string
	// off is why this plugin is off until the next /reload (offCode says which kind): set at load, never cleared.
	off, offCode string
	hosts, lan   []string
	// own is the hosts the sealed spec admits for this plugin's room alone (pluginFiles.own).
	own        []string
	advertised map[string]bool
	// askOnly is the tools the spec holds at Ask for good: fixed at load, and never read at Allow from settings.json (parseSettings).
	askOnly map[string]bool
	// offOnly is the tools the spec holds Off for good: fixed at load, and never read anywhere but off from settings.json (parseSettings).
	offOnly           map[string]bool
	specSum, toolsSum string
	// requires is the arguments a card for each tool must show, from the spec: fixed at load.
	requires map[string][]string
	// private is the spec's private leg (pluginFiles.private): fixed at load.
	private bool

	// What settings.json last said, under the store's lock. broken is why it reads as off.
	seen     fs.FileInfo
	readAt   time.Time
	sum      string
	postures map[string]string
	// broken is why settings.json reads as off, and brokenCode which kind.
	broken, brokenCode string
}

// pluginView is what the store says about one call's tool.
type pluginView struct {
	plugin, tool string
	// posture is allow, ask or off; why says what made it off.
	posture, why string
	// requires is the arguments the tool's card must show, in the order the spec gives them; nil for a tool the spec names none for.
	requires []string
	// askOnly is that the spec holds this tool at Ask for good (a send to people, or the list's own hold): no tap on its card writes a grant, and no grant covers its call.
	askOnly bool
	// exfil is the trifecta's exfiltration leg (`docs/specs/plugins.md`): any tool of a plugin whose room reaches a host, a host of the owner's own network
	// included, can carry what it is given out through it, whatever the tool's label says.
	exfil bool
	// lan is the plugin's hosts on the owner's own network, lower case: what ruleEgress does not ask egress_allowlist about.
	lan []string
	// own is the hosts its sealed spec admits for its room alone (a package's), which stand in for an allowlist entry on this plugin's calls and no other's.
	own []string
}

// destinations is what a card says a call goes to: the one host the call is declared against and, for a plugin whose room is pinned to several hosts of the owner's own network, all of
// them in the order its spec has them (the declaration names the first, but each entry is a place its room may reach, and a card that named one would hide the rest).
func (v *pluginView) destinations(first string) string {
	if v == nil || len(v.lan) < 2 || !v.onItsNetwork(first) {
		return first
	}
	return strings.Join(v.lan, ", ")
}

// onItsNetwork reports whether host is one of this plugin's own pinned hosts on the owner's network, which the public allowlist has no say over.
func (v *pluginView) onItsNetwork(host string) bool {
	return v != nil && slices.Contains(v.lan, strings.ToLower(host))
}

// admits reports whether host is one this plugin's sealed spec admits for its room alone, which stands in for an allowlist entry on this plugin's own calls (a
// package's: pluginfile.go). The allowlist itself, which is the agent's `web_fetch` reach, is never asked to name it, and no other plugin's call is admitted to it.
func (v *pluginView) admits(host string) bool {
	return v != nil && egress.HostAllowed(host, v.own)
}

// LoadPlugins reads the plugin store in dir and teaches this policy its tools. A directory that cannot be read as a
// plugin is a plugin that is off; only a store that cannot be listed is an error, because the plugins in it are then
// unknown.
func (p *Policy) LoadPlugins(dir string) error {
	names, err := storedPluginNames(dir)
	if err != nil {
		return err
	}
	if p.Declared == nil {
		p.Declared = effects.Declarations{}
	}
	store := &pluginStore{plugins: map[string]*plugin{}}
	// The store is a policy input like a connector's manifest: the files this gateway decides by are files it defends.
	if _, statErr := os.Stat(dir); statErr == nil {
		guarded := []string{dir}
		for _, name := range names {
			for _, file := range []string{"spec.json", "tools.json", "settings.json"} {
				guarded = append(guarded, filepath.Join(dir, name, file))
			}
		}
		for _, path := range guarded {
			if abs, absErr := filepath.Abs(path); absErr == nil {
				p.Sources = append(p.Sources, filepath.Clean(abs))
			}
		}
	}
	for _, name := range names {
		folder := filepath.Join(dir, name)
		pl := &plugin{name: name, settingsPath: filepath.Join(folder, "settings.json")}
		store.plugins[name] = pl
		files, err := readPluginFiles(folder, name, p.EgressAllowlist)
		var tools effects.Declarations
		if err == nil {
			tools, err = files.declare(name)
			err = withCode(err, offSpec)
		}
		if err != nil {
			pl.off, pl.offCode = fmt.Sprintf("connector %q is off: %v", name, err), codeOf(err)
			continue
		}
		pl.hosts, pl.own, pl.lan, pl.advertised, pl.askOnly, pl.offOnly = files.hosts, files.own, files.lan, map[string]bool{}, files.askOnly, files.offOnly
		pl.specSum, pl.toolsSum, pl.requires, pl.private = files.specSum, files.toolsSum, files.requires, files.private
		for _, tool := range files.tools {
			pl.advertised[tool.Name] = true
		}
		if conflict := p.Declared.Merge(tools); conflict != "" {
			return fmt.Errorf("two connectors both offer %q; one rule would silently be deciding for the other's tool", conflict)
		}
		pl.refresh()
	}
	p.plugins = store
	return nil
}

// view is what the store says about a tool's wire name, or false for a tool that is no stored plugin's. A tool of a
// stored plugin that is off, that the plugin does not advertise, or whose settings cannot be trusted is off.
func (s *pluginStore) view(wire string) (pluginView, bool) {
	if s == nil {
		return pluginView{}, false
	}
	name, tool, isMCP := SplitWireName(wire)
	pl := s.plugins[name]
	if !isMCP || pl == nil {
		return pluginView{}, false
	}
	v := pluginView{plugin: name, tool: tool, posture: postureOff, exfil: len(pl.hosts)+len(pl.lan) > 0, lan: pl.lan, own: pl.own}
	switch {
	case pl.off != "":
		v.why = pl.off
		return v, true
	case !pl.advertised[tool]:
		v.why = fmt.Sprintf("connector %q advertises no tool %q", name, tool)
		return v, true
	}
	v.requires, v.askOnly = pl.requires[tool], pl.askOnly[tool]
	s.mu.Lock()
	defer s.mu.Unlock()
	pl.current()
	if pl.broken != "" {
		v.why = pl.broken
		return v, true
	}
	v.posture = pl.postures[tool]
	if v.posture == postureOff {
		v.why = fmt.Sprintf("you set %s to Off on its connector's page", tool)
	}
	return v, true
}

// holdsPrivate reports whether the named plugin's spec gives it a secret or a folder of the owner's: what its reads return is the owner's. A plugin the store
// does not hold, or could not read whole, holds nothing this process can vouch for and reads as private, so a lost spec adds cards and never hides one.
func (s *pluginStore) holdsPrivate(name string) bool {
	if s == nil {
		return true
	}
	pl := s.plugins[name]
	return pl == nil || pl.off != "" || pl.private
}

// PluginHealth is every plugin of the store as this gateway reads it now: on, or off with why, and the hash of the settings last read.
func (p *Policy) PluginHealth() []v1.PluginHealth {
	if p.plugins == nil {
		return nil
	}
	p.plugins.mu.Lock()
	defer p.plugins.mu.Unlock()
	var out []v1.PluginHealth
	for _, name := range slices.Sorted(maps.Keys(p.plugins.plugins)) {
		pl := p.plugins.plugins[name]
		health := v1.PluginHealth{Name: name, Reason: pl.off, Code: pl.offCode}
		if pl.off == "" {
			pl.current()
			health.Reason, health.Code, health.SettingsSHA256 = pl.broken, pl.brokenCode, pl.sum
		}
		health.On = health.Reason == ""
		out = append(out, health)
	}
	return out
}

// current brings the settings up to date with the file. Caller holds the store's lock.
func (pl *plugin) current() {
	info, err := os.Stat(pl.settingsPath)
	if err != nil {
		pl.seen, pl.postures, pl.sum = nil, nil, ""
		pl.broken, pl.brokenCode = fmt.Sprintf("settings.json: %v, so every tool of it is off", unreadable(err)), offFiles
		return
	}
	if pl.seen != nil && os.SameFile(pl.seen, info) && pl.seen.Size() == info.Size() &&
		pl.seen.ModTime().Equal(info.ModTime()) && info.ModTime().Before(pl.readAt.Add(-racyWindow)) {
		return
	}
	pl.refresh()
}

// refresh reads settings.json. The same bytes as last time leave what was concluded from them alone.
func (pl *plugin) refresh() {
	file, err := readSealed(pl.settingsPath)
	if err != nil {
		pl.seen, pl.postures, pl.sum = nil, nil, ""
		pl.broken, pl.brokenCode = fmt.Sprintf("settings.json: %v, so every tool of it is off", err), offFiles
		return
	}
	pl.seen, pl.readAt = file.info, time.Now()
	if file.sum == pl.sum {
		return
	}
	pl.sum = file.sum
	pl.postures, err = parseSettings(file.body, pl.advertised, pl.askOnly, pl.offOnly, pl.specSum, pl.toolsSum)
	pl.broken, pl.brokenCode = "", ""
	if err != nil {
		pl.postures, pl.broken, pl.brokenCode = nil, fmt.Sprintf("settings.json is not whole (%v), so every tool of it is off", err), codeOf(err)
	}
}
