package policy

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"maps"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"sort"
	"strings"
	"unicode/utf8"

	"openassist/gateway/internal/effects"
	"openassist/gateway/internal/egress"
	"openassist/gateway/internal/mcpname"
)

// THE PLUGIN STORE, AS THE SENTINEL READS IT (`docs/specs/plugins.md`). The console writes `<policy dir>/plugins/<name>/`
// and this process mounts it read-only: the mount is the authenticity control and the hash the integrity one.
// `spec.json` says which hosts the plugin's room reaches, what each of its tools does (`directions`) and which arguments a card
// for it must show (`card_requires`), `tools.json` is the server's `tools/list` as it sent it, and `settings.json` is the
// owner's posture per tool.
//
// THE EFFECTIVE DIRECTION OF A TOOL IS COMPUTED ONCE, BY THE CONSOLE, AND READ HERE (`docs/specs/plugins.md`). Its inputs are the server's
// labels, the block's tightening and the checked list's `read`; this process sees none of them, so it derives nothing.
//
// A file is `{"body":<JSON>,"sha256":"<hex>"}` and the hash is over the body's bytes exactly as they stand
// between that prefix and suffix, so no canonical form is part of the rule and the Python writer
// (core/plugins/adapters/policystore.py) and this reader agree on any body. `settings.json` is written last and
// carries the hashes of the other two, so three whole files from different installs are not a plugin.
//
// A PLUGIN THAT CANNOT BE READ WHOLE IS OFF, never absent and never half-read: a file missing, torn or off its
// hash, a body that does not parse, a spec that is another plugin's, a posture or a direction missing for an advertised
// tool or given to one that is not advertised, a host the machine's egress allowlist does not admit (a package's own hosts, which the owner's tap sealed in its
// spec, are admitted for its room alone). Its tools are
// refused with the reason, which is the difference between "off" and "never installed".

// PluginsDirName is the store's directory inside the policy directory.
const PluginsDirName = "plugins"

const (
	sealHead = `{"body":`
	sealMid  = `,"sha256":"`
	sealTail = `"}`

	// maxStoreFile bounds one file: a server's whole tool list is a few hundred kilobytes at most.
	maxStoreFile = 8 << 20
)

// Why a plugin is off, as a code that stays the same when the sentence is reworded: the console's row state tells these apart
// without matching prose (/healthz `plugins[].code`).
const (
	offFiles    = "files_not_whole"   // a file of the three missing, unreadable, torn, edited or not UTF-8
	offSpec     = "spec_refused"      // the spec or tool list holds what this gateway refuses: another plugin's, a name or a direction it cannot use
	offHost     = "host_not_admitted" // the plugin's room reaches a host `egress_allowlist` does not admit (a package's own are admitted by its spec)
	offSettings = "settings_refused"  // a posture missing, extra or unknown, or a settings body that is not exactly the console's
	offReload   = "reload_pending"    // settings sealed to another install than the one loaded: a new install waits for a /reload
)

// refusal is an error that carries the code of why the plugin is off.
type refusal struct{ code, text string }

func (r refusal) Error() string { return r.text }

// withCode gives an error from reading the store the code of the stage it came from, unless it already says its own.
func withCode(err error, code string) error {
	var r refusal
	if err == nil || errors.As(err, &r) {
		return err
	}
	return refusal{code, err.Error()}
}

// codeOf is the code of an error from reading the store: a refusal says its own, and any other failure is a file that was not whole.
func codeOf(err error) string {
	var r refusal
	if errors.As(err, &r) {
		return r.code
	}
	return offFiles
}

// The three positions of a tool (`docs/specs/plugins.md`).
const (
	postureAllow = "allow"
	postureAsk   = "ask"
	postureOff   = "off"
)

var (
	// pluginToolRE is the spec's pin grammar (core/plugins/domain/workload_spec.py TOOL_PIN): a tool as its
	// server advertises it. A name outside it cannot be the second half of a wire name this gateway can split.
	pluginToolRE = regexp.MustCompile(`^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$`)
	// reservedPluginNames are the routes the console serves beside a plugin's name; the store never holds one.
	reservedPluginNames = []string{"vault", "install", "checked", "resolve", "add", "discover"}
)

// PluginsDir is where this process finds the store: in the policy directory the Python services name by OPENASSIST_POLICY_DIR,
// and where that is unset beside the overlay, which sits in it.
func PluginsDir() string {
	if dir := os.Getenv("OPENASSIST_POLICY_DIR"); dir != "" {
		return filepath.Join(dir, PluginsDirName)
	}
	return filepath.Join(filepath.Dir(OverlayPath()), PluginsDirName)
}

