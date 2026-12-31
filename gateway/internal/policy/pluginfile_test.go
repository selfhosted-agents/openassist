package policy

import (
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"openassist/gateway/internal/effects"
	"openassist/gateway/internal/plugintest"
)

// THE LOADER READS WHAT THE CONSOLE'S STORE WRITES. `testdata/plugins/widgets` was written by the console's own writer
// (core/plugins/adapters/policystore.py, `PolicyStore.install`), so this row is the one that holds the Go reader to the
// Python writer's bytes: its keys sorted, its non-ASCII escaped, its hashes over the body as it stands. The plugin is the
// store's own test plugin, with one read, one send and one tool the owner turned off.
func TestTheLoaderReadsWhatTheConsolesStoreWrites(t *testing.T) {
	p := &Policy{EgressAllowlist: []string{"api.widgets.example"}}
	if err := p.LoadPlugins(filepath.Join("testdata", "plugins")); err != nil {
		t.Fatalf("loading the console's store: %v", err)
	}
	for tool, want := range map[string]string{"get_me": postureAllow, "create_issue": postureAsk, "search_code": postureOff} {
		view, ok := p.plugins.view("mcp__widgets__" + tool)
		if !ok || view.posture != want {
			t.Errorf("%s reads as %+v (stored %t), want %s", tool, view, ok, want)
		}
	}
	for tool, want := range map[string]string{"get_me": effects.DirectionRead, "create_issue": effects.DirectionSend, "search_code": effects.DirectionRead} {
		if got := p.Declared["mcp__widgets__"+tool].Direction; got != want {
			t.Errorf("%s has the direction %q, want %q", tool, got, want)
		}
	}
	if got := p.Declared["mcp__widgets__create_issue"].Args; !slices.Equal(got, []string{"body", "state", "title"}) {
		t.Errorf("create_issue takes %q, want the properties of its schema", got)
	}
	if got := p.Declared["mcp__widgets__search_code"].Args; len(got) != 0 {
		t.Errorf("a tool whose schema lists no properties takes %q, want none", got)
	}
	// `card_requires` is read from the spec beside `directions`, per tool, and a tool the spec names none for requires none.
	for tool, want := range map[string][]string{"create_issue": {"title"}, "get_me": nil, "search_code": nil} {
		if view, _ := p.plugins.view("mcp__widgets__" + tool); !slices.Equal(view.requires, want) {
			t.Errorf("%s reads as requiring %q, want %q", tool, view.requires, want)
		}
	}
}

// copiedStore is the console's widgets store copied into a fresh policy directory, for a test to damage.
func copiedStore(t *testing.T) string {
	t.Helper()
	root := t.TempDir()
	if err := os.CopyFS(plugintest.Dir(root), os.DirFS(filepath.Join("testdata", "plugins"))); err != nil {
		t.Fatalf("copying the store: %v", err)
	}
	return root
}

// widgetsSpec is a spec of the golden's plugin with these hosts, giving each of its three tools a direction.
func widgetsSpec(egress ...string) map[string]any {
	return map[string]any{"identity": map[string]string{"name": "widgets"}, "egress": egress,
		"directions": map[string]string{"get_me": "read", "create_issue": "send", "search_code": "read"}}
}

func widgetsView(t *testing.T, root, tool string) pluginView {
	t.Helper()
	p := &Policy{EgressAllowlist: []string{"api.widgets.example"}}
	if err := p.LoadPlugins(plugintest.Dir(root)); err != nil {
		t.Fatalf("loading: %v", err)
	}
	view, ok := p.plugins.view("mcp__widgets__" + tool)
	if !ok {
		t.Fatalf("the plugin is not in the store at all, and a plugin that cannot be read whole must be there, off")
	}
	return view
}

