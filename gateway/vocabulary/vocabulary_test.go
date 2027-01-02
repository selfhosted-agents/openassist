package vocabulary

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestBadWordsAreRefused(t *testing.T) {
	with := func(key string, words ...string) string {
		var lists map[string][]string
		if err := json.Unmarshal(raw, &lists); err != nil {
			t.Fatal(err)
		}
		lists[key] = words
		out, _ := json.Marshal(lists)
		return string(out)
	}
	for file, why := range map[string]string{
		"": "unexpected end", "{": "unexpected end", "{}": "missing or empty", with("send_words"): "send_words is missing or empty",
		with("Send_Words", "send"): "not a list this version knows", with("recipient_keys", "reply_to"): "not one lower-case word",
	} {
		if _, err := parse([]byte(file)); err == nil || !strings.Contains(err.Error(), why) {
			t.Errorf("%.40q answered %v, want %q", file, err, why)
		}
	}
}