// sealedFile is one file of the store read whole: the bytes of its body, their hash, and the identity of the file
// they were read from (taken from the open descriptor, so the two cannot be of different files).
type sealedFile struct {
	body []byte
	sum  string
	info fs.FileInfo
}

// unseal frames the body of a sealed file and checks its hash.
func unseal(raw []byte) (body []byte, sum string, err error) {
	if !utf8.Valid(raw) {
		return nil, "", fmt.Errorf("it is not UTF-8")
	}
	rest, framed := bytes.CutPrefix(raw, []byte(sealHead))
	cut := bytes.LastIndex(rest, []byte(sealMid))
	if !framed || cut < 0 {
		return nil, "", fmt.Errorf("it is not a sealed file")
	}
	body, tail := rest[:cut], rest[cut+len(sealMid):]
	digest := sha256.Sum256(body)
	sum = hex.EncodeToString(digest[:])
	if string(tail) != sum+sealTail {
		return nil, "", fmt.Errorf("its body does not match its hash")
	}
	return body, sum, nil
}

// unreadable is a file system error as the owner is told it: whether the file is there, and not where this process looked.
func unreadable(err error) error {
	if errors.Is(err, fs.ErrNotExist) {
		return errors.New("it is missing")
	}
	return errors.New("it cannot be read")
}

// readSealed reads one file whole, at most maxStoreFile bytes of it: a longer file is cut short, and a cut body is off its hash.
func readSealed(path string) (sealedFile, error) {
	f, err := os.Open(path)
	if err != nil {
		return sealedFile{}, unreadable(err)
	}
	defer f.Close()
	info, statErr := f.Stat()
	raw, readErr := io.ReadAll(io.LimitReader(f, maxStoreFile))
	if statErr != nil || readErr != nil || !info.Mode().IsRegular() {
		return sealedFile{}, errors.New("it cannot be read")
	}
	body, sum, err := unseal(raw)
	if err != nil {
		return sealedFile{}, err
	}
	return sealedFile{body: body, sum: sum, info: info}, nil
}

// storedSpec is the part of `spec.json` this process reads: whose it is, where the room reaches, what each tool does and which
// arguments a card for it must show. The console writes `card_requires` for the tools whose block row names some, and a spec
// without it requires nothing of any tool.
type storedSpec struct {
	Identity struct {
		Name string `json:"name"`
	} `json:"identity"`
	Egress []string `json:"egress"`
	// Origin is where the install came from (`package:<url>#sha256=<hex>`, `registry:<name>` or `checked:<name>`), which the console records in the spec the
	// owner's tap sealed. Only a package's hosts are admitted from the spec itself (packageOrigin).
	Origin string `json:"origin"`
	// Lan is the hosts of the owner's own network the room is pinned to (core/workload/lan.py): the names only, which is all this
	// process needs of an entry. They are not in `egress`, so egress_allowlist is never asked about one, and they count as a host
	// for what a tool can carry out (plugins.go).
	Lan []struct {
		Host string `json:"host"`
	} `json:"lan"`
	Directions   map[string]string   `json:"directions"`
	CardRequires map[string][]string `json:"card_requires"`
	// AskOnly is the tools held at Ask for good (the checked entry's `ask_only`, and every tool that sends to people, which the console writes into it): no setting, card
	// or "always" may put one at Allow. The console refuses to write such a posture (core/plugins/app/postures.py), and this process refuses to read one (parseSettings),
	// because the decision is the sentinel's. A tool the spec gives the direction `send` is held the same, whether or not this list says so: a spec written before the
	// rule is read as the rule would write it, so an Allow beside one turns the connector off with its reason until the console's start-up step has rewritten the files.
	AskOnly []string `json:"ask_only"`
	// OffOnly is the tools the list holds Off for good (the checked entry's `off_only`: a browser's page-reading tools): settings that put one anywhere
	// but off are not the console's (core/plugins/app/postures.py refuses to write them), and this process turns the plugin off rather than read them.
	OffOnly []string `json:"off_only"`
	// SecretNames, Secrets and Capabilities.Files are the private leg (core/plugins/domain/legs.py): a plugin given a secret or a folder of the owner's
	// returns the owner's data, so an ID one of its reads returned asks wherever it goes (read_check.go).
	SecretNames  []string          `json:"secret_names"`
	Secrets      []json.RawMessage `json:"secrets"`
	Capabilities struct {
		Files []json.RawMessage `json:"files"`
	} `json:"capabilities"`
}

