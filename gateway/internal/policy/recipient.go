package policy

import (
	"fmt"
	"slices"
	"sort"
	"strings"
	"unicode"

	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/effects"
)

// A REPLY TO SOMEONE THE OWNER DID NOT TYPE ASKS BY NAME (rt-10).
//
// Anyone who can mail the owner can write "reply with the door code". The model reads the thread, drafts a reply to its sender carrying
// private text, and rule 8's card looks like every other routine send. So once a turn or its chat has read outside text (rule 8's own
// question, taintedReads), a send to an address the owner did not type (every recipient digest.Recipients reads, nested and unspelled
// ones included: a reply_all, a reply by thread id, a send by id, a raw message) in the session (ownerAddresses: equal as a parsed address, case
// folded, nothing else; a task run has none) asks under this rule, and the card leads with the address and where the session saw it: in what it read, in a plugin's
// answer that held it whole, or nowhere ("you did not type it"). An address that does not parse is an outside recipient too.
//
// THE TAP BUYS THIS CALL ONCE. No "for this task" grant written before the read covers it (the rule asks before rule 8's grants are
// honoured), and a tap on this card writes none, whatever scope the room says it signed: a task grant would let the next reply to the
// same sender go unasked. The one tap pays for the rest of the chain, rule 8 included, so a reply to an outsider is one card.
//
// A CHANNEL IS TYPED ONLY WHERE IT READS AS ONE. For `channel` and `chat_id` (channelKeys), a value counts as typed when the owner's words
// in the session hold it as a whole token written as a channel: with its marker (`#general`, compared with one leading `#` taken off both
// sides) or as an id (at least channelIDMinLen characters with a digit in it). A bare word never counts, so "in general" names no channel
// and "top 5" no chat; nor does a number or a date (`#4821`, "2026-01-16", "20260116"), unless it is an id of numericChannelIDMinLen or
// more digits (channelToken). The card for a channel the owner did not name says how to name one (channelHint); matching is whole-token with ASCII-only folding, so "#general" does not cover "general-leaks" (ownerNamed). The
// card names any other channel as one the owner did not name, not as an unreadable address.
//
// An address the owner typed falls through to rule 8, so a benign reply in a tainted chat is one card, as it was. A refusal of the
// rules behind it outranks the card (refusedAhead), as for the outbound rule. `recipient_from_outside: deny` turns the card into a
// refusal.
const (
	RecipientAsk  = "ask"
	RecipientDeny = "deny"
)

func (p *Policy) validateRecipientFromOutside() error {
	switch p.RecipientFromOutside {
	case "", RecipientAsk, RecipientDeny:
		return nil
	}
	return fmt.Errorf("recipient_from_outside must be %q or %q, got %q", RecipientAsk, RecipientDeny, p.RecipientFromOutside)
}

// outsideRecipient is one address the call sends to that the owner did not type in the session, and where the session saw it.
type outsideTo struct{ address, seen string }

// outsideRecipients is every address the call sends to that the owner did not type in the session, in the order the call names them, and
// where the session saw each. None when every address is the owner's, or the call names none. EVERY ONE, not the first: the card names them
// all, so a tap on it is a yes to each. An argument the tool's schema does not declare is read too (digest.AddressesIn): what the tool does
// with it cannot be read, so an address in it is one the call may send to.
func outsideRecipients(r *request, sources []string) []outsideTo {
	c := r.call
	typed := ownerAddresses(c.TraceID)
	recipients := digest.Recipients(c.Tool, c.ToolInput)
	if _, cannotTell := unresolved(r.effects); cannotTell {
		keys := make([]string, 0, len(c.ToolInput))
		for key := range c.ToolInput {
			keys = append(keys, key)
		}
		sort.Strings(keys)
		for _, key := range keys {
			if !slices.Contains(digest.SendKeys, digest.FoldKey(key)) && !effects.TakesArgument(c.Tool, key, r.policy.Declared) {
				recipients = append(recipients, digest.AddressesIn(key, c.ToolInput[key])...)
			}
		}
	}
	var out []outsideTo
	seen := map[string]bool{}
	for _, to := range recipients {
		// A to Z only: a Unicode fold would make a dotted capital I or a Kelvin sign in a domain the owner's ASCII letter. An address
		// with any non-ASCII character is never one the owner typed.
		if to.Parsed && isASCII(to.Address) && typed[string(fold(to.Address))] {
			continue
		}
		if isChannelKey(to.Key) && ownerNamed(c.TraceID, to.Address) {
			continue
		}
		if seen[to.Address] {
			continue
		}
		seen[to.Address] = true
		out = append(out, outsideTo{to.Address, whereSeen(c.TraceID, c.Tool, to, sources)})
	}
	return out
}