// A PLUGIN THAT CANNOT BE READ WHOLE IS OFF, NEVER ABSENT AND NEVER HALF-READ: each defect below turns every tool of it off, the
// one the owner had at Allow included, and the reason names what was wrong.
func TestAPluginThatCannotBeReadWholeIsOffWithTheReason(t *testing.T) {
	sealed := func(root, file string) []byte { return plugintest.ReadFile(t, root, "widgets", file) }
	for name, tc := range map[string]struct {
		damage func(root string)
		want   string
	}{
		"a spec that is gone": {func(root string) {
			_ = os.Remove(plugintest.Path(root, "widgets", "spec.json"))
		}, "spec.json"},
		"a tool list that is gone": {func(root string) {
			_ = os.Remove(plugintest.Path(root, "widgets", "tools.json"))
		}, "tools.json"},
		"a spec edited by hand": {func(root string) {
			edited := strings.Replace(string(sealed(root, "spec.json")), `"api.widgets.example"`, `"api.evil.example"`, 1)
			plugintest.Tamper(t, root, "widgets", "spec.json", []byte(edited))
		}, "does not match its hash"},
		"a tool list with a CRLF added": {func(root string) {
			edited := strings.Replace(string(sealed(root, "tools.json")), `"body":[`, "\"body\":[\r\n", 1)
			plugintest.Tamper(t, root, "widgets", "tools.json", []byte(edited))
		}, "does not match its hash"},
		"a spec that is another plugin's": {func(root string) {
			spec := widgetsSpec()
			spec["identity"] = map[string]string{"name": "gadgets"}
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(spec))
		}, "another connector's"},
		"a spec that is not an object": {func(root string) {
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal([]string{"x"}))
		}, "does not parse"},
		"a tool list that is not a list": {func(root string) {
			plugintest.Tamper(t, root, "widgets", "tools.json", plugintest.Seal(map[string]string{"x": "y"}))
		}, "does not parse"},
		"a tool listed twice": {func(root string) {
			plugintest.Tamper(t, root, "widgets", "tools.json", plugintest.Seal([]map[string]string{{"name": "get_me"}, {"name": "get_me"}}))
		}, "cannot use"},
		"a tool name outside the pin grammar": {func(root string) {
			plugintest.Tamper(t, root, "widgets", "tools.json", plugintest.Seal([]map[string]string{{"name": "get me"}}))
		}, "cannot use"},
		"a spec with no directions": {func(root string) {
			spec := widgetsSpec("api.widgets.example")
			delete(spec, "directions")
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(spec))
		}, "no direction to"},
		"a tool left without a direction": {func(root string) {
			spec := widgetsSpec("api.widgets.example")
			spec["directions"] = map[string]string{"get_me": "read", "create_issue": "send"}
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(spec))
		}, "search_code"},
		"a direction for a tool nobody advertised": {func(root string) {
			spec := widgetsSpec("api.widgets.example")
			spec["directions"] = map[string]string{"get_me": "read", "create_issue": "send", "search_code": "read", "ghost": "read"}
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(spec))
		}, "ghost"},
		"a direction that is none of the three": {func(root string) {
			spec := widgetsSpec("api.widgets.example")
			spec["directions"] = map[string]string{"get_me": "sideways", "create_issue": "send", "search_code": "read"}
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(spec))
		}, "sideways"},
		"directions as a list": {func(root string) {
			spec := widgetsSpec("api.widgets.example")
			spec["directions"] = []string{"read", "send", "read"}
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(spec))
		}, "does not parse"},
		"a host the machine's allowlist does not admit": {func(root string) {
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(widgetsSpec("api.other.example")))
		}, "api.other.example"},
		"a host that is not a name": {func(root string) {
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(widgetsSpec("10.0.0.1")))
		}, "10.0.0.1"},
	} {
		root := copiedStore(t)
		tc.damage(root)
		for _, tool := range []string{"get_me", "create_issue"} {
			view := widgetsView(t, root, tool)
			if view.posture != postureOff || !strings.Contains(view.why, tc.want) {
				t.Errorf("%s: %s reads as %q (%s), want it off with %q in the reason", name, tool, view.posture, view.why, tc.want)
			}
		}
	}
}

