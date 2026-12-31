package policy

import (
	"strings"
	"unicode"
)

// WHETHER A TOOL'S NAME SAYS IT SENDS TO PEOPLE, as the console reads it (core/plugins/domain/effects.py `does` and `sends`): a shell word first makes it a run,
// otherwise the first send or change word decides. This process holds such a tool at Ask whatever direction an install sealed for it, so a spec written
// before the console moved every send into `ask_only` (or one its start-up step could not move) is never read as an Allow on a send.
// tests/plugins/test_send_words_parity.py holds these three lists to effects.py's, word for word.
var (
	runWords    = wordSet("run exec execute shell command cmd bash sh ssh script eval spawn")
	sendWords   = wordSet("send post publish share notify invite reply comment email mail message forward broadcast")
	changeWords = wordSet("create update delete remove edit write put move rename merge push fork set add draft assign close reopen archive upload apply patch insert modify copy save replace append clear reset enable disable start stop restart mark label tag star unstar")
)

func wordSet(words string) map[string]bool {
	set := map[string]bool{}
	for _, w := range strings.Fields(words) {
		set[w] = true
	}
	return set
}

// nameWords splits a tool name as effects.py's `[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+` does, lowered: `post_comment`, `postComment` and `HTMLPost` all split on their words.
func nameWords(name string) []string {
	r := []rune(name)
	var out []string
	for i := 0; i < len(r); {
		switch {
		case unicode.IsUpper(r[i]) && i+1 < len(r) && unicode.IsLower(r[i+1]):
			j := i + 1
			for j < len(r) && unicode.IsLower(r[j]) {
				j++
			}
			out, i = append(out, strings.ToLower(string(r[i:j]))), j
		case unicode.IsLower(r[i]):
			j := i
			for j < len(r) && unicode.IsLower(r[j]) {
				j++
			}
			out, i = append(out, string(r[i:j])), j
		case unicode.IsUpper(r[i]):
			j := i
			for j < len(r) && unicode.IsUpper(r[j]) {
				j++
			}
			if j < len(r) && unicode.IsLower(r[j]) {
				j-- // the last capital starts the next word
			}
			out, i = append(out, strings.ToLower(string(r[i:j]))), j
		case unicode.IsDigit(r[i]):
			j := i
			for j < len(r) && unicode.IsDigit(r[j]) {
				j++
			}
			out, i = append(out, string(r[i:j])), j
		default:
			i++
		}
	}
	return out
}

// sendsToPeople is effects.py `sends`: a sealed send, or a tool that is not a read and whose name's deciding word is a send word.
func sendsToPeople(name, how string) bool {
	if how == "send" {
		return true
	}
	if how == "read" {
		return false
	}
	words := nameWords(name)
	if len(words) > 0 && runWords[words[0]] {
		return false
	}
	for _, w := range words {
		if sendWords[w] {
			return true
		}
		if changeWords[w] {
			return false
		}
	}
	return false
}