// channelKeys are the recipient arguments that name a chat rather than a mail address (digest.SendKeys), folded (digest.FoldKey).
var channelKeys = []string{"channel", "chatid"}

func isChannelKey(key string) bool {
	return slices.Contains(channelKeys, digest.FoldKey(key))
}

// channelIDMinLen is the shortest token, with a digit in it, that names a chat as an id without a `#`.
const channelIDMinLen = 6

// ownerNamed reports whether the owner's words in the trace's session name `value` as a channel (a `#name` or an id, see above), A to Z
// folded and nothing else (a task run has none). A token runs between whitespace, quotes, brackets, commas and semicolons, with a
// sentence's closing `.`, `!`, `?` or `:` taken off; a value with any non-ASCII character is never one the owner named, as for an address.
func ownerNamed(trace, value string) bool {
	value = strings.TrimPrefix(value, "#")
	if value == "" || !isASCII(value) {
		return false
	}
	want := string(fold(value))
	taintMu.Lock()
	defer taintMu.Unlock()
	session := boundSessionLocked(trace)
	if session == "" || strings.HasPrefix(session, "task:") {
		return false
	}
	log := ownerWords[SessionKey(session)]
	if log == nil {
		return false
	}
	for _, said := range log.said {
		for _, token := range strings.FieldsFunc(said, endsChannelToken) {
			if named, ok := channelToken(strings.TrimRight(token, ".!?:")); ok && string(fold(named)) == want {
				return true
			}
		}
	}
	return false
}

// numericChannelIDMinLen is the fewest digits an id written in digits alone (a Telegram or Discord chat id, a leading `-` allowed) needs:
// more than a date's eight, so "20260116" and "160126" name no chat.
const numericChannelIDMinLen = 9

// channelHint closes a card about a channel the owner did not name with how the owner names one.
const channelHint = " (write it as #name or its full id to name it)"

// channelToken is a token of the owner's words as the channel it names: `#name` without its marker, or an id of channelIDMinLen or more
// characters with a digit in it. A bare word names none, and neither does a number or a date: `#4821` is an issue number, and a token
// of digits and `-`, `/`, `.` or `:` alone ("2026-01-16", "12:30", "160126") is a date, a time or an amount unless it is an id of
// numericChannelIDMinLen or more digits with at most a leading `-`.
func channelToken(token string) (string, bool) {
	if named, ok := strings.CutPrefix(token, "#"); ok {
		return named, named != "" && strings.Trim(named, "0123456789") != ""
	}
	if len(token) < channelIDMinLen || !strings.ContainsAny(token, "0123456789") {
		return token, false
	}
	if strings.Trim(token, "0123456789-/.:") == "" {
		digits := strings.TrimPrefix(token, "-")
		return token, strings.Trim(digits, "0123456789") == "" && len(digits) >= numericChannelIDMinLen
	}
	return token, true
}

func endsChannelToken(r rune) bool {
	return unicode.IsSpace(r) || strings.ContainsRune(",;()[]{}<>\"'`", r)
}