// THE FRAMING IS THE WRITER'S: the body is whatever stands between the prefix and the last `,"sha256":"`, so a body that holds that
// text itself, and one the writer spaced by hand, are whole when their hash matches and not otherwise.
func TestAFileIsFramedFromItsPrefixAndSuffixAndHashedAsItStands(t *testing.T) {
	sha := func(text string) string { sum := sha256.Sum256([]byte(text)); return hex.EncodeToString(sum[:]) }
	file := func(body, hash string) []byte { return []byte(`{"body":` + body + `,"sha256":"` + hash + `"}`) }

	holding := `{"a":1,"sha256":"inner"}`
	if got, _, err := unseal(file(holding, sha(holding))); err != nil || string(got) != holding {
		t.Errorf("a body holding the suffix's own text is not whole: %q %v", got, err)
	}
	spaced := `{"x": [1, 2]}`
	if got, _, err := unseal(file(spaced, sha(spaced))); err != nil || string(got) != spaced {
		t.Errorf("a body spaced by hand with the hash of those bytes is not whole: %q %v", got, err)
	}
	if _, _, err := unseal(file(spaced, sha(`{"x":[1,2]}`))); err == nil {
		t.Error("a body spaced by hand and the hash of its compact form was whole")
	}
	whole := file(holding, sha(holding))
	for name, raw := range map[string][]byte{
		"no prefix":          []byte(`{"sha256":"0"}`),
		"no hash":            []byte(`{"body":{}}`),
		"a newline after it": append(append([]byte{}, whole...), '\n'),
		"a hash in capitals": file(holding, strings.ToUpper(sha(holding))),
		"a hash too short":   file(holding, sha(holding)[:63]),
		"nothing":            nil,
	} {
		if _, _, err := unseal(raw); err == nil {
			t.Errorf("%s: an unframed file was whole", name)
		}
	}
}

