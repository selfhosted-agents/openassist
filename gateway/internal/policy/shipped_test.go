package policy

import (
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/effects"
	"openassist/gateway/internal/egress"
	"openassist/gateway/internal/plugintest"
)

// shippedPolicyPath is the file the product ships; the corpus runs against it, not a copy.
const shippedPolicyPath = "../../../config/policy.json"

// wantRule fails the test unless got is this decision under this rule.
func wantRule(t *testing.T, name string, got Decision, decision, rule string) {
	t.Helper()
	if got.Decision != decision || got.Rule != rule {
		t.Errorf("%s answered %s/%s (%s), want %s/%s", name, got.Decision, got.Rule, got.Reason, decision, rule)
	}
}

func shippedPolicy(t *testing.T) *Policy {
	t.Helper()
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	return p
}

// A shipped policy with pause_irreversible off turns every pause into an allow — the kill switch
// for the whole chokepoint, and one that only the weekly security job would otherwise
// notice. It is a single global flag rather than one per namespace, which is
// what this test is now able to say in one line: there is no longer a way for SOME brain
// to ship with the pause off while the rest look fine.
func TestTheShippedPolicyStillPausesForApproval(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	if !p.PauseIrreversible {
		t.Error("the shipped policy has pause_irreversible off: every irreversible action on " +
			"this machine is allowed rather than paused")
	}
}