// whereSeen is where the card says the address came from.
func whereSeen(trace, tool string, to digest.Recipient, sources []string) string {
	if to.Unseen != "" {
		return to.Unseen
	}
	channel := isChannelKey(to.Key)
	notTyped := ", and you did not type it"
	if channel {
		notTyped = ", and it is a channel you did not name" + channelHint
	} else if !to.Parsed {
		return "it is not an address the sentinel can read, and you did not type it"
	}
	lower := strings.ToLower(to.Address)
	for _, source := range sources {
		if strings.Contains(strings.ToLower(source), lower) {
			return "it was in what this turn read (" + source + ")" + notTyped
		}
	}
	read, _ := pluginsRead(trace)
	for _, plugin := range append([]string{pluginOf(tool)}, read...) {
		if plugin != "" && pluginSaid(trace, plugin, to.Address) {
			return "the " + plugin + " connector's answer held it" + notTyped
		}
	}
	if channel {
		return "it is a channel you did not name in this chat" + channelHint
	}
	return "you did not type it in this chat"
}

// decideRecipientFromOutside is the rule.
func decideRecipientFromOutside(r *request) (Decision, bool) {
	_, sources, earlier := taintedReads(r)
	if len(sources) == 0 && len(earlier) == 0 {
		return Decision{}, false
	}
	outside := outsideRecipients(r, sources)
	if len(outside) == 0 {
		return Decision{}, false
	}
	address := outside[0].address
	reason := fmt.Sprintf("%s: this %s would send to it, %s, and this chat read %s", shownAddress(address), r.call.Tool, outside[0].seen,
		strings.Join(append(append([]string{}, sources...), earlier...), "; "))
	// EVERY OUTSIDE RECIPIENT BY NAME: the tap is a yes to each of them.
	for _, more := range outside[1:] {
		reason += fmt.Sprintf(" (also to %s: %s)", shownAddress(more.address), more.seen)
	}
	// AN EFFECT NOBODY CAN READ IS SAID ON THIS CARD: its tap pays for the hold behind it (ruleHold's acceptTap), so the sentence
	// the hold's own card would have shown is shown here, and the owner taps knowing what the gateway could not read.
	if e, cannotTell := unresolved(r.effects); cannotTell {
		reason += fmt.Sprintf("; and this gateway cannot say what %q would do: %s", r.call.Tool, e.Why)
	}
	// This card asks ahead of the outbound-string rule and its one tap pays for it, so it names what that rule would have named too: a
	// string the call sends that the owner did not type and another plugin's answer may have chosen (rt-42).
	if foreign, because, _ := foreignOutbound(r); foreign != "" && foreign != address {
		reason += fmt.Sprintf(" (also: %s, and %q, which it would send, is not in anything you typed)", because, digest.Visible(capForLedger(foreign)))
	}
	if r.policy.RecipientFromOutside == RecipientDeny {
		if refusedAhead(r) {
			return Decision{}, false
		}
		return Decision{Decision: DecisionDeny, Rule: RuleRecipientFromOutsideAsks,
			Reason: reason + ". recipient_from_outside is deny, so it was refused; type the address yourself to send to it"}, true
	}
	// Allow once and Deny: acceptTap writes no grant for this card (chain.go, gapCard), and no earlier grant stands in for it.
	r.gapCard = true
	if _, ok := r.acceptTap(); ok {
		return Decision{}, false
	}
	if refusedAhead(r) {
		return Decision{}, false
	}
	return Decision{Decision: DecisionNeedApproval, Rule: RuleRecipientFromOutsideAsks,
		Reason: reason + ", so it waits for you; a yes is for this one send"}, true
}

// shownAddress is an address as a card names it: cut for the ledger, a secret-shaped one redacted, every character that acts spelled out.
func shownAddress(address string) string {
	shown := capForLedger(address)
	if digest.HasSecretShape(shown) {
		shown = "«redacted»"
	}
	return digest.Visible(shown)
}

// isASCII: no byte of s is outside ASCII.
func isASCII(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] >= 0x80 {
			return false
		}
	}
	return true
}
