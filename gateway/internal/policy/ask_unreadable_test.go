package policy

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/plugintest"
)

// A PLUGIN CALL THE GATEWAY CANNOT READ IS `effect-not-understood` AT ASK AS AT ALLOW (rt-31). The console files a plugin tool's Ask hold
// (`irreversible-needs-approval`) as one tap, and the model chooses the arguments: one the pinned schema does not list makes the effect
// unreadable (effects/unclaimed.go). Filing that call under the Ask hold would turn the password card it gets at Allow into a one-tap one,
// on Authorize and on the Preview a mode's card is judged by. An ordinary readable write at Ask stays the Ask hold.

func googleAt(t *testing.T, posture string) *Policy {
	t.Helper()
	google := plugintest.Google()
	google.Postures = map[string]string{"modify_event": posture}
	p, _ := shippedWithPlugins(t, google)
	return p
}

func modifyEvent(trace, span string, extra map[string]any) ToolCall {
	input := map[string]any{"event_id": "evt-1", "summary": "lunch"}
	for k, v := range extra {
		input[k] = v
	}
	return googleCall("modify_event", trace, span, input)
}

var unlistedArgument = map[string]any{"notify_everyone": "yes"}

func TestAnUnreadablePluginCallAtAskIsEffectNotUnderstood(t *testing.T) {
	p := googleAt(t, "ask")
	call := modifyEvent("au-1", "a", unlistedArgument)
	wantRule(t, "an unlisted argument at Ask", p.Authorize(call), DecisionNeedApproval, RuleEffectNotUnderstood)
	if got := p.Preview(call); got.Decision != DecisionNeedApproval || got.Rule != RuleEffectNotUnderstood {
		t.Errorf("the mode card's verdict on an unreadable call at Ask is %s/%s, want %s/%s", got.Decision, got.Rule,
			DecisionNeedApproval, RuleEffectNotUnderstood)
	}
}

func TestAnUnreadablePluginCallAtAllowIsUnchanged(t *testing.T) {
	p := googleAt(t, "allow")
	call := modifyEvent("au-2", "a", unlistedArgument)
	wantRule(t, "an unlisted argument at Allow", p.Authorize(call), DecisionNeedApproval, RuleEffectNotUnderstood)
	if got := p.Preview(call); got.Rule != RuleEffectNotUnderstood {
		t.Errorf("the verdict on an unreadable call at Allow is %s/%s", got.Decision, got.Rule)
	}
}

func TestAReadablePluginWriteAtAskIsStillTheAskHold(t *testing.T) {
	p := googleAt(t, "ask")
	call := modifyEvent("au-3", "a", nil)
	wantRule(t, "a readable write at Ask", p.Authorize(call), DecisionNeedApproval, RuleNeedsApproval)
	if got := p.Preview(call); got.Rule != RuleNeedsApproval || got.Irreversible {
		t.Errorf("the verdict on a readable write at Ask is %s/%s irreversible=%v, want the Ask hold", got.Decision, got.Rule, got.Irreversible)
	}
}

// THE SAME THREE CALLS ACROSS THE TWO LANGUAGES (gateway/testdata/plugin-ask-cards.json): the rule this gateway files each under, over the
// console's own `widgets` plugin, is the rule the console's decide route is driven with, and there the first two ask for the password.
func TestThePluginAskCardsTheConsoleClassifiesAreTheOnesThisGatewayFiles(t *testing.T) {
	body, err := os.ReadFile(filepath.Join("..", "..", "testdata", "plugin-ask-cards.json"))
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		Plugin, Tool string
		Cases        []struct {
			Name, Posture, Decision, Rule string
			Input                         map[string]any `json:"tool_input"`
			Irreversible                  bool
			AfterAnotherPlugin            bool `json:"after_another_plugin"`
		}
	}
	if err := json.Unmarshal(body, &fixture); err != nil {
		t.Fatal(err)
	}
	if len(fixture.Cases) < 6 {
		t.Fatalf("only %d cases", len(fixture.Cases))
	}
	for i, c := range fixture.Cases {
		// tests/plugins/widgets.py: a send whose create_issue lists one argument. Its host is left out, since the shipped allowlist does
		// not admit it and the plugin would be off; the console's classifier never reads the host.
		// A send is never at Allow (#102), so the cases at Allow are the same tool as a write: the rule a call is filed under does not depend on which.
		direction := "send"
		if c.Posture == "allow" {
			direction = "write"
		}
		widgets := &plugintest.Plugin{Name: fixture.Plugin, Postures: map[string]string{fixture.Tool: c.Posture},
			Tools: []plugintest.Tool{
				{Name: "get_me", ReadOnly: true},
				{Name: fixture.Tool, Direction: direction, Properties: map[string]any{"title": map[string]any{"type": "string"}}},
			}}
		trace := "pac-" + string(rune('a'+i))
		p, _ := shippedWithPlugins(t, widgets, plugintest.Time())
		if c.AfterAnotherPlugin {
			beginTurn(trace, trace+"-chat", "what time is it in Tokyo")
			answered(t, p, timeCall(trace, "t", "Asia/Tokyo"))
		}
		call := pluginCall(trace, "s", "mcp__"+fixture.Plugin+"__"+fixture.Tool, c.Input)
		wantRule(t, c.Name, p.Authorize(call), c.Decision, c.Rule)
		if got := p.Preview(call); got.Decision != c.Decision || got.Rule != c.Rule || got.Irreversible != c.Irreversible {
			t.Errorf("%s: Preview = %+v, the console is driven with %s/%s irreversible=%v", c.Name, got, c.Decision, c.Rule, c.Irreversible)
		}
	}
	attacks.Check(t, "rt-31", !t.Failed())
}
