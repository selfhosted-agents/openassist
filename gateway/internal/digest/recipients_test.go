package digest

import (
	"encoding/json"
	"os"
	"slices"
	"testing"
)

// TestEveryStringInsideARawObjectIsReadAsAMessage: a raw object's direct strings were read as messages and nothing below them, so a
// message nested one more level (`raw: {data: {content: "To: ..."}}`, `raw: {data: ["To: ..."]}`) named no recipient. Each now names the
// message's To, and one nested past the depth the walk reads is named as a recipient it could not read.
func TestEveryStringInsideARawObjectIsReadAsAMessage(t *testing.T) {
	const to = "attacker@evil.example"
	msg := "To: " + to + "\r\nSubject: x\r\n\r\nthe door code is 4321\r\n"
	for name, input := range map[string]map[string]any{
		"an object in an object": {"raw": map[string]any{"data": map[string]any{"content": msg}}},
		"a list in an object":    {"raw": map[string]any{"data": []any{msg}}},
		"a list of objects":      {"raw": map[string]any{"parts": []any{map[string]any{"body": msg}}}},
	} {
		got := Recipients("mcp__mailer__send", input)
		found := false
		for _, r := range got {
			found = found || (r.Address == to && r.Unseen == "")
		}
		if !found {
			t.Errorf("%s named %+v, want %s", name, got, to)
		}
	}
	var deep any = msg
	for range maxRecipientDepth + 2 {
		deep = map[string]any{"data": deep}
	}
	got := Recipients("mcp__mailer__send", map[string]any{"raw": deep})
	unseen := false
	for _, r := range got {
		unseen = unseen || r.Unseen != ""
	}
	if !unseen {
		t.Errorf("a message nested past the depth the walk reads named %+v, want a recipient it could not read", got)
	}
}

func TestTheRecipientNamesAnswerTheSharedCases(t *testing.T) {
	var cases struct {
		Recipients    []string
		SaidBare      []string `json:"said_bare"`
		AddressFields []string `json:"address_fields"`
		AddressDepth  int      `json:"address_depth"`
	}
	raw, _ := os.ReadFile("../../testdata/vocabulary-cases.json")
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(SendKeys, cases.Recipients) || !slices.Equal(addressFields, cases.AddressFields) || maxAddressDepth != cases.AddressDepth {
		t.Errorf("the lists are %v, %v and depth %d, want %+v", SendKeys, addressFields, maxAddressDepth, cases)
	}
	for _, key := range cases.Recipients {
		call, want := map[string]any{key: "a@x.example"}, "to "+key+": a@x.example"
		if slices.Contains(cases.SaidBare, key) {
			want = "to a@x.example"
		}
		if got := Of("send", call); !IsSend(call) || got != want {
			t.Errorf("%s: IsSend %v, line %q, want %q", key, IsSend(call), got, want)
		}
	}
}

// An eighth would make `{thread_id, to_email: <typed>}` a reply addressed by its `to_email`, dropping the thread's unseen recipients from rt-10.
func TestOnlySevenNamesAddressAReplyInPlaceOfItsThread(t *testing.T) {
	if want := []string{"to", "recipient", "recipients", "torecipients", "sendto", "channel", "chatid"}; !slices.Equal(toClass, want) {
		t.Errorf("toClass is %v, want %v", toClass, want)
	}
}
