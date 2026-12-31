package policy

import (
	"strings"
	"testing"

	"openassist/gateway/internal/plugintest"
)

func TestANameSaysItSendsAsTheConsoleReadsIt(t *testing.T) {
	for _, tc := range []struct {
		name, how string
		want      bool
	}{
		{"send_gmail_message", "send", true}, {"anything", "send", true},
		{"post_comment", "write", true}, {"postComment", "write", true}, {"HTMLPost", "write", true}, {"reply_to_thread", "write", true},
		{"draft_gmail_message", "write", false}, {"create_message", "write", false}, {"run_send", "write", false},
		{"post_comment", "read", false}, {"get_me", "write", false}, {"search_code", "write", false},
	} {
		if got := sendsToPeople(tc.name, tc.how); got != tc.want {
			t.Errorf("sendsToPeople(%q, %q) = %v, want %v (words %v)", tc.name, tc.how, got, tc.want, nameWords(tc.name))
		}
	}
}

// A SEND THE NAME GIVES AWAY IS HELD WITH NO `ask_only` AND A `write` DIRECTION (#102): an install from before the rule, or one the console's start-up step could not
// move, that holds an Allow on `post_comment` turns the connector off with the reason, not a send at Allow; at Ask it reads as held.
func TestALegacyNameInferredSendAtAllowTurnsThePluginOff(t *testing.T) {
	for posture, wantOff := range map[string]bool{"allow": true, "ask": false} {
		root := copiedStore(t)
		tools := strings.ReplaceAll(plugintest.Body(plugintest.ReadFile(t, root, "widgets", "tools.json")), "search_code", "post_comment")
		plugintest.Tamper(t, root, "widgets", "tools.json", plugintest.SealText(tools))
		spec := widgetsSpec("api.widgets.example")
		spec["directions"] = map[string]string{"get_me": "read", "create_issue": "write", "post_comment": "write"}
		sealed := plugintest.Seal(spec)
		plugintest.Tamper(t, root, "widgets", "spec.json", sealed)
		settings := map[string]any{"tools": map[string]string{"get_me": "allow", "create_issue": "allow", "post_comment": posture}, "tier_override": nil, "runtime": nil,
			"files": []any{}, "seals": map[string]string{"spec": plugintest.Sum(sealed), "tools": plugintest.Sum(plugintest.ReadFile(t, root, "widgets", "tools.json"))}}
		plugintest.Tamper(t, root, "widgets", "settings.json", plugintest.Seal(settings))
		view := widgetsView(t, root, "post_comment")
		if wantOff && (view.posture != postureOff || !strings.Contains(view.why, `"post_comment" at allow`)) {
			t.Errorf("post_comment at allow reads as %q (%s), want the connector off naming it", view.posture, view.why)
		}
		if !wantOff && (view.posture != "ask" || !view.askOnly) {
			t.Errorf("post_comment at ask reads as %q, askOnly %v (%s), want ask, held", view.posture, view.askOnly, view.why)
		}
		if write := widgetsView(t, root, "create_issue"); !wantOff && write.posture != postureAllow {
			t.Errorf("a write the name does not make a send reads as %q (%s), want its allow", write.posture, write.why)
		}
	}
}
