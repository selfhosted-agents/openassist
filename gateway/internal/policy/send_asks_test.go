package policy

import (
	"testing"
	"time"

	"openassist/gateway/internal/plugintest"
)

// A SEND TO PEOPLE ASKS EVERY TIME (#102). The console writes every tool that sends into its spec's `ask_only`, and this process reads a `send` direction the same
// way (pluginfile.go), so the tool can be Ask or Off and never Allow. Its card is Allow once and Deny: a tap on it writes no grant whatever scope the door signed,
// and no grant a run or a chat holds covers a call to it. A write at Ask, beside it, is the control: its "Allow for this task" still covers the repeat.

func askedSendCall(span string) ToolCall {
	return googleCall("send_gmail_message", "sa-1", span, map[string]any{"to": "sam@example.com", "subject": "Hi", "body": "Hello"})
}

func askedWriteCall(span string) ToolCall {
	return googleCall("create_event", "sa-1", span, map[string]any{"summary": "Lunch", "start_time": "2027-01-04T12:00", "end_time": "2027-01-04T13:00"})
}

func TestATapOnASendCardWritesNoGrantWhateverScopeItWasSigned(t *testing.T) {
	freshScope(t)
	p, _ := shippedWithPlugins(t, plugintest.Google())
	for _, scope := range []string{ScopeRun, ScopeChat, ScopeChatPrefix, ScopeMark} {
		call := askedSendCall("s-" + scope)
		wantRule(t, "the send at Ask, scope "+scope, p.Authorize(call), DecisionNeedApproval, RuleNeedsApproval)
		wantRule(t, "the tapped send, scope "+scope, p.Authorize(signed(call, "ap-send-"+scope, scope)), DecisionAllow, RuleApproved)
		if grants := LiveGrants(); len(grants) != 0 {
			t.Errorf("a tap signed %q on a send wrote %d grant(s): %+v", scope, len(grants), grants)
		}
		wantRule(t, "the same send, asked again after its tap, scope "+scope, p.Authorize(call), DecisionNeedApproval, RuleNeedsApproval)
	}

	// THE CONTROL: the same tap on a write at Ask writes the run's grant, and the repeat of that call is the grant's.
	write := askedWriteCall("w-1")
	wantRule(t, "the write at Ask", p.Authorize(write), DecisionNeedApproval, RuleNeedsApproval)
	wantRule(t, "the write tapped for this task", p.Authorize(signed(write, "ap-write-run", ScopeRun)), DecisionAllow, RuleApproved)
	if grants := LiveGrants(); len(grants) != 1 {
		t.Fatalf("the control tap wrote %d grant(s), want the one run grant: %+v", len(grants), grants)
	}
	wantRule(t, "the write again, under the run's grant", p.Authorize(write), DecisionAllow, RuleApprovedForTask)
}

func TestNoGrantCoversACallToASend(t *testing.T) {
	freshScope(t)
	p, _ := shippedWithPlugins(t, plugintest.Google())
	for name, call := range map[string]ToolCall{"a send": askedSendCall("s-grant"), "a write": askedWriteCall("w-grant")} {
		grantForRun(call.TraceID, fingerprintGrant(liveFingerprint(call)), time.Hour, grantShown{tool: call.Tool}, "ap-by-hand")
		got := p.Authorize(call)
		if name == "a send" {
			wantRule(t, name+" with a run grant for its exact call", got, DecisionNeedApproval, RuleNeedsApproval)
		} else {
			wantRule(t, name+" with a run grant for its exact call", got, DecisionAllow, RuleApprovedForTask)
		}
	}
}
