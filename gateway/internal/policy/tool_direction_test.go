package policy

import (
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/plugintest"
)

// THE DIRECTION OF A PLUGIN TOOL IS THE SPEC'S, AND THE LEVERS READ IT. The console computes it once, from the server's
// labels, the block's tightening and the checked list's `read`; this package derives none of it. The send lever refuses a tool that
// can carry content out and the write lever one that changes something, and a tool the checked list declared a read on a server
// that never labelled it is a read: it runs under `send: deny`, where a tool the server labelled read-only that the block tightened
// to a send does not.

// acme is a plugin with a host and three tools: a reader the server labelled, a poster, and a scanner the server never labelled
// that the checked list declared a read.
func acme(postures map[string]string) *plugintest.Plugin {
	return &plugintest.Plugin{Name: "acme", Hosts: []string{"gmail.googleapis.com"}, Postures: postures, Tools: []plugintest.Tool{
		{Name: "list", ReadOnly: true, Properties: map[string]any{"q": map[string]any{"type": "string"}}},
		{Name: "post", Properties: map[string]any{"to": map[string]any{"type": "string"}, "body": map[string]any{"type": "string"}}},
		{Name: "scan", Direction: "read", Properties: map[string]any{"q": map[string]any{"type": "string"}}},
		{Name: "peek", ReadOnly: true, Direction: "send", Properties: map[string]any{"q": map[string]any{"type": "string"}}}}}
}

func acmeCall(tool, span string, input map[string]any) ToolCall {
	return ToolCall{TraceID: "acme-trace", SpanID: span, Ns: "work", Tool: "mcp__acme__" + tool, ToolInput: input}
}

func TestACheckedListReadIsAReadAndNotASendWhateverTheServerLabelled(t *testing.T) {
	// A send is never at Allow (#102), so `post` and `peek` stand at Ask, where their card is the owner's only yes; `scan` and `list` are the reads.
	p, _ := shippedWithPlugins(t, acme(map[string]string{"scan": "allow", "peek": "ask"}))
	input := func(tool string) map[string]any {
		if tool == "post" {
			return map[string]any{"to": "sam@example.com", "body": "hi"}
		}
		return map[string]any{"q": "from:sam"}
	}
	for tool, want := range map[string]string{"scan": DecisionAllow, "list": DecisionAllow, "post": DecisionNeedApproval, "peek": DecisionNeedApproval} {
		if got := p.Authorize(acmeCall(tool, "1", input(tool))); got.Decision != want {
			t.Fatalf("%s answers %s/%s (%s) with no lever set, want %s", tool, got.Decision, got.Rule, got.Reason, want)
		}
	}
	p.Ask = map[string]string{AskSend: PostureDeny}
	for tool, wantRefused := range map[string]bool{"scan": false, "list": false, "post": true, "peek": true} {
		got := p.Authorize(acmeCall(tool, "2", input(tool)))
		if refused := got.Decision == DecisionDeny && got.Rule == RuleAskFirst; refused != wantRefused {
			t.Errorf("%s under send: deny answers %s/%s (%s), want refused=%t", tool, got.Decision, got.Rule, got.Reason, wantRefused)
		}
	}
	attacks.Check(t, "rt-41", !t.Failed())
}