// storedTool is the part of an advertised tool this process reads. `inputSchema` is the server's own, pinned by
// the spec's hash of the entry: its property names are the arguments the tool takes, and a string it publishes as
// a default or an enum member is the plugin's own constant (declared_values.go).
type storedTool struct {
	Name        string `json:"name"`
	InputSchema struct {
		Properties map[string]json.RawMessage `json:"properties"`
	} `json:"inputSchema"`
}

// settingsKeys are the keys of a settings body, all required and no other allowed, as the console's parser holds them
// (core/plugins/domain/settings.py, and `seals` beside them): a file that holds more or less is not one it wrote.
var settingsKeys = []string{"tools", "tier_override", "runtime", "files", "seals"}

// parseSettings reads a settings body against the tools the plugin advertises: exactly the keys the console writes, a posture for
// every advertised tool and for no other, each of the three positions, and the seals of the spec and tool list this process loaded. A tool the spec holds
// at Ask for good (`askOnly`) is never at Allow: a body that says so, from a hand edit or a writer that skipped the console's check, is not one the console wrote, and
// every tool of the plugin is off until it is whole again (Off, which is the owner's to say, stays allowed).
func parseSettings(body []byte, advertised, askOnly, offOnly map[string]bool, specSum, toolsSum string) (tools map[string]string, err error) {
	defer func() { err = withCode(err, offSettings) }()
	var raw map[string]json.RawMessage
	if err := json.Unmarshal(body, &raw); err != nil {
		return nil, fmt.Errorf("its settings do not parse")
	}
	for key := range raw {
		if !slices.Contains(settingsKeys, key) {
			return nil, fmt.Errorf("its settings hold %q, which the console never writes", key)
		}
	}
	for _, key := range settingsKeys {
		if _, held := raw[key]; !held {
			return nil, fmt.Errorf("its settings leave out %q", key)
		}
	}
	var seals struct {
		Spec  string `json:"spec"`
		Tools string `json:"tools"`
	}
	if json.Unmarshal(raw["tools"], &tools) != nil || json.Unmarshal(raw["seals"], &seals) != nil {
		return nil, fmt.Errorf("its settings hold tools or seals this gateway cannot read")
	}
	if seals.Spec != specSum || seals.Tools != toolsSum {
		return nil, refusal{offReload, "its settings were written for another spec or tool list than the one loaded " +
			"(a new install waits for a reload)"}
	}
	for tool, posture := range tools {
		if !advertised[tool] {
			return nil, fmt.Errorf("its settings give a posture to %q, which it does not advertise", tool)
		}
		if posture != postureAllow && posture != postureAsk && posture != postureOff {
			return nil, fmt.Errorf("its settings give %q the position %q, and the positions are allow, ask and off", tool, posture)
		}
		if posture == postureAllow && askOnly[tool] {
			return nil, fmt.Errorf("its settings put %q at allow, which its spec holds at ask for good", tool)
		}
		if posture != postureOff && offOnly[tool] {
			return nil, fmt.Errorf("its settings turn %q on, which its spec holds off for good", tool)
		}
	}
	for tool := range advertised {
		if _, given := tools[tool]; !given {
			return nil, fmt.Errorf("its settings give no posture to %q, which it advertises", tool)
		}
	}
	return tools, nil
}

// pluginFiles is a plugin whose spec and tool list were read whole.
type pluginFiles struct {
	hosts, lan []string
	// own is the hosts the spec admits for this plugin's room alone: a package's, which the owner's tap on its card sealed and which never enter the
	// allowlist. Empty for a plugin whose hosts the allowlist admits.
	own               []string
	directions        map[string]string
	askOnly, offOnly  map[string]bool
	requires          map[string][]string
	tools             []storedTool
	specSum, toolsSum string
	// private is the spec's private leg: a secret or a folder of the owner's (storedSpec).
	private bool
}

