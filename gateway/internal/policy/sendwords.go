package policy

import (
	"strings"
	"unicode"
)

// WHETHER A TOOL'S NAME SAYS IT SENDS TO PEOPLE, as the console reads it (core/plugins/domain/effects.py `does` and `sends`): a shell word first makes it a run,
// otherwise a send word anywhere makes it a send, unless `draft` comes before it. This process holds such a tool at Ask whatever direction an install sealed for it, so a spec written
// before the console moved every send into `ask_only` (or one its start-up step could not move) is never read as an Allow on a send.
// tests/plugins/test_send_words_parity.py holds these lists to effects.py's, word for word, and runs sendwords_test.go's cases through effects.py.
var (
	runWords  = wordSet("run exec execute shell command cmd bash sh ssh script eval spawn")
	sendWords = wordSet("send post publish share notify invite reply comment email mail message forward broadcast")
	// Also what a read fetches (`get_sms`, `get_dispatch_status`): after a verb of fetchWords they say nothing.
	sendUnlessReadWords = wordSet("dm sms dispatch deliver")
	// `text` is mostly a noun (`get_text`, `replace_text`, `text_to_speech`): it sends only in front of one of these, after no other verb, or alone.
	peopleWords = wordSet("me user users contact contacts customer customers client clients person people someone everyone member members number numbers phone group team owner friend friends")
	fetchWords  = wordSet("get list read search find fetch view show count query check lookup export download extract")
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

// sendsToPeople is effects.py `sends`: a sealed send, or a tool that is not a read and whose name says it sends.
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
	return saysSend(words)
}

// saysSend is effects.py `_says_send`: a change word in front never hides a send word, and `draft` in front of one does.
func saysSend(words []string) bool {
	verb := ""
	for i, w := range words {
		switch {
		case w == "draft":
			return false
		case sendWords[w], sendUnlessReadWords[w] && !fetchWords[verb]:
			return true
		case w == "text" && (len(words) == 1 || verb == "" && i+1 < len(words) && peopleWords[words[i+1]]):
			return true
		case fetchWords[w], changeWords[w]:
			verb = w
		}
	}
	return false
}
