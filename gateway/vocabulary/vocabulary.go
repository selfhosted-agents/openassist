// Package vocabulary is the words the sentinel and the console both read a tool call by: words.json, compiled in here and read by core/vocabulary.py. It shares
// words, never an answer: each side decides for itself. To add a word, edit words.json and add a case to gateway/testdata/vocabulary-cases.json.
package vocabulary

import (
	_ "embed"
	"encoding/json"
	"fmt"
	"regexp"
)

//go:embed words.json
var raw []byte

// Words is the shipped lists. Nothing starts without all of them: a missing list would read a send as a plain write.
var Words = must(parse(raw))

// Lists is words.json, one field a key. What each list means is said where it is used.
type Lists struct {
	Run, Send, SendUnlessRead, Drafted, People, Read, Change []string
	RecipientKeys, BareRecipientKeys, AddressFields          []string
}

// wordShape is the only shape a name is compared in: folded to lower case, no separator. Any other word would match nothing, silently.
var wordShape = regexp.MustCompile(`^[a-z]+$`)

func parse(raw []byte) (Lists, error) {
	var out Lists
	var found map[string][]string
	if err := json.Unmarshal(raw, &found); err != nil {
		return out, err
	}
	for key, list := range map[string]*[]string{"run_words": &out.Run, "send_words": &out.Send, "send_unless_read_words": &out.SendUnlessRead, "drafted_words": &out.Drafted, "people_words": &out.People,
		"read_words": &out.Read, "change_words": &out.Change, "recipient_keys": &out.RecipientKeys, "bare_recipient_keys": &out.BareRecipientKeys,
		"address_fields": &out.AddressFields} {
		if len(found[key]) == 0 {
			return out, fmt.Errorf("%s is missing or empty", key)
		}
		for _, word := range found[key] {
			if !wordShape.MatchString(word) {
				return out, fmt.Errorf("%s holds %q, which is not one lower-case word", key, word)
			}
		}
		*list = found[key]
		delete(found, key)
	}
	for key := range found {
		return out, fmt.Errorf("%q is not a list this version knows", key)
	}
	return out, nil
}

func must(lists Lists, err error) Lists {
	if err != nil {
		panic("the sentinel cannot start: its word lists (gateway/vocabulary/words.json) cannot be read: " + err.Error())
	}
	return lists
}