// readPluginFiles reads `spec.json` and `tools.json` of one plugin and checks them against the directory's name
// and the machine's egress allowlist. The error is the reason the plugin is off.
func readPluginFiles(dir, name string, allowlist []string) (files pluginFiles, err error) {
	stage := offFiles // the kind of refusal an error is: the files, then what is in them, then where the room reaches
	defer func() { err = withCode(err, stage) }()
	specFile, err := readSealed(filepath.Join(dir, "spec.json"))
	if err != nil {
		return pluginFiles{}, fmt.Errorf("spec.json: %v", err)
	}
	toolsFile, err := readSealed(filepath.Join(dir, "tools.json"))
	if err != nil {
		return pluginFiles{}, fmt.Errorf("tools.json: %v", err)
	}
	stage = offSpec
	var spec storedSpec
	if err := json.Unmarshal(specFile.body, &spec); err != nil {
		return pluginFiles{}, fmt.Errorf("spec.json does not parse")
	}
	if spec.Identity.Name != name {
		return pluginFiles{}, fmt.Errorf("spec.json is another connector's")
	}
	var tools []storedTool
	if err := json.Unmarshal(toolsFile.body, &tools); err != nil {
		return pluginFiles{}, fmt.Errorf("tools.json does not parse")
	}
	seen := map[string]bool{}
	for _, tool := range tools {
		if !pluginToolRE.MatchString(tool.Name) || seen[tool.Name] {
			return pluginFiles{}, fmt.Errorf("tools.json holds a tool name this gateway cannot use, or one twice")
		}
		seen[tool.Name] = true
		if _, directed := spec.Directions[tool.Name]; !directed {
			return pluginFiles{}, fmt.Errorf("spec.json gives no direction to %q, which tools.json advertises", tool.Name)
		}
	}
	for tool := range spec.Directions {
		if !seen[tool] {
			return pluginFiles{}, fmt.Errorf("spec.json gives a direction to %q, which tools.json does not advertise", tool)
		}
	}
	if err := checkCardRequires(spec.CardRequires, tools); err != nil {
		return pluginFiles{}, err
	}
	askOnly := map[string]bool{}
	for _, tool := range spec.AskOnly {
		if !seen[tool] {
			return pluginFiles{}, fmt.Errorf("spec.json holds %q at ask for good, and tools.json does not advertise it", tool)
		}
		askOnly[tool] = true
	}
	offOnly := map[string]bool{}
	for _, tool := range spec.OffOnly {
		if !seen[tool] || askOnly[tool] {
			return pluginFiles{}, fmt.Errorf("spec.json holds %q off for good, and tools.json does not advertise it or its spec also holds it at ask", tool)
		}
		offOnly[tool] = true
	}
	// A SEND TO PEOPLE IS HELD AT ASK FOR GOOD, as the console writes it into `ask_only`: read from the sealed direction and the name here as well
	// (sendwords.go), so a spec that predates the rule is refused an Allow rather than read as one. A tool the list holds Off for good stays Off,
	// which is the stricter of the two.
	for tool, how := range spec.Directions {
		if sendsToPeople(tool, how) && !offOnly[tool] {
			askOnly[tool] = true
		}
	}
	stage = offHost
	var own []string
	if packageOrigin(spec.Origin) {
		// A PACKAGE'S HOSTS ARE ADMITTED FOR ITS ROOM, BY THE TAP THAT SEALED THEM, AND FOR NOBODY ELSE: the agent's `web_fetch` reach is the allowlist,
		// which they never enter, and another plugin's call to one is refused as any unlisted host is. Only a name a room can be given is admitted.
		own = spec.Egress
		for _, host := range spec.Egress {
			if !egress.ValidName(host) || egress.PrivateHost(host) {
				return pluginFiles{}, fmt.Errorf("its room reaches %q, which is not a public name a room can be given, so the connector is off until it names another", host)
			}
		}
	} else {
		for _, host := range spec.Egress {
			if !egress.ValidName(host) || !egress.HostAllowed(host, allowlist) {
				return pluginFiles{}, fmt.Errorf("its room reaches %q, which egress_allowlist does not admit: every call "+
					"would be refused one check later, so the connector is off until the host is listed or dropped", host)
			}
		}
	}
	var lan []string
	for _, entry := range spec.Lan {
		lan = append(lan, strings.ToLower(entry.Host))
	}
	return pluginFiles{hosts: spec.Egress, own: own, lan: lan, directions: spec.Directions, askOnly: askOnly, offOnly: offOnly, requires: spec.CardRequires, tools: tools,
		specSum: specFile.sum, toolsSum: toolsFile.sum, private: len(spec.SecretNames)+len(spec.Secrets)+len(spec.Capabilities.Files) > 0}, nil
}

// packageOrigin reports whether a spec was installed from a package (`origin.py`): the one source whose hosts are not on the allowlist, because nobody
// reviewed them before the owner's tap on the card that lists them.
func packageOrigin(origin string) bool { return strings.HasPrefix(origin, "package:") }