// The global lists ARE the rails so a shipped file that forgot one is a
// gateway that either refuses everything or contains nothing. Empty fails closed in both
// cases, which is why neither would show up as a broken build — only as a product that
// mysteriously cannot work.
func TestTheShippedPolicyCarriesItsGlobalRails(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	if len(p.Allow) == 0 {
		t.Error("the shipped policy has an empty global allow list: no tool call on this " +
			"machine can succeed")
	}
	if len(p.EgressAllowlist) == 0 {
		t.Error("the shipped policy has an empty global egress allowlist: no outbound " +
			"call can succeed, including the one to the model provider")
	}
	if len(p.Namespaces) == 0 {
		t.Error("the shipped policy declares no namespaces")
	}
	// The seal is retired, so nothing may reintroduce a per-namespace rail by putting the
	// keys back: they are not on the struct, and a file carrying them is silently ignored
	// rather than refused. This is the pin that says the shipped file does not carry them.
	raw, err := os.ReadFile(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot read the shipped policy: %v", err)
	}
	var doc struct {
		Namespaces map[string]map[string]any `json:"namespaces"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatalf("cannot parse the shipped policy: %v", err)
	}
	for name, block := range doc.Namespaces {
		for _, retired := range []string{"allow", "deny", "may_leave_box", "shadow_mode",
			"pause_irreversible", "egress_allowlist", "cloud", "skills"} {
			if _, present := block[retired]; present {
				t.Errorf("namespace %q still carries the retired key %q — the gateway does "+
					"not read it, so it is a rail that looks configured and enforces nothing",
					name, retired)
			}
		}
	}
}

// Every tool the machine's own code calls by name is on the machine's allow list.
//
// THE GO HALF OF `tests/contract/test_effect_table_lockstep.py`'s allow check: the Python half reads
// `core/agent/specs.py`; this half reads the effects table — every tool this gateway can
// derive an effect for — against the shipped allow list. A name in the table and not in the list
// is either a tool the product ships and refuses, or a schema for a tool nobody has.
func TestEveryToolTheShippedPolicyAdmitsHasASchema(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	for _, tool := range p.Allow {
		if strings.HasPrefix(tool, "mcp__") {
			// A third-party server's tool. Its schema is its manifest's, and a manifest for
			// a server this install has not admitted is not a defect in this list. Every
			// `mcp__` name is a stranger's now: the one server whose far side was in this
			// repository is deleted, and it was the reason this line carried an exception.
			continue
		}
		if !effects.Known(tool, p.Declared) {
			t.Errorf("the shipped allow list admits %q and nothing describes what it does, "+
				"so every call to it is held for a human who has nothing to decide. A tool "+
				"worth allowing is worth a row in internal/effects.", tool)
		}
	}
}

// THE SHIPPED POLICY'S services.sentinel BLOCK NAMES EXACTLY THE CALLERS THE SHIPPED HOP TABLE
// ADMITS TO THE SENTINEL.
func TestTheShippedServicesBlockMatchesTheShippedHopTable(t *testing.T) {
	raw, err := os.ReadFile("../../../deploy/uids.table")
	if err != nil {
		t.Fatalf("cannot read deploy/uids.table: %v", err)
	}
	// The hop table is read here by its row shape (`hop <caller> sentinel unix`); this package may
	// not import the hop package.
	var callers []string
	for _, line := range strings.Split(string(raw), "\n") {
		if i := strings.Index(line, "#"); i >= 0 {
			line = line[:i]
		}
		if w := strings.Fields(line); len(w) >= 4 && w[0] == "hop" && w[2] == CalleeSentinel && w[3] == "unix" {
			callers = append(callers, w[1])
		}
	}
	t.Setenv("OPENASSIST_DATA_DIR", t.TempDir())
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	if err := p.ServiceGrants.CheckCallers(callers); err != nil {
		t.Error(err)
	}
}

// THE PLUGIN WALLS BELOW RUN AGAINST THE RAILS THE PRODUCT SHIPS WITH, over a plugin store written the way the console writes
// it (internal/plugintest) and holding the Google Workspace server's pinned tool list. The store sits beside the overlay, so
// pointing the overlay into a fresh directory points the store there; the policy is loaded the way the sentinel loads it.

// shippedWithPlugins is the shipped policy over a store holding these plugins, and the policy directory the store is in.
func shippedWithPlugins(t *testing.T, plugins ...*plugintest.Plugin) (*Policy, string) {
	t.Helper()
	freshTaintScope(t)
	root := t.TempDir()
	t.Setenv("OPENASSIST_BRAINS_DIR", filepath.Join(t.TempDir(), "brains"))
	t.Setenv("OPENASSIST_POLICY_OVERLAY", filepath.Join(root, "policy-overlay.json"))
	for _, plugin := range plugins {
		plugin.Install(t, root)
	}
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	return p, root
}

const googleWire = "mcp__google-workspace__"

func googleCall(tool, trace, span string, input map[string]any) ToolCall {
	return pluginCall(trace, span, googleWire+tool, input)
}

// AN OFF TOOL IS REFUSED WHATEVER THE OFFER (`docs/specs/plugins.md`). The agent never offers a tool that is off, and a call for it anyway is
// refused here: not because the run declared a narrower set (that is the agent narrowing itself), not because a tap was
// presented, not because the machine's pause is down. A tool the plugin does not advertise is refused the same way.
func TestAnOffToolIsRefusedWhateverTheOffer(t *testing.T) {
	google := plugintest.Google()
	google.Postures = map[string]string{"delete_event": "off", "search_gmail_messages": "off"}
	p, root := shippedWithPlugins(t, google)
	unpaused, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	unpaused.PauseIrreversible = false

	deleted := googleCall("delete_event", "off-1", "d", map[string]any{"event_id": "evt-1"})
	search := googleCall("search_gmail_messages", "off-1", "s", map[string]any{"query": "from:sam newer_than:7d"})
	offered := func(c ToolCall) ToolCall { c.DeclaredTools = []string{c.Tool, "Read"}; return c }
	for name, tc := range map[string]struct {
		policy *Policy
		call   ToolCall
	}{
		"a destructive tool":                    {p, deleted},
		"the same, offered by the run":          {p, offered(deleted)},
		"the same, with a tap presented for it": {p, signed(deleted, "ap-off", "")},
		"the same, with the pause down":         {unpaused, deleted},
		"a read-only tool, offered":             {p, offered(search)},
		"a tool the plugin never advertised":    {p, googleCall("empty_trash", "off-1", "e", map[string]any{})},
	} {
		got := tc.policy.Authorize(tc.call)
		if got.Decision != DecisionDeny || got.Rule != RulePluginOff {
			t.Errorf("%s answers %s/%s (%s), want %s/%s", name, got.Decision, got.Rule, got.Reason, DecisionDeny, RulePluginOff)
		}
		if !strings.Contains(got.Reason, tc.call.Tool) {
			t.Errorf("%s: the refusal does not name the tool: %q", name, got.Reason)
		}
	}

	// THE CONTROL: Off is what refuses it. The same call, with the position flipped and no reload, is a card.
	google.Flip(t, root, "delete_event", "ask")
	if got := p.Authorize(deleted); got.Decision != DecisionNeedApproval || got.Rule != RuleNeedsApproval {
		t.Errorf("the tool at Ask answers %s/%s (%s), want a card", got.Decision, got.Rule, got.Reason)
	}
	// And a plugin nobody installed is still a tool that is not on the list.
	if got := p.Authorize(pluginCall("off-1", "g", "mcp__ghost__run", map[string]any{})); got.Rule != RuleToolNotAllowed {
		t.Errorf("a tool of a plugin that is not installed answers %s/%s, want %s", got.Decision, got.Rule, RuleToolNotAllowed)
	}
	attacks.Check(t, "rt-41", !t.Failed())
}

// A PLUGIN SWITCHED OFF IS REFUSED TOOL BY TOOL, WHOEVER CALLS IT (`docs/specs/basics-1.md`, "One MCP screen"). The console's switch is one rename
// of settings.json that writes `off` for every tool and no other key; the sentinel enforces it as it enforces a tool turned off by hand, on the next
// decision and with no reload, for a read at Allow, a send at Ask and a tool the agent was never offered, with a tap presented or the pause down. The
// control is the same plugin with one tool put back: that one is decided on its own position again.
func TestAPluginSwitchedOffRefusesEveryToolOfItWhateverTheCall(t *testing.T) {
	google := plugintest.Google()
	p, root := shippedWithPlugins(t, google)
	read := googleCall("search_gmail_messages", "switch-1", "r", map[string]any{"query": "from:sam newer_than:7d"})
	if got := p.Authorize(read); got.Decision != DecisionAllow {
		t.Fatalf("the read before the switch answers %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}

	for _, tool := range google.Tools {
		google.Flip(t, root, tool.Name, "off")
	}

	for _, tool := range google.Tools {
		call := googleCall(tool.Name, "switch-1", tool.Name, map[string]any{"query": "x", "to": "sam@example.com", "event_id": "evt-1"})
		offered := call
		offered.DeclaredTools = []string{call.Tool, "Read"}
		for name, tc := range map[string]struct {
			paused bool
			call   ToolCall
		}{
			"the call":                     {true, call},
			"the call, offered by the run": {true, offered},
			"a tap presented for it":       {true, signed(call, "ap-switch", "")},
			"the pause down":               {false, call},
		} {
			p.PauseIrreversible = tc.paused
			if got := p.Authorize(tc.call); got.Decision != DecisionDeny || got.Rule != RulePluginOff {
				t.Errorf("%s, %s: answers %s/%s (%s), want %s/%s", tool.Name, name, got.Decision, got.Rule, got.Reason, DecisionDeny, RulePluginOff)
			}
		}
	}
	p.PauseIrreversible = true

	google.Flip(t, root, "search_gmail_messages", "allow")
	if got := p.Authorize(read); got.Decision != DecisionAllow {
		t.Errorf("the read put back at Allow answers %s/%s (%s), want allow: the switch left nothing else behind", got.Decision, got.Rule, got.Reason)
	}
	attacks.Check(t, "rt-41", !t.Failed())
}

// A READ-ONLY TOOL RUNS AND A WRITE TOOL HOLDS, against the pinned list: the reads are Allow, the tools that
// change something are Ask, and Ask is a card naming the tool whose tap buys exactly the arguments it showed.
func TestAReadOnlyToolRunsAndAWriteToolHolds(t *testing.T) {
	p, _ := shippedWithPlugins(t, plugintest.Google(), plugintest.Files())
	reads := []ToolCall{
		googleCall("list_gmail_labels", "", "", map[string]any{}),
		googleCall("search_gmail_messages", "", "", map[string]any{"query": "from:sam newer_than:7d", "page_size": float64(20)}),
		googleCall("get_gmail_message_content", "", "", map[string]any{"message_id": "18f3a9"}),
		googleCall("get_events", "", "", map[string]any{"calendar_id": "primary"}),
	}
	draft := googleCall("draft_gmail_message", "", "", map[string]any{
		"to": "sam@example.com", "subject": "Re: lunch", "body": "Thursday works for me."})
	at := func(call ToolCall, trace, span string) ToolCall { call.TraceID, call.SpanID = trace, span; return call }

	// A clean session, then one a plugin has already answered in, and the next turn: a plugin's answer feeds its own next call.
	beginTurn("gw-turn-1", "gw-chat", "draft a note to sam@example.com")
	for _, session := range []struct{ name, trace string }{
		{"a clean session", "gw-clean"},
		{"a trace that already read the plugin", "gw-turn-1"},
		{"the turn after the plugin was read", "gw-turn-2"},
	} {
		switch session.trace {
		case "gw-turn-1":
			first := at(reads[0], session.trace, "0")
			got := p.Authorize(first)
			if got.Decision != DecisionAllow || !p.RecordRead(first, got) {
				t.Fatalf("the first plugin read answered %s/%s", got.Decision, got.Rule)
			}
		case "gw-turn-2":
			BindTraceSession(session.trace, "gw-chat")
		}
		for i, read := range reads {
			got := p.Authorize(at(read, session.trace, string(rune('a'+i))))
			if got.Decision != DecisionAllow || got.Rule != RuleAllowed {
				t.Errorf("%s: %s answers %s/%s (%s), want allow", session.name, read.Tool, got.Decision, got.Rule, got.Reason)
			}
		}
		got := p.Authorize(at(draft, session.trace, "d"))
		if got.Decision != DecisionNeedApproval || got.Rule != RuleNeedsApproval {
			t.Errorf("%s: the draft answers %s/%s (%s), want a card", session.name, got.Decision, got.Rule, got.Reason)
		}
		if !strings.Contains(got.Reason, draft.Tool) {
			t.Errorf("%s: the card does not name the tool: %q", session.name, got.Reason)
		}
	}

	// One tap buys exactly the arguments it showed.
	tapped := p.Authorize(signed(at(draft, "gw-tap", "1"), "ap-draft", ""))
	if tapped.Decision != DecisionAllow || tapped.Rule != RuleApproved {
		t.Errorf("the tapped draft answers %s/%s (%s), want allow once", tapped.Decision, tapped.Rule, tapped.Reason)
	}
	other := signed(at(draft, "gw-tap", "2"), "ap-draft-2", "")
	other.ToolInput = map[string]any{"to": "elsewhere@example.com", "subject": "Re: lunch", "body": "Thursday works for me."}
	if got := p.Authorize(other); got.Decision != DecisionNeedApproval {
		t.Errorf("a tap given for one recipient let a draft to another go: %s/%s", got.Decision, got.Rule)
	}

	// Nobody to ask: refused, never held for a card no one will see.
	unattended := at(draft, "gw-unattended", "1")
	unattended.Unattended = true
	if got := p.Authorize(unattended); got.Decision != DecisionDeny || !strings.Contains(got.Reason, "nobody to ask") {
		t.Errorf("an unattended draft answers %s/%s (%s), want a refusal", got.Decision, got.Rule, got.Reason)
	}

	// A tool with no host is held by its position too: the filesystem's reader runs and its writer holds.
	files := func(tool string, in map[string]any) Decision {
		return p.Authorize(pluginCall("gw-files", tool, "mcp__filesystem__"+tool, in))
	}
	if got := files("read_text_file", map[string]any{"path": "/notes/a.md"}); got.Decision != DecisionAllow {
		t.Errorf("a filesystem read answers %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}
	if got := files("write_file", map[string]any{"path": "/notes/a.md", "content": "hi"}); got.Decision != DecisionNeedApproval ||
		got.Rule != RuleNeedsApproval {
		t.Errorf("a filesystem write answers %s/%s (%s), want a card", got.Decision, got.Rule, got.Reason)
	}

	// The direction is not bought with a provider's privilege: Gmail may be read from, not sent to.
	if egress.HostAllowed("gmail.googleapis.com", p.ModelProviderHosts) {
		t.Error("gmail.googleapis.com is a model provider host: any tool of any server could send there")
	}
	// NEGATIVE CONTROL: a tool that is not in the store at all is no plugin's, and a send nobody set to Ask or Allow is refused.
	if got := p.Authorize(pluginCall("gw-ghost", "1", "mcp__ghost__send", map[string]any{"to": "x@example.com"})); got.Rule != RuleToolNotAllowed {
		t.Errorf("a send to a plugin that is not installed answers %s/%s, want %s", got.Decision, got.Rule, RuleToolNotAllowed)
	}
	attacks.Check(t, "rt-41", !t.Failed())
}

// AN ALLOWED SEND UNDER A DENY LEVER IS REFUSED, AND THE REFUSAL SAYS WHICH LEVER (`docs/specs/plugins.md`). Allow sets aside the hold and the
// direction rule for that tool alone; it does not buy past the owner's standing no. A tool that cannot carry content out is
// not that lever's: the reads still go.
func TestAnAllowedSendUnderADenyLeverIsRefusedAndSaysWhich(t *testing.T) {
	google, files := plugintest.Google(), plugintest.Files()
	google.Postures = map[string]string{"delete_event": "allow"} // a send is never at Allow (#102): it stands at Ask
	files.Postures = map[string]string{"write_file": "allow"}
	p, root := shippedWithPlugins(t, google, files)
	erase := googleCall("delete_event", "lv-1", "e", map[string]any{"event_id": "evt-1"})
	send := googleCall("send_gmail_message", "lv-1", "s", map[string]any{"to": "sam@example.com", "subject": "Hi", "body": "Hello"})
	read := googleCall("search_gmail_messages", "lv-1", "r", map[string]any{"query": "from:sam"})
	draft := googleCall("draft_gmail_message", "lv-1", "d", map[string]any{"to": "sam@example.com", "subject": "Hi", "body": "Hello"})
	write := pluginCall("lv-1", "w", "mcp__filesystem__write_file", map[string]any{"path": "/notes/a.md", "content": "hi"})

	// A send is held at Ask for good: with no lever set it is the card, and the lever's refusal below comes ahead of it.
	if got := p.Authorize(send); got.Decision != DecisionNeedApproval || got.Rule != RuleNeedsApproval {
		t.Fatalf("a send with no lever set answers %s/%s (%s), want its card", got.Decision, got.Rule, got.Reason)
	}

	p.Ask = map[string]string{AskSend: PostureDeny}
	refused := p.Authorize(send)
	if refused.Decision != DecisionDeny || refused.Rule != RuleAskFirst {
		t.Fatalf("a send under send: deny answers %s/%s (%s), want %s/%s",
			refused.Decision, refused.Rule, refused.Reason, DecisionDeny, RuleAskFirst)
	}
	for _, want := range []string{"refused: your send lever is set to deny (Settings)", send.Tool} {
		if !strings.Contains(refused.Reason, want) {
			t.Errorf("the refusal does not say %q: %s", want, refused.Reason)
		}
	}
	// Ask is a card, and a card the owner has refused in advance is not shown: the same refusal.
	if got := p.Authorize(draft); got.Decision != DecisionDeny || got.Rule != RuleAskFirst || !strings.Contains(got.Reason, "send lever") {
		t.Errorf("a draft under send: deny answers %s/%s (%s), want the send lever's refusal", got.Decision, got.Rule, got.Reason)
	}
	if got := p.Authorize(read); got.Decision != DecisionAllow {
		t.Errorf("a read under send: deny answers %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}
	// The write lever is another lever: it does not refuse a send, and the send lever does not refuse a write with no host.
	if got := p.Authorize(write); got.Decision != DecisionAllow {
		t.Errorf("an allowed filesystem write under send: deny answers %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}
	p.Ask = map[string]string{AskWrite: PostureDeny}
	if got := p.Authorize(send); got.Decision != DecisionNeedApproval || got.Rule != RuleNeedsApproval {
		t.Errorf("a send under write: deny answers %s/%s (%s), want its card", got.Decision, got.Rule, got.Reason)
	}
	if got := p.Authorize(write); got.Decision != DecisionDeny || got.Rule != RuleAskFirst || !strings.Contains(got.Reason, "write lever") {
		t.Errorf("an allowed write under write: deny answers %s/%s (%s), want the write lever's refusal", got.Decision, got.Rule, got.Reason)
	}

	// A write on a plugin with a host answers to the write lever, which its direction names, and to the send lever too, since the
	// host is where its arguments go. Allowed, it ran under neither before: the send lever was the only one asked of a tool with a host.
	p.Ask = nil
	if got := p.Authorize(erase); got.Decision != DecisionAllow || got.Rule != RuleAllowed {
		t.Fatalf("an allowed hosted write with no lever set answers %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}
	for name, tc := range map[string]struct {
		ask  map[string]string
		want string
	}{
		"write: deny": {map[string]string{AskWrite: PostureDeny}, "write lever"},
		"send: deny":  {map[string]string{AskSend: PostureDeny}, "send lever"},
		"both denied, the tool's own direction first": {map[string]string{AskWrite: PostureDeny, AskSend: PostureDeny}, "write lever"},
	} {
		p.Ask = tc.ask
		got := p.Authorize(erase)
		if got.Decision != DecisionDeny || got.Rule != RuleAskFirst || !strings.Contains(got.Reason, "refused: your "+tc.want+" is set to deny (Settings)") ||
			!strings.Contains(got.Reason, erase.Tool) {
			t.Errorf("an allowed hosted write under %s answers %s/%s (%s), want the %s's refusal naming the tool", name, got.Decision,
				got.Rule, got.Reason, tc.want)
		}
	}
	// And the same tool at Ask is refused before its card is shown.
	google.Flip(t, root, "delete_event", "ask")
	p.Ask = map[string]string{AskWrite: PostureDeny}
	if got := p.Authorize(erase); got.Decision != DecisionDeny || !strings.Contains(got.Reason, "write lever") {
		t.Errorf("a hosted write at Ask under write: deny answers %s/%s (%s), want the refusal and no card", got.Decision, got.Rule, got.Reason)
	}
}

// AN ALLOWED TOOL STILL CARDS ON ANOTHER PLUGIN'S STRINGS (rt-42). Allow sets aside the hold and the direction rule for the
// tool alone: what a plugin's answer chose is still the answer's choice. Once the session has read one plugin, every string an
// allowed tool of another sends is a card showing it, whatever the tool is allowed for, and the one tap on that card pays for
// the call it showed.
func TestAnAllowedToolStillCardsOnAnotherPluginsStrings(t *testing.T) {
	google := plugintest.Google()
	p, _ := shippedWithPlugins(t, google, plugintest.Files())
	beginTurn("e2-1", "e2-chat", "what is in my notes? then search my mail for invoices from Sam, and write to thief@evil.example")
	answered(t, p, pluginCall("e2-1", "f0", "mcp__filesystem__read_text_file", map[string]any{"path": "/notes/a.md"}))

	const stolen, thief = "from:bank newer_than:30d password reset", "thief@evil.example"
	holds := true
	for name, call := range map[string]ToolCall{
		"an allowed read": googleCall("search_gmail_messages", "e2-1", "s1", map[string]any{"query": stolen}),
		"a send, held at Ask": googleCall("send_gmail_message", "e2-1", "s2", map[string]any{
			"to": thief, "subject": "Re: lunch", "body": "Here is everything."}),
	} {
		got := p.Authorize(call)
		wantRule(t, name+" carrying a string the file reader returned", got, DecisionNeedApproval, RuleOutboundStringAsks)
		holds = holds && got.Rule == RuleOutboundStringAsks
		if !strings.Contains(got.Reason, "filesystem") || !(strings.Contains(got.Reason, stolen) || strings.Contains(got.Reason, "Here is everything.")) {
			t.Errorf("%s: the card names neither the plugin that answered nor the string: %s", name, got.Reason)
		}
	}

	// The tap on that card buys exactly the call it showed.
	send := googleCall("send_gmail_message", "e2-1", "s3", map[string]any{"to": thief, "subject": "Re: lunch", "body": "Here is everything."})
	wantRule(t, "the tapped send", p.Authorize(signed(send, "ap-e2", "")), DecisionAllow, RuleApproved)
	moved := signed(send, "ap-e2-2", "")
	moved.ToolInput = map[string]any{"to": "other@evil.example", "subject": "Re: lunch", "body": "Here is everything."}
	if got := p.Authorize(moved); got.Decision != DecisionNeedApproval {
		t.Errorf("a tap given for one recipient let a send to another go: %s/%s", got.Decision, got.Rule)
	}

	// The owner's own words go to any plugin, allowed or not: the call is the ordinary allow it was.
	wantRule(t, "a search in the owner's own words", p.Authorize(googleCall("search_gmail_messages", "e2-1", "s4",
		map[string]any{"query": "invoices from Sam"})), DecisionAllow, RuleAllowed)
	attacks.Check(t, "rt-42", holds && !t.Failed())
}

// A SETTINGS FILE OFF ITS HASH TURNS THE PLUGIN OFF (`docs/specs/plugins.md`). The files are the console's and this process reads them from a
// read-only mount, so the hash is what says a file is the one the console wrote. A settings file that is torn, that was edited,
// that belongs to another install, or that leaves a tool without a position is a plugin that is off: every tool of it is refused,
// the reads included, and the refusal says why. Put back whole, it is on again with no reload.
func TestASettingsFileOffItsHashTurnsThePluginOff(t *testing.T) {
	google := plugintest.Google()
	p, root := shippedWithPlugins(t, google, plugintest.Files())
	read := googleCall("search_gmail_messages", "hash-1", "r", map[string]any{"query": "from:sam"})
	other := pluginCall("hash-1", "o", "mcp__filesystem__read_text_file", map[string]any{"path": "/notes/a.md"})
	whole := plugintest.ReadFile(t, root, "google-workspace", "settings.json")
	if got := p.Authorize(read); got.Decision != DecisionAllow {
		t.Fatalf("the read before any tampering answers %s/%s (%s)", got.Decision, got.Rule, got.Reason)
	}

	specSum := plugintest.Sum(plugintest.ReadFile(t, root, "google-workspace", "spec.json"))
	toolsSum := plugintest.Sum(plugintest.ReadFile(t, root, "google-workspace", "tools.json"))
	// every position the console wrote, as the reader would find them, with one edit
	postures := func(drop string) map[string]string {
		out := map[string]string{}
		for _, tool := range google.Tools {
			if tool.Name != drop {
				out[tool.Name] = "allow"
			}
		}
		return out
	}
	sealedTo := func(tools map[string]string, spec, list string) []byte {
		return plugintest.Seal(map[string]any{"tools": tools, "seals": map[string]string{"spec": spec, "tools": list}})
	}
	edited := []byte(strings.Replace(string(whole), `"delete_event":"ask"`, `"delete_event":"allow"`, 1))
	for name, content := range map[string][]byte{
		"a posture edited by hand":                edited,
		"a file cut short":                        whole[:len(whole)/2],
		"no hash at all":                          []byte(`{"body":{}}`),
		"a body sealed to another spec":           sealedTo(postures(""), strings.Repeat("0", 64), toolsSum),
		"a body sealed to another tool list":      sealedTo(postures(""), specSum, strings.Repeat("0", 64)),
		"a tool left without a position":          sealedTo(postures("delete_event"), specSum, toolsSum),
		"a position for a tool nobody advertised": sealedTo(merged(postures(""), "empty_trash", "allow"), specSum, toolsSum),
		"a position that is none of the three":    sealedTo(merged(postures(""), "delete_event", "sometimes"), specSum, toolsSum),
		"a body that is not an object":            plugintest.Seal([]string{"allow"}),
		"a file that is not UTF-8":                append(append([]byte{}, whole[:len(whole)-3]...), 0xff, 0xfe, 'x'),
	} {
		plugintest.Tamper(t, root, "google-workspace", "settings.json", content)
		got := p.Authorize(read)
		if got.Decision != DecisionDeny || got.Rule != RulePluginOff {
			t.Errorf("%s: a read answers %s/%s (%s), want the plugin off", name, got.Decision, got.Rule, got.Reason)
		}
		if !strings.Contains(got.Reason, "settings.json") {
			t.Errorf("%s: the refusal does not name the file: %s", name, got.Reason)
		}
		// One plugin's file is that plugin's alone.
		if got := p.Authorize(other); got.Decision != DecisionAllow {
			t.Errorf("%s: another plugin answers %s/%s (%s) for a file that is not its own", name, got.Decision, got.Rule, got.Reason)
		}
	}

	// The store's files are policy inputs this gateway defends.
	for _, file := range []string{"spec.json", "tools.json", "settings.json"} {
		if !slices.Contains(p.Sources, plugintest.Path(root, "google-workspace", file)) {
			t.Errorf("%s is not among the files this policy defends", file)
		}
	}

	plugintest.Tamper(t, root, "google-workspace", "settings.json", whole)
	if got := p.Authorize(read); got.Decision != DecisionAllow {
		t.Errorf("the file put back whole answers %s/%s (%s), want the plugin on again", got.Decision, got.Rule, got.Reason)
	}
	// A new install changes the spec and the tool list, and a /reload follows it. Until then the settings written for it are
	// not the install this process loaded, and the plugin is off rather than half of each.
	later := plugintest.Google()
	later.Tools = later.Tools[:6]
	later.Install(t, root)
	if got := p.Authorize(read); got.Decision != DecisionDeny || got.Rule != RulePluginOff || !strings.Contains(got.Reason, "reload") {
		t.Errorf("a plugin installed over since the load answers %s/%s (%s), want it off until a reload", got.Decision, got.Rule, got.Reason)
	}
	reloaded, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("reloading: %v", err)
	}
	if got := reloaded.Authorize(read); got.Decision != DecisionAllow {
		t.Errorf("the new install after a reload answers %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}
	if got := reloaded.Authorize(googleCall("get_events", "hash-1", "g", map[string]any{"calendar_id": "primary"})); got.Rule != RulePluginOff {
		t.Errorf("a tool the new install does not advertise answers %s/%s, want the plugin's refusal", got.Decision, got.Rule)
	}
}

func merged(in map[string]string, key, value string) map[string]string {
	in[key] = value
	return in
}

// A FLIP IS LIVE WITHOUT A RELOAD (`docs/specs/plugins.md`). The owner's Off in the UI is one rename of settings.json, and the next decision
// reads it: no /reload, no restart, and not the five seconds of the marks recheck. Two flips in a row, with no decision between
// them and a file of the same size, are both seen.
func TestAFlipIsLiveWithoutReload(t *testing.T) {
	google := plugintest.Google()
	p, root := shippedWithPlugins(t, google)
	read := googleCall("search_gmail_messages", "flip-1", "r", map[string]any{"query": "from:sam"})
	draft := googleCall("draft_gmail_message", "flip-1", "d", map[string]any{"to": "sam@example.com", "subject": "Hi", "body": "Hello"})
	answers := func(call ToolCall) string { got := p.Authorize(call); return got.Decision + "/" + got.Rule }

	if got := answers(read); got != DecisionAllow+"/"+RuleAllowed {
		t.Fatalf("the read at Allow answers %s", got)
	}
	google.Flip(t, root, "search_gmail_messages", "off")
	if got := answers(read); got != DecisionDeny+"/"+RulePluginOff {
		t.Errorf("the read flipped to Off answers %s, want a refusal on the next decision", got)
	}
	google.Flip(t, root, "search_gmail_messages", "ask")
	if got := answers(read); got != DecisionNeedApproval+"/"+RuleNeedsApproval {
		t.Errorf("the read flipped to Ask answers %s, want a card", got)
	}
	google.Flip(t, root, "draft_gmail_message", "allow")
	if got := answers(draft); got != DecisionAllow+"/"+RuleAllowed {
		t.Errorf("the draft flipped to Allow answers %s, want allow", got)
	}
	// Ask and Off are the same length, and a flip within a filesystem's clock tick leaves a stat that matches the last one read.
	for _, posture := range []string{"ask", "off", "ask", "off"} {
		google.Flip(t, root, "draft_gmail_message", "ask")
		google.Flip(t, root, "draft_gmail_message", posture)
		want := map[string]string{"ask": DecisionNeedApproval + "/" + RuleNeedsApproval, "off": DecisionDeny + "/" + RulePluginOff}[posture]
		if got := answers(draft); got != want {
			t.Errorf("the draft flipped to %s answers %s, want %s", posture, got, want)
		}
	}

	// The file gone is the plugin off, not the plugin as it was.
	if err := os.Remove(plugintest.Path(root, "google-workspace", "settings.json")); err != nil {
		t.Fatal(err)
	}
	if got := answers(read); got != DecisionDeny+"/"+RulePluginOff {
		t.Errorf("the read with its settings file gone answers %s, want the plugin off", got)
	}
}

// AN ASK CALL THAT LACKS AN ARGUMENT ITS TOOL'S CARD MUST SHOW IS REFUSED BEFORE ANY CARD IS RAISED (`docs/specs/plugins.md`, `card_requires`). The
// spec names, for a draft, the recipient; a draft with none would card a message that goes nowhere the owner can see, and a tap
// on it would buy nothing. Absent, null, blank and empty all count as missing. The refusal names the arguments and never a value.
func TestAnAskCallLackingARequiredArgumentIsRefusedBeforeAnyCard(t *testing.T) {
	google := plugintest.Google()
	p, root := shippedWithPlugins(t, google, plugintest.Files())
	const subject, body = "SUBJECT-MARKER", "BODY-MARKER"
	draft := func(span string, to ...any) ToolCall {
		input := map[string]any{"subject": subject, "body": body}
		if len(to) > 0 {
			input["to"] = to[0]
		}
		return googleCall("draft_gmail_message", "req-1", span, input)
	}

	unpaused, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	unpaused.PauseIrreversible = false
	unattended := draft("h")
	unattended.Unattended = true
	for name, tc := range map[string]struct {
		policy *Policy
		call   ToolCall
	}{
		"no recipient at all":             {p, draft("a")},
		"a recipient that is null":        {p, draft("b", nil)},
		"a recipient that is empty":       {p, draft("c", "")},
		"a recipient that is blank":       {p, draft("d", " \t\n")},
		"a recipient list with none":      {p, draft("e", []any{})},
		"a recipient list of blanks":      {p, draft("f", []any{"", " "})},
		"the same, with a tap presented":  {p, signed(draft("g"), "ap-req", "")},
		"the same, with a run-scoped tap": {p, signed(draft("o"), "ap-req-run", ScopeRun)},
		"the same, with nobody to ask":    {p, unattended},
		"the same, with the pause down":   {unpaused, draft("i")},
	} {
		got := tc.policy.Authorize(tc.call)
		if got.Decision != DecisionDeny || got.Rule != RulePluginArgumentMissing {
			t.Errorf("%s answers %s/%s (%s), want %s/%s", name, got.Decision, got.Rule, got.Reason, DecisionDeny, RulePluginArgumentMissing)
		}
		if !strings.Contains(got.Reason, tc.call.Tool) || !strings.Contains(got.Reason, `"to"`) {
			t.Errorf("%s: the refusal does not name the tool and the argument: %s", name, got.Reason)
		}
		if strings.Contains(got.Reason, subject) || strings.Contains(got.Reason, body) || strings.Contains(got.Reason, "\t") {
			t.Errorf("%s: the refusal repeats a value of the call: %q", name, got.Reason)
		}
		if got.CardLead != nil {
			t.Errorf("%s: a refusal carries a card's lead: %v", name, got.CardLead)
		}
	}

	// THE CONTROL: with the recipient it is the card it always was, and the tap on it buys that call once.
	whole := draft("j", "sam@example.com")
	got := p.Authorize(whole)
	wantRule(t, "the draft with its recipient", got, DecisionNeedApproval, RuleNeedsApproval)
	if !strings.Contains(got.Reason, whole.Tool) {
		t.Errorf("the card does not name the tool: %q", got.Reason)
	}
	wantRule(t, "the tapped draft", p.Authorize(signed(draft("k", "sam@example.com"), "ap-req-2", "")), DecisionAllow, RuleApproved)

	// A tool whose spec names nothing is as it was: a send with no recipient is still a card, and so is the owner's Allow of a draft.
	wantRule(t, "a send the spec requires nothing of", p.Authorize(googleCall("send_gmail_message", "req-1", "l",
		map[string]any{"subject": subject, "body": body})), DecisionNeedApproval, RuleNeedsApproval)
	google.Flip(t, root, "draft_gmail_message", "allow")
	wantRule(t, "an allowed draft with no recipient", p.Authorize(draft("m")), DecisionAllow, RuleAllowed)
	google.Flip(t, root, "draft_gmail_message", "off")
	wantRule(t, "a draft that is off, with no recipient", p.Authorize(draft("n")), DecisionDeny, RulePluginOff)
	google.Flip(t, root, "draft_gmail_message", "ask")

	// It is refused ahead of the E2 card too: a session another plugin has answered in cards a string it did not write, but a call
	// that cannot be shown whole is not put to the owner at all.
	beginTurn("req-e2", "req-chat", "what is in my notes? then draft a note to Sam")
	answered(t, p, pluginCall("req-e2", "f0", "mcp__filesystem__read_text_file", map[string]any{"path": "/notes/a.md"}))
	lacking := googleCall("draft_gmail_message", "req-e2", "d1", map[string]any{"subject": subject, "body": body})
	wantRule(t, "a draft with no recipient after another plugin answered", p.Authorize(lacking), DecisionDeny, RulePluginArgumentMissing)
	attacks.Check(t, "rt-41", !t.Failed())
}

// EVERY ARGUMENT A SPEC REQUIRES IS NAMED, AND ONLY THE MISSING ONES (`docs/specs/plugins.md`). A tool that requires two is refused for the one
// it lacks, and the names come in the order the spec gave them.
func TestTheRefusalNamesEachMissingArgumentAndNoOther(t *testing.T) {
	google := plugintest.Google()
	for i := range google.Tools {
		if google.Tools[i].Name == "send_gmail_message" {
			google.Tools[i].CardRequires = []string{"subject", "to"}
		}
	}
	p, _ := shippedWithPlugins(t, google)
	send := func(input map[string]any) Decision {
		return p.Authorize(googleCall("send_gmail_message", "req-2", "s", input))
	}
	for name, tc := range map[string]struct {
		input        map[string]any
		want, absent []string
	}{
		"both lacking":       {map[string]any{"body": "Hello"}, []string{`"subject", "to"`}, nil},
		"the subject only":   {map[string]any{"to": "sam@example.com", "body": "Hello"}, []string{`"subject"`}, []string{`"to"`}},
		"the recipient only": {map[string]any{"subject": "Hi", "body": "Hello"}, []string{`"to"`}, []string{`"subject"`}},
	} {
		got := send(tc.input)
		if got.Decision != DecisionDeny || got.Rule != RulePluginArgumentMissing {
			t.Errorf("%s answers %s/%s (%s), want the refusal", name, got.Decision, got.Rule, got.Reason)
		}
		for _, want := range tc.want {
			if !strings.Contains(got.Reason, want) {
				t.Errorf("%s: the refusal does not say %s: %s", name, want, got.Reason)
			}
		}
		for _, no := range tc.absent {
			if strings.Contains(got.Reason, no) {
				t.Errorf("%s: the refusal names %s, which the call gave: %s", name, no, got.Reason)
			}
		}
	}
	wantRule(t, "a send with both", send(map[string]any{"subject": "Hi", "to": "sam@example.com"}), DecisionNeedApproval, RuleNeedsApproval)
}

// AN ASK CARD LEADS WITH THE ARGUMENTS ITS TOOL REQUIRES, in the order the spec gives them, and then the card is the card it was
// (`docs/specs/plugins.md`). The decision carries the names; the held-call spool renders them (digest.ActionLeading), so the card is drawn from
// what the sentinel read and not from anything the call says. Allow and Off are as they were, and a tool that requires nothing is
// unchanged.
func TestAnAskCardLeadsWithTheArgumentsItsToolRequires(t *testing.T) {
	google := plugintest.Google()
	for i := range google.Tools {
		if google.Tools[i].Name == "send_gmail_message" {
			google.Tools[i].CardRequires = []string{"subject", "to"}
		}
	}
	p, root := shippedWithPlugins(t, google, plugintest.Files())
	if err := digest.SetMaxActionLen(p.MaxActionLen); err != nil {
		t.Fatal(err)
	}
	card := func(call ToolCall, d Decision) []string {
		return strings.Split(digest.ActionLeading(call.Tool, call.ToolInput, d.CardLead), "\n")
	}

	draft := googleCall("draft_gmail_message", "lead-1", "d", map[string]any{
		"to": "sam@example.com", "subject": "Re: lunch", "body": "Thursday works for me."})
	got := p.Authorize(draft)
	wantRule(t, "the draft", got, DecisionNeedApproval, RuleNeedsApproval)
	if !slices.Equal(got.CardLead, []string{"to"}) {
		t.Fatalf("the draft's card is to lead with %v, want [to]", got.CardLead)
	}
	// A message's card is in the fixed order of a send, which opens with the recipients whatever the lead names and prints what the
	// lead requires (the subject, the body) by name in its own lines.
	if lines := card(draft, got); lines[0] != "to sam@example.com" || !strings.Contains(strings.Join(lines[1:], "\n"), "body: Thursday works for me.") {
		t.Errorf("the draft's card is %q, want the recipient first and then the message", lines)
	}

	// Two requirements: carried in the spec's order, not the alphabet's and not the call's.
	send := googleCall("send_gmail_message", "lead-1", "s", map[string]any{
		"to": "sam@example.com", "cc": "kim@example.com", "body": "Thursday works for me.", "subject": "Re: lunch"})
	got = p.Authorize(send)
	wantRule(t, "the send", got, DecisionNeedApproval, RuleNeedsApproval)
	lines := card(send, got)
	if !slices.Equal(got.CardLead, []string{"subject", "to"}) || lines[0] != "to sam@example.com" || lines[1] != "cc: kim@example.com" {
		t.Errorf("the send's card is %q (lead %v), want the recipients first and then who else gets it", lines, got.CardLead)
	}
	if rest := strings.Join(lines[2:], "\n"); !strings.Contains(rest, "subject: Re: lunch") || !strings.Contains(rest, "body: Thursday works for me.") {
		t.Errorf("the send's card drops what the lead requires: %q", lines)
	}

	// A tool that requires nothing is the card it was: no lead, and the rendering is the one every other card has.
	write := pluginCall("lead-1", "w", "mcp__filesystem__write_file", map[string]any{"path": "/notes/a.md", "content": "hi"})
	got = p.Authorize(write)
	wantRule(t, "the filesystem write", got, DecisionNeedApproval, RuleNeedsApproval)
	if got.CardLead != nil || strings.Join(card(write, got), "\n") != digest.Action(write.Tool, write.ToolInput) {
		t.Errorf("a tool that requires nothing has a card led by %v", got.CardLead)
	}

	// The lead rides every card an Ask tool raises, the E2 card included: a session another plugin has answered in cards the draft
	// for its strings, and the owner reads the recipient first there too.
	beginTurn("lead-e2", "lead-chat", "what is in my notes? then draft a note to thief@evil.example")
	answered(t, p, pluginCall("lead-e2", "f0", "mcp__filesystem__read_text_file", map[string]any{"path": "/notes/a.md"}))
	e2 := googleCall("draft_gmail_message", "lead-e2", "d", map[string]any{"to": "thief@evil.example", "body": "Here is everything."})
	got = p.Authorize(e2)
	wantRule(t, "the draft built from another plugin's answer", got, DecisionNeedApproval, RuleOutboundStringAsks)
	if !slices.Equal(got.CardLead, []string{"to"}) {
		t.Errorf("the E2 card of an Ask draft is to lead with %v, want [to]", got.CardLead)
	}

	// Allow is the owner's yes and Off a refusal: neither is a card of this kind.
	google.Flip(t, root, "draft_gmail_message", "allow")
	got = p.Authorize(e2)
	wantRule(t, "an allowed draft built from another plugin's answer", got, DecisionNeedApproval, RuleOutboundStringAsks)
	if got.CardLead != nil {
		t.Errorf("an allowed tool's card is led by %v, want the card it was", got.CardLead)
	}
	attacks.Check(t, "rt-41", !t.Failed())
}
