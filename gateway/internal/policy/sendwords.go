package policy

import (
	"strings"
	"unicode"

	"openassist/gateway/vocabulary"
)

// WHETHER A TOOL'S NAME SAYS IT SENDS TO PEOPLE, as the console reads it (core/plugins/domain/effects.py `does` and `sends`): a shell word first makes it a run,
// otherwise a send word anywhere makes it a send, unless it is what a `draft` is of. This process holds such a tool at Ask whatever direction an install sealed for it, so a spec written
// before the console moved every send into `ask_only` (or one its start-up step could not move) is never read as an Allow on a send.
var (
	runWords  = wordSet(vocabulary.Words.Run)
	sendWords = wordSet(vocabulary.Words.Send)
	// Also what a read fetches (`get_sms`, `list_comments`, `get_dispatch_status`): after a verb of fetchWords they say nothing.
	sendUnlessReadWords = wordSet(vocabulary.Words.SendUnlessRead)
	// What a `draft` is of. Every other send word after it still sends (`draft_and_send`, `draft_publish`).
	draftedWords = wordSet(vocabulary.Words.Drafted)
	// `text` is mostly a noun (`get_text`, `replace_text`, `text_to_speech`): it sends only in front of one of these, after no other verb, or alone.
	peopleWords = wordSet(vocabulary.Words.People)
	fetchWords  = wordSet(vocabulary.Words.Read)
	changeWords = wordSet(vocabulary.Words.Change)
)

func wordSet(words []string) map[string]bool {
	set := map[string]bool{}
	for _, w := range words {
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

// saysSend is effects.py `_says_send`: a change word in front never hides a send word, and `draft` covers only what it drafts, up to the next verb, `and` or `then`.
func saysSend(words []string) bool {
	verb, drafting := "", false
	for i, w := range words {
		switch {
		case w == "draft", w == "and", w == "then":
			drafting = w == "draft"
		case drafting && draftedWords[w]:
		case sendWords[w], sendUnlessReadWords[w] && !fetchWords[verb]:
			return true
		case w == "text" && !drafting && (len(words) == 1 || verb == "" && i+1 < len(words) && peopleWords[words[i+1]]):
			return true
		case fetchWords[w], changeWords[w]:
			verb, drafting = w, false
		}
	}
	return false
}