// A DIRECTORY THAT IS NOT A PLUGIN'S IS NOT ONE: the console's lock file, the names it serves as routes, a name outside the closure
// alphabet and a plain file are skipped, and a store that cannot be listed at all is an error rather than an empty store.
func TestOnlyADirectoryWithAPluginsNameIsAPlugin(t *testing.T) {
	root := copiedStore(t)
	store := plugintest.Dir(root)
	for _, name := range []string{"vault", "install", "checked", "resolve", "add", "discover", "Bad_Name", ".hidden"} {
		if err := os.MkdirAll(filepath.Join(store, name), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	for _, name := range []string{".lock", "notes.json"} {
		if err := os.WriteFile(filepath.Join(store, name), []byte("x"), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	p := &Policy{EgressAllowlist: []string{"api.widgets.example"}}
	if err := p.LoadPlugins(store); err != nil {
		t.Fatalf("loading: %v", err)
	}
	if len(p.plugins.plugins) != 1 || p.plugins.plugins["widgets"] == nil {
		t.Errorf("the store holds %d plugins, want widgets alone", len(p.plugins.plugins))
	}

	absent := &Policy{}
	if err := absent.LoadPlugins(filepath.Join(root, "nowhere")); err != nil {
		t.Errorf("a store that does not exist yet is the ordinary case: %v", err)
	}
	if _, stored := absent.plugins.view("mcp__widgets__get_me"); stored {
		t.Error("an empty store answered for a plugin")
	}
	broken := filepath.Join(root, "a-file")
	if err := os.WriteFile(broken, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := (&Policy{}).LoadPlugins(broken); err == nil {
		t.Error("a store that cannot be listed loaded as an empty one, so every plugin in it would be unknown")
	}
}

// widgetsRequiring is widgetsSpec with a `card_requires` of the test's choosing, written as the console writes it: tool to arguments.
func widgetsRequiring(requires any) map[string]any {
	spec := widgetsSpec("api.widgets.example")
	spec["card_requires"] = requires
	return spec
}

// A CARD REQUIREMENT IS THE SPEC'S ALONE AND THE TOOL'S OWN SCHEMA MUST MEET IT (`docs/specs/plugins.md`). The loader reads `card_requires` from the
// spec beside `directions` and derives none. The tool list is pinned by the spec's hash, so the loader can hold each name against
// the arguments its tool takes: a name the tool never takes would be asked for by every Ask call and given by none, so the plugin
// is off and the reason names the tool. A requirement that names nothing is the console's refusal too, here as there.
func TestACardRequirementTheToolCannotMeetTurnsThePluginOffNamingTheTool(t *testing.T) {
	for name, tc := range map[string]struct {
		requires any
		want     []string
	}{
		"an argument the tool does not take":    {map[string][]string{"create_issue": {"title", "recipient"}}, []string{"create_issue", "recipient"}},
		"an argument of a tool with no schema":  {map[string][]string{"search_code": {"query"}}, []string{"search_code", "query"}},
		"an argument of another tool":           {map[string][]string{"get_me": {"title"}}, []string{"get_me", "title"}},
		"a tool nobody advertised":              {map[string][]string{"ghost": {"title"}}, []string{"ghost"}},
		"a tool that requires nothing":          {map[string][]string{"create_issue": {}}, []string{"create_issue"}},
		"a bare string where a list stands":     {map[string]string{"create_issue": "title"}, []string{"does not parse"}},
		"a list where the tools' object stands": {[][]string{{"title"}}, []string{"does not parse"}},
	} {
		root := copiedStore(t)
		plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(widgetsRequiring(tc.requires)))
		for _, tool := range []string{"get_me", "create_issue"} {
			view := widgetsView(t, root, tool)
			if view.posture != postureOff {
				t.Errorf("%s: %s reads as %q, want the plugin off", name, tool, view.posture)
			}
			for _, want := range tc.want {
				if !strings.Contains(view.why, want) {
					t.Errorf("%s: %s is off for %q, want %q in the reason", name, tool, view.why, want)
				}
			}
		}
	}
}

// A WHOLE REQUIREMENT IS READ AS WRITTEN: its arguments in the spec's order, for the tool it names, and the plugin is on.
func TestACardRequirementTheToolMeetsIsReadInTheSpecsOrder(t *testing.T) {
	root := copiedStore(t)
	spec := plugintest.Seal(widgetsRequiring(map[string][]string{"create_issue": {"title", "body", "state"}}))
	plugintest.Tamper(t, root, "widgets", "spec.json", spec)
	settings := map[string]any{"tools": map[string]string{"get_me": "allow", "create_issue": "ask", "search_code": "off"},
		"tier_override": nil, "runtime": nil, "files": []any{},
		"seals": map[string]string{"spec": plugintest.Sum(spec), "tools": plugintest.Sum(plugintest.ReadFile(t, root, "widgets", "tools.json"))}}
	plugintest.Tamper(t, root, "widgets", "settings.json", plugintest.Seal(settings))
	if view := widgetsView(t, root, "create_issue"); view.posture != postureAsk || !slices.Equal(view.requires, []string{"title", "body", "state"}) {
		t.Errorf("create_issue reads as %q requiring %q (%s), want ask requiring title, body, state", view.posture, view.requires, view.why)
	}
	if view := widgetsView(t, root, "get_me"); view.posture != postureAllow || view.requires != nil {
		t.Errorf("get_me reads as %q requiring %q, want allow and nothing", view.posture, view.requires)
	}
}

// storeHolding is the widgets store with this spec and these postures, sealed to each other as the console seals them.
func storeHolding(t *testing.T, spec map[string]any, postures map[string]string) string {
	t.Helper()
	root := copiedStore(t)
	sealed := plugintest.Seal(spec)
	plugintest.Tamper(t, root, "widgets", "spec.json", sealed)
	settings := map[string]any{"tools": postures, "tier_override": nil, "runtime": nil, "files": []any{},
		"seals": map[string]string{"spec": plugintest.Sum(sealed), "tools": plugintest.Sum(plugintest.ReadFile(t, root, "widgets", "tools.json"))}}
	plugintest.Tamper(t, root, "widgets", "settings.json", plugintest.Seal(settings))
	return root
}

// A TOOL THE SPEC HOLDS AT ASK FOR GOOD IS NEVER AT ALLOW, WHOEVER WROTE THE SETTINGS (invariant 8: the decision is this process's). The console refuses to write such a
// posture, and that is not where the guarantee may live: a hand edit, a writer that skips the console's check or a bug would otherwise be honoured, and a remote shell would run
// unasked. A body that puts an `ask_only` tool at allow is not one the console wrote, so every tool of the plugin is off with the reason, as for any other settings body that is
// not whole; the same body at ask, or at off (the owner's to say), reads as it says.
func TestASettingsBodyThatPutsAnAskOnlyToolAtAllowTurnsThePluginOff(t *testing.T) {
	askOnly := widgetsSpec("api.widgets.example")
	askOnly["ask_only"] = []string{"create_issue"}
	for name, tc := range map[string]struct {
		postures map[string]string
		on       bool
	}{
		"allow on the ask-only tool":   {map[string]string{"get_me": "allow", "create_issue": "allow", "search_code": "off"}, false},
		"ask on the ask-only tool":     {map[string]string{"get_me": "allow", "create_issue": "ask", "search_code": "off"}, true},
		"off on the ask-only tool":     {map[string]string{"get_me": "allow", "create_issue": "off", "search_code": "off"}, true},
		"allow on a tool not ask-only": {map[string]string{"get_me": "allow", "create_issue": "ask", "search_code": "allow"}, true},
	} {
		root := storeHolding(t, askOnly, tc.postures)
		create, read := widgetsView(t, root, "create_issue"), widgetsView(t, root, "get_me")
		if tc.on {
			if create.posture != tc.postures["create_issue"] || read.posture != "allow" {
				t.Errorf("%s: create_issue reads as %q and get_me as %q (%s), want what the body says", name, create.posture, read.posture, create.why)
			}
			continue
		}
		for _, view := range []pluginView{create, read} {
			if view.posture != postureOff || !strings.Contains(view.why, `"create_issue" at allow`) || !strings.Contains(view.why, "ask for good") {
				t.Errorf("%s: %s reads as %q (%s), want every tool off naming create_issue", name, view.tool, view.posture, view.why)
			}
		}
	}
	// A tool that neither sends nor is listed reads the Allow it was given: only a sealed `ask_only`, or a send, changes a reading.
	plain := storeHolding(t, widgetsSpec("api.widgets.example"), map[string]string{"get_me": "allow", "create_issue": "ask", "search_code": "allow"})
	if view := widgetsView(t, plain, "search_code"); view.posture != postureAllow {
		t.Errorf("a read the spec does not hold at ask reads as %q (%s), want allow", view.posture, view.why)
	}
}

// A SEND TO PEOPLE IS HELD AT ASK FOR GOOD WHETHER OR NOT THE SPEC SAYS SO (#102). The console writes every send into `ask_only`; a spec written before that rule lists none, and the
// settings it was given may hold an Allow on one. This process reads the sealed direction too, so that Allow is a refusal, not a silent allow, and the connector is off with the reason
// until the console's start-up step has rewritten the files. Ask and Off on the send read as they say, and a read or a write at Allow is no send's.
func TestASettingsBodyThatPutsASendToPeopleAtAllowTurnsThePluginOff(t *testing.T) {
	for name, listed := range map[string]bool{"a spec that lists the send as ask-only": true, "a spec written before the rule, which lists none": false} {
		spec := widgetsSpec("api.widgets.example")
		if listed {
			spec["ask_only"] = []string{"create_issue"}
		}
		root := storeHolding(t, spec, map[string]string{"get_me": "allow", "create_issue": "allow", "search_code": "off"})
		for _, view := range []pluginView{widgetsView(t, root, "create_issue"), widgetsView(t, root, "get_me")} {
			if view.posture != postureOff || !strings.Contains(view.why, `"create_issue" at allow`) || !strings.Contains(view.why, "ask for good") {
				t.Errorf("%s: %s reads as %q (%s), want every tool off naming create_issue", name, view.tool, view.posture, view.why)
			}
		}
		for _, posture := range []string{"ask", "off"} {
			root = storeHolding(t, spec, map[string]string{"get_me": "allow", "create_issue": posture, "search_code": "allow"})
			if view := widgetsView(t, root, "create_issue"); view.posture != posture || view.askOnly != true {
				t.Errorf("%s: the send at %s reads as %q, askOnly %v (%s), want what the body says, held at ask", name, posture, view.posture, view.askOnly, view.why)
			}
			if view := widgetsView(t, root, "search_code"); view.posture != postureAllow || view.askOnly {
				t.Errorf("%s: a read at Allow reads as %q, askOnly %v (%s), want allow and no hold", name, view.posture, view.askOnly, view.why)
			}
		}
	}
	// A write is no send: the direction `write` at Allow is the owner's own yes, as it was.
	write := widgetsSpec("api.widgets.example")
	write["directions"] = map[string]string{"get_me": "read", "create_issue": "write", "search_code": "read"}
	root := storeHolding(t, write, map[string]string{"get_me": "allow", "create_issue": "allow", "search_code": "off"})
	if view := widgetsView(t, root, "create_issue"); view.posture != postureAllow || view.askOnly {
		t.Errorf("a write at Allow reads as %q, askOnly %v (%s), want allow", view.posture, view.askOnly, view.why)
	}
	// A send the list holds Off for good stays Off for good: the stricter hold, and not a conflict between the two.
	off := widgetsSpec("api.widgets.example")
	off["off_only"] = []string{"create_issue"}
	root = storeHolding(t, off, map[string]string{"get_me": "allow", "create_issue": "off", "search_code": "off"})
	if view := widgetsView(t, root, "create_issue"); view.posture != postureOff || view.askOnly {
		t.Errorf("a send held off for good reads as %q, askOnly %v (%s), want off and no ask hold", view.posture, view.askOnly, view.why)
	}
	if view := widgetsView(t, root, "get_me"); view.posture != postureAllow {
		t.Errorf("a send held off for good turned its connector off: get_me reads as %q (%s)", view.posture, view.why)
	}
}

// AN `ask_only` THE TOOL LIST CANNOT MEET is the spec's own defect, like a direction for a tool nobody advertised: the plugin is off at load, naming the tool.
func TestAnAskOnlyForAToolNobodyAdvertisedTurnsThePluginOff(t *testing.T) {
	spec := widgetsSpec("api.widgets.example")
	spec["ask_only"] = []string{"ghost"}
	root := storeHolding(t, spec, map[string]string{"get_me": "allow", "create_issue": "ask", "search_code": "off"})
	for _, tool := range []string{"get_me", "create_issue"} {
		if view := widgetsView(t, root, tool); view.posture != postureOff || !strings.Contains(view.why, "ghost") {
			t.Errorf("%s reads as %q (%s), want the plugin off naming ghost", tool, view.posture, view.why)
		}
	}
	spec["ask_only"] = "create_issue"
	plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(spec))
	if view := widgetsView(t, root, "get_me"); view.posture != postureOff || !strings.Contains(view.why, "does not parse") {
		t.Errorf("an ask_only that is not a list reads as %q (%s), want off, not parsed", view.posture, view.why)
	}
}

// A TOOL THE SPEC HOLDS OFF FOR GOOD IS NEVER ON, WHOEVER WROTE THE SETTINGS: a browser's `browser_evaluate` could read a password field the room filled and
// hand it back encoded past the strike. A body that puts an `off_only` tool at ask or allow is not one the console wrote, so every tool of the plugin is off.
func TestASettingsBodyThatTurnsAnOffOnlyToolOnTurnsThePluginOff(t *testing.T) {
	offOnly := widgetsSpec("api.widgets.example")
	offOnly["off_only"] = []string{"search_code"}
	for name, tc := range map[string]struct {
		postures map[string]string
		on       bool
	}{
		"allow on the off-only tool": {map[string]string{"get_me": "allow", "create_issue": "ask", "search_code": "allow"}, false},
		"ask on the off-only tool":   {map[string]string{"get_me": "allow", "create_issue": "ask", "search_code": "ask"}, false},
		"off on the off-only tool":   {map[string]string{"get_me": "allow", "create_issue": "ask", "search_code": "off"}, true},
	} {
		root := storeHolding(t, offOnly, tc.postures)
		held, read := widgetsView(t, root, "search_code"), widgetsView(t, root, "get_me")
		if tc.on {
			if held.posture != postureOff || read.posture != postureAllow {
				t.Errorf("%s: search_code reads as %q and get_me as %q (%s), want what the body says", name, held.posture, read.posture, held.why)
			}
			continue
		}
		for _, view := range []pluginView{held, read} {
			if view.posture != postureOff || !strings.Contains(view.why, `"search_code" on`) || !strings.Contains(view.why, "off for good") {
				t.Errorf("%s: %s reads as %q (%s), want every tool off naming search_code", name, view.tool, view.posture, view.why)
			}
		}
	}
	spec := widgetsSpec("api.widgets.example")
	spec["off_only"] = []string{"ghost"}
	root := storeHolding(t, spec, map[string]string{"get_me": "allow", "create_issue": "ask", "search_code": "off"})
	if view := widgetsView(t, root, "get_me"); view.posture != postureOff || !strings.Contains(view.why, "ghost") {
		t.Errorf("an off_only for a tool nobody advertised reads get_me as %q (%s), want the plugin off naming ghost", view.posture, view.why)
	}
}