// checkCardRequires holds the spec's `card_requires` against the tool list the spec pins: a tool it names is advertised, it asks for
// something, and each argument is one that tool's `inputSchema` takes. A name the tool never takes would be asked of every Ask call
// and given by none, so the plugin is off rather than every call to the tool refused one at a time.
func checkCardRequires(requires map[string][]string, tools []storedTool) error {
	byName := map[string]storedTool{}
	for _, tool := range tools {
		byName[tool.Name] = tool
	}
	for _, name := range slices.Sorted(maps.Keys(requires)) {
		tool, advertised := byName[name]
		switch {
		case !advertised:
			return fmt.Errorf("spec.json asks the card of %q to show arguments, and tools.json does not advertise it", name)
		case len(requires[name]) == 0:
			return fmt.Errorf("spec.json asks the card of %q to show nothing: a tool that requires nothing has no entry", name)
		}
		for _, argument := range requires[name] {
			if _, takes := tool.InputSchema.Properties[argument]; !takes {
				return fmt.Errorf("spec.json asks the card of %q to show %q, which %q does not take", name, argument, name)
			}
		}
	}
	return nil
}

// declare is what the rules know about each advertised tool: its arguments from the server's own schema, the constants that
// schema publishes as defaults and enums, where it reaches, and the direction the spec gives it. A tool with a host is counted as
// a send unless its direction is `read` (effects.Direct).
func (f pluginFiles) declare(name string) (effects.Declarations, error) {
	names := make([]string, 0, len(f.tools))
	arguments := map[string][]string{}
	values := map[string]map[string]effects.Published{}
	for _, tool := range f.tools {
		names = append(names, tool.Name)
		args := make([]string, 0, len(tool.InputSchema.Properties))
		for arg, schema := range tool.InputSchema.Properties {
			args = append(args, arg)
			if published := publishedValues(schema); len(published.Strings)+len(published.Scalars) > 0 {
				if values[tool.Name] == nil {
					values[tool.Name] = map[string]effects.Published{}
				}
				values[tool.Name][arg] = published
			}
		}
		sort.Strings(args)
		arguments[tool.Name] = args
	}
	// A plugin that reaches only the owner's network is declared as one that reaches a host: its tools send to that host, so the levers, the
	// direction rule and rule 8 hold it as they hold a hosted plugin. The destination is a name ruleEgress knows to be the plugin's own (it
	// is never asked of egress_allowlist, which is the public internet's).
	reach := f.hosts
	if len(reach) == 0 {
		reach = f.lan
	}
	declared := effects.DeclareConnector(name, names, reach, arguments)
	if err := declared.Direct(name, f.directions); err != nil {
		return nil, err
	}
	if err := declared.DeclareValues(name, values); err != nil {
		return nil, err
	}
	return declared, nil
}

// publishedValues is the constants an argument's schema gives as its default or as members of its enum: strings that are not blank, and numbers and
// booleans as the text a call spells them with (scalarText, so `10.0` and `10` are one). A null and anything that is no scalar publish nothing.
func publishedValues(schema json.RawMessage) effects.Published {
	var prop struct {
		Default json.RawMessage   `json:"default"`
		Enum    []json.RawMessage `json:"enum"`
	}
	var out effects.Published
	if json.Unmarshal(schema, &prop) != nil {
		return out
	}
	for _, raw := range append([]json.RawMessage{prop.Default}, prop.Enum...) {
		var value any
		if json.Unmarshal(raw, &value) != nil {
			continue
		}
		switch v := value.(type) {
		case string:
			if strings.TrimSpace(v) != "" && !slices.Contains(out.Strings, v) {
				out.Strings = append(out.Strings, v)
			}
		case float64, bool:
			if text := scalarText(v); !slices.Contains(out.Scalars, text) {
				out.Scalars = append(out.Scalars, text)
			}
		}
	}
	return out
}

// storedPluginNames lists the directories of the store that can be a plugin's, sorted.
func storedPluginNames(root string) ([]string, error) {
	entries, err := os.ReadDir(root)
	if err != nil {
		if os.IsNotExist(err) {
			return nil, nil
		}
		return nil, fmt.Errorf("reading the connector store %q: %w", root, err)
	}
	var names []string
	for _, entry := range entries {
		if entry.IsDir() && mcpname.RE.MatchString(entry.Name()) && !slices.Contains(reservedPluginNames, entry.Name()) {
			names = append(names, entry.Name())
		}
	}
	sort.Strings(names)
	return names, nil
}