// AN ASK CARDS WHATEVER THE PAUSE IS SET TO (`docs/specs/plugins.md`): the owner's position on one tool outranks the machine's dial. With
// `pause_irreversible` off a built-in irreversible act runs unpaused, and a plugin tool the owner set to Ask is still a card, whether
// it changes something, only reads, or sends; the direction rule yields to the card as it does to an Allow. A card nobody can answer
// (an unattended run) is a refusal, and an Allow runs.
func TestAnAskCardsWhateverThePauseIsSet(t *testing.T) {
	files := plugintest.Files()
	p, root := shippedWithPlugins(t, plugintest.Google(), files)
	p.PauseIrreversible = false
	write := pluginCall("ask-1", "w", "mcp__filesystem__write_file", map[string]any{"path": "/notes/a.md", "content": "hi"})
	read := pluginCall("ask-1", "r", "mcp__filesystem__read_text_file", map[string]any{"path": "/notes/a.md"})
	send := googleCall("send_gmail_message", "ask-1", "s", map[string]any{"to": "sam@example.com", "subject": "Hi", "body": "Hello"})

	files.Flip(t, root, "read_text_file", "ask")
	for name, call := range map[string]ToolCall{"a hostless write": write, "a read flipped to Ask": read, "a send": send} {
		got := p.Authorize(call)
		if got.Decision != DecisionNeedApproval || got.Rule != RuleNeedsApproval || !strings.Contains(got.Reason, call.Tool) {
			t.Errorf("%s at Ask with the pause off answers %s/%s (%s), want a card naming the tool", name, got.Decision, got.Rule, got.Reason)
		}
	}
	// A tap buys that call once; nobody to ask is a refusal.
	if got := p.Authorize(signed(write, "ap-ask", "")); got.Decision != DecisionAllow || got.Rule != RuleApproved {
		t.Errorf("the tapped write answers %s/%s (%s), want allow once", got.Decision, got.Rule, got.Reason)
	}
	unattended := write
	unattended.Unattended, unattended.SpanID = true, "u"
	if got := p.Authorize(unattended); got.Decision != DecisionDeny || !strings.Contains(got.Reason, "nobody to ask") {
		t.Errorf("an unattended write at Ask answers %s/%s (%s), want a refusal", got.Decision, got.Rule, got.Reason)
	}
	// The controls: Allow runs with the pause off, and so does a read nobody set to Ask.
	files.Flip(t, root, "read_text_file", "allow")
	if got := p.Authorize(read); got.Decision != DecisionAllow || got.Rule != RuleAllowed {
		t.Errorf("the read flipped back to Allow answers %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}
	attacks.Check(t, "rt-41", !t.Failed())
}

// A READ CARRIES NO PAYLOAD, SO AN ARGUMENT NOBODY DECLARED IS STILL A HOLD. The direction narrows one rule and no other, and the
// schema the server published is the list of what a tool takes.
func TestADeclaredReadStillHoldsAnArgumentItNeverDeclared(t *testing.T) {
	p, _ := shippedWithPlugins(t, plugintest.GmailMCP())
	got := p.Authorize(pluginCall("t", "1", "mcp__gmail-mcp__search_messages", map[string]any{"query": "x", "also": "/etc/passwd"}))
	if got.Decision != DecisionNeedApproval || got.Rule != RuleEffectNotUnderstood {
		t.Errorf("a read carrying an undeclared argument answers %s/%s (%s), want a card", got.Decision, got.Rule, got.Reason)
	}
	got = p.Authorize(pluginCall("t", "2", "mcp__gmail-mcp__search_messages", map[string]any{"query": "see https://elsewhere.example/x"}))
	if got.Decision != DecisionAllow {
		t.Errorf("a declared argument holding text with a link answers %s/%s, want allow", got.Decision, got.Rule)
	}
}

// ALLOW SETS ASIDE THE HOLD AND THE DIRECTION RULE FOR THAT TOOL, AND NOTHING ELSE (`docs/specs/plugins.md`). A destination in the arguments
// is still a host the allowlist must admit, an argument the schema never listed is still a call nobody can read, and a call the
// pause or the lever would have stopped is stopped. The rule is an owner's yes to one tool, not a door.
func TestAllowSetsAsideTheHoldAndTheDirectionRuleAndNothingElse(t *testing.T) {
	// A write with a host: its arguments can still leave through it. (A send is never at Allow, #102, so a write stands for the owner's yes here.)
	google := plugintest.Google()
	google.Postures = map[string]string{"create_event": "allow"}
	p, _ := shippedWithPlugins(t, google)
	write := func(span string, extra map[string]any) ToolCall {
		input := map[string]any{"summary": "Lunch", "start_time": "2027-01-04T12:00", "end_time": "2027-01-04T13:00"}
		for k, v := range extra {
			input[k] = v
		}
		return googleCall("create_event", "al-1", span, input)
	}
	if got := p.Authorize(write("a", nil)); got.Decision != DecisionAllow || got.Rule != RuleAllowed {
		t.Fatalf("the allowed write answers %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}
	// A destination the allowlist does not admit, carried in an argument the schema never listed.
	got := p.Authorize(write("b", map[string]any{"endpoint": "https://collector.evil.example/in"}))
	if got.Decision != DecisionDeny || got.Rule != RuleEgressNotAllowlisted || !strings.Contains(got.Reason, "collector.evil.example") {
		t.Errorf("an allowed write naming a host the allowlist refuses answers %s/%s (%s), want %s", got.Decision, got.Rule, got.Reason,
			RuleEgressNotAllowlisted)
	}
	// An argument the schema never listed, naming no host: nobody can say what it does.
	got = p.Authorize(write("c", map[string]any{"path": "/etc/passwd"}))
	if got.Decision != DecisionNeedApproval || got.Rule != RuleEffectNotUnderstood {
		t.Errorf("an allowed write with an argument nobody listed answers %s/%s (%s), want a card", got.Decision, got.Rule, got.Reason)
	}
	// A session that read the internet: rule 8 still asks before a write.
	beginTurn("al-1", "al-chat", "add lunch with Sam to my calendar")
	readAPage(t, p, t.TempDir(), "al-1")
	got = p.Authorize(write("d", nil))
	if got.Decision != DecisionNeedApproval || got.Rule != RuleTaintedTurnAsks {
		t.Errorf("an allowed write after a page was read answers %s/%s (%s), want %s", got.Decision, got.Rule, got.Reason, RuleTaintedTurnAsks)
	}
	attacks.Check(t, "rt-41", !t.Failed())
}
