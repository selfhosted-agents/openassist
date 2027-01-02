package policy

import (
	"encoding/json"
	"os"
	"strings"
	"testing"

	"openassist/gateway/internal/plugintest"
)

func TestANameSaysItSendsAsTheConsoleReadsIt(t *testing.T) {
	var cases struct {
		Tools map[string]map[string][]string
	}
	raw, _ := os.ReadFile("../../testdata/vocabulary-cases.json")
	if err := json.Unmarshal(raw, &cases); err != nil || len(cases.Tools) != 3 {
		t.Fatalf("%d directions, %v", len(cases.Tools), err)
	}
	for how, answers := range cases.Tools {
		for answer, names := range answers {
			for _, name := range names {
				if got, want := sendsToPeople(name, how), answer == "sends"; got != want {
					t.Errorf("sendsToPeople(%q, %q) = %v, want %v (words %v)", name, how, got, want, nameWords(name))
				}
			}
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
