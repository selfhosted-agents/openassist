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
		{"run_send", "write", false}, {"post_comment", "read", false}, {"get_me", "write", false}, {"search_code", "write", false},
		// A change word in front never hides a send.
		{"create_message", "write", true}, {"add_comment", "write", true}, {"update_post", "write", true}, {"createMessage", "write", true},
		{"get_message", "write", true}, {"create_issue", "write", false}, {"list_messages", "write", false}, {"create_message", "read", false},
		// A draft is a write, unless the send word comes first.
		{"draft_gmail_message", "write", false}, {"create_draft_reply", "write", false}, {"draft_sms", "write", false}, {"send_draft", "write", true},
		// dm, sms, dispatch and deliver send, unless the verb before them reads.
		{"dm", "write", true}, {"dm_user", "write", true}, {"create_sms", "write", true}, {"twilio_sms", "write", true}, {"dispatch_alert", "write", true},
		{"deliver_report", "write", true}, {"get_or_create_dm", "write", true}, {"get_sms", "write", false}, {"search_dm", "write", false},
		{"list_sms", "write", false}, {"get_dispatch_status", "write", false}, {"deliveries", "write", false},
		// text sends only as the whole name, or in front of who gets it and after no other verb.
		{"text", "write", true}, {"text_user", "write", true}, {"textContact", "write", true}, {"twilio_text_number", "write", true}, {"send_text", "write", true},
		{"get_text", "write", false}, {"search_text", "write", false}, {"replace_text", "write", false}, {"extract_text", "write", false},
		{"text_to_speech", "write", false}, {"text_search", "write", false}, {"replace_text_number", "write", false}, {"extract_text_numbers", "write", false},
	} {
		if got := sendsToPeople(tc.name, tc.how); got != tc.want {
			t.Errorf("sendsToPeople(%q, %q) = %v, want %v (words %v)", tc.name, tc.how, got, tc.want, nameWords(tc.name))
		}
	}
}

// A SEND THE NAME GIVES AWAY IS HELD WITH NO `ask_only` AND A `write` DIRECTION (#102): an install from before the rule, or one the console's start-up step could not
// move, that holds an Allow on `add_comment` turns the connector off with the reason, not a send at Allow; at Ask it reads as held.
func TestALegacyNameInferredSendAtAllowTurnsThePluginOff(t *testing.T) {
	for posture, wantOff := range map[string]bool{"allow": true, "ask": false} {
		root := copiedStore(t)
		tools := strings.ReplaceAll(plugintest.Body(plugintest.ReadFile(t, root, "widgets", "tools.json")), "search_code", "add_comment")
		plugintest.Tamper(t, root, "widgets", "tools.json", plugintest.SealText(tools))
		spec := widgetsSpec("api.widgets.example")
		spec["directions"] = map[string]string{"get_me": "read", "create_issue": "write", "add_comment": "write"}
		sealed := plugintest.Seal(spec)
		plugintest.Tamper(t, root, "widgets", "spec.json", sealed)
		settings := map[string]any{"tools": map[string]string{"get_me": "allow", "create_issue": "allow", "add_comment": posture}, "tier_override": nil, "runtime": nil,
			"files": []any{}, "seals": map[string]string{"spec": plugintest.Sum(sealed), "tools": plugintest.Sum(plugintest.ReadFile(t, root, "widgets", "tools.json"))}}
		plugintest.Tamper(t, root, "widgets", "settings.json", plugintest.Seal(settings))
		view := widgetsView(t, root, "add_comment")
		if wantOff && (view.posture != postureOff || !strings.Contains(view.why, `"add_comment" at allow`)) {
			t.Errorf("add_comment at allow reads as %q (%s), want the connector off naming it", view.posture, view.why)
		}
		if !wantOff && (view.posture != "ask" || !view.askOnly) {
			t.Errorf("add_comment at ask reads as %q, askOnly %v (%s), want ask, held", view.posture, view.askOnly, view.why)
		}
		if write := widgetsView(t, root, "create_issue"); !wantOff && write.posture != postureAllow {
			t.Errorf("a write the name does not make a send reads as %q (%s), want its allow", write.posture, write.why)
		}
	}
}
