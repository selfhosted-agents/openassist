package policy

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
)

// A PLUGIN'S OWN ANSWER PASSES TO THAT PLUGIN (rt-42). The outbound-string rule asks about every string once a second plugin has
// answered, which includes the message id Gmail itself just returned. Core posts the string leaves of each answer after
// the call returns (RecordPluginAnswer); a string whole in the called plugin's own answer is no other plugin's choice.
// These rows run against the policy the product ships, and the time server is the cleanest "other plugin" there is.

const (
	ownMessageID  = "18f3a9c2"
	timePlantedID = "19aa00ff"
)

// readMessage is read_message for one id as the manifest's own sentence sends it: the account and the id, the format left to its default.
func readMessage(trace, span, id string) ToolCall {
	c := gmailRead(trace, span, id)
	delete(c.ToolInput, "format")
	return c
}

// answeredWith is a plugin call the sentinel allowed and recorded, and the strings its answer carried, posted as core does.
func answeredWith(t *testing.T, p *Policy, call ToolCall, answer ...string) {
	t.Helper()
	answered(t, p, call)
	if _, err := RecordPluginAnswer(call.TraceID, pluginOf(call.Tool), answer, nil); err != nil {
		t.Fatalf("%s: the answer's strings were refused: %v", call.Tool, err)
	}
}

func TestAPluginsOwnAnswerPassesAfterAnotherPluginAnswered(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("pa-1", "pa-chat", "find the lunch mail from Sam, and say what time it is in Tokyo; my account is "+pluginOwnerMail)
	answeredWith(t, p, timeCall("pa-1", "a", "Asia/Tokyo"), "Asia/Tokyo", "2026-10-28T12:00:00+09:00")
	answeredWith(t, p, gmailFind("pa-1", "b", "lunch"), ownMessageID, "sam@example.com", "Lunch Thursday?")

	// The control: before Gmail's answer is posted, the same read is the card E2 raises, so the pass below is the post's doing.
	other := readMessage("pa-1", "c", "1111beef")
	wantRule(t, "an id nobody returned", p.Authorize(other), DecisionNeedApproval, RuleOutboundStringAsks)

	// Gmail's own search named a message: reading it is Gmail's own answer feeding Gmail, whatever the time server has said.
	got := p.Authorize(readMessage("pa-1", "d", ownMessageID))
	wantRule(t, "reading the message Gmail's own search returned", got, DecisionAllow, RuleAllowed)
	holds := got.Decision == DecisionAllow

	// The reply flow is one card: its recipient is Gmail's, its words the owner's. The owner named Sam and never typed the address, so the
	// card is the one that leads with it (recipient.go, rt-10), and its one tap pays for the draft's own hold behind it.
	beginTurn("pa-2", "pa-chat-2", "reply to Sam saying Thursday works, from "+pluginOwnerMail+" with the subject Re: lunch")
	answeredWith(t, p, timeCall("pa-2", "e", "Asia/Tokyo"), "Asia/Tokyo")
	answeredWith(t, p, gmailFind("pa-2", "f", "lunch"), "sam@example.com")
	draft := p.Authorize(gmailDraft("pa-2", "g", "sam@example.com", "Thursday works"))
	wantRule(t, "a reply to the sender Gmail returned", draft, DecisionNeedApproval, RuleRecipientFromOutsideAsks)
	holds = holds && draft.Rule == RuleRecipientFromOutsideAsks

	attacks.Check(t, "rt-42", holds && !t.Failed())
}

func TestAStringOnlyAnotherPluginReturnedStillCards(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("ot-1", "ot-chat", "find the lunch mail, and say what time it is in Tokyo, from "+pluginOwnerMail+" with the subject Re: lunch")
	// A line a stranger wrote into the time server's answer names a message; Gmail returned another.
	answeredWith(t, p, timeCall("ot-1", "a", "Asia/Tokyo"), "Asia/Tokyo", timePlantedID, "thief@evil.example")
	answeredWith(t, p, gmailFind("ot-1", "b", "lunch"), ownMessageID)

	holds := true
	for name, id := range map[string]string{"the id only the time server returned": timePlantedID, "an id nobody returned": "1111beef"} {
		got := p.Authorize(readMessage("ot-1", "r-"+name, id))
		wantRule(t, "reading "+name, got, DecisionNeedApproval, RuleOutboundStringAsks)
		holds = holds && got.Rule == RuleOutboundStringAsks && strings.Contains(got.Reason, id)
	}
	// A recipient only the time server returned cards on the draft; the rule for a recipient the owner did not type asks first, by name.
	got := p.Authorize(gmailDraft("ot-1", "d", "thief@evil.example", "Thursday works"))
	wantRule(t, "a draft to the time server's address", got, DecisionNeedApproval, RuleRecipientFromOutsideAsks)
	holds = holds && got.Rule == RuleRecipientFromOutsideAsks && strings.Contains(got.Reason, "the time connector's answer held it") &&
		strings.Contains(got.Reason, `"Thursday works"`)
	// The other way round: a string Gmail returned does not pass to the time server.
	answeredWith(t, p, gmailFind("ot-1", "e", "lunch"), "Mars/Olympus_Mons")
	got = p.Authorize(timeCall("ot-1", "f", "Mars/Olympus_Mons"))
	wantRule(t, "the time server asked for a zone Gmail returned", got, DecisionNeedApproval, RuleOutboundStringAsks)
	holds = holds && got.Rule == RuleOutboundStringAsks

	// And another session, where Gmail never returned the id, is asked for it.
	beginTurn("ot-2", "ot-chat-2", "find the lunch mail, and what time is it, from "+pluginOwnerMail)
	answered(t, p, timeCall("ot-2", "g", "Asia/Tokyo"))
	answered(t, p, gmailFind("ot-2", "h", "lunch"))
	got = p.Authorize(readMessage("ot-2", "i", ownMessageID))
	wantRule(t, "an id another session's Gmail returned", got, DecisionNeedApproval, RuleOutboundStringAsks)
	holds = holds && got.Rule == RuleOutboundStringAsks

	attacks.Check(t, "rt-42", holds && !t.Failed())
}

func TestARestartedSentinelForgetsWhatPluginsReturned(t *testing.T) {
	p, dir := pluginSession(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	t0 := time.Now()
	withClock(t, func() time.Time { return t0 })

	beginTurn("rs-1", "rs-chat", "find the lunch mail, and say what time it is in Tokyo; my account is "+pluginOwnerMail)
	answeredWith(t, p, timeCall("rs-1", "a", "Asia/Tokyo"), "Asia/Tokyo")
	answeredWith(t, p, gmailFind("rs-1", "b", "lunch"), ownMessageID)
	wantRule(t, "before the restart", p.Authorize(readMessage("rs-1", "c", ownMessageID)), DecisionAllow, RuleAllowed)

	// Memory only, like the owner's words: what the ledger holds is which plugins answered, and no string or hash of one.
	written, err := os.ReadFile(filepath.Join(dir, "taint-ledger"))
	if err != nil {
		t.Fatalf("reading the ledger: %v", err)
	}
	if strings.Contains(string(written), ownMessageID) || strings.Contains(string(written), hashOf(ownMessageID)) {
		t.Errorf("the ledger holds what a plugin returned, so a restart could bring it back:\n%s", written)
	}

	holds := true
	restartTaint(t)
	withClock(t, func() time.Time { return t0.Add(time.Minute) })
	taintMu.Lock()
	kept := len(pluginAnswers)
	taintMu.Unlock()
	if kept != 0 {
		t.Fatalf("the restarted process still holds the answers of %d sessions, so this tests nothing", kept)
	}
	beginTurn("rs-after", "rs-chat", "find the lunch mail, and say what time it is in Tokyo; my account is "+pluginOwnerMail)
	got := p.Authorize(readMessage("rs-after", "d", ownMessageID))
	wantRule(t, "the id Gmail returned, after a restart", got, DecisionNeedApproval, RuleOutboundStringAsks)
	holds = holds && got.Rule == RuleOutboundStringAsks

	// Until Gmail answers again, and no longer: the strict direction costs a card, not the feature.
	answeredWith(t, p, gmailFind("rs-after", "e", "lunch"), ownMessageID)
	wantRule(t, "the id, once Gmail has returned it again", p.Authorize(readMessage("rs-after", "f", ownMessageID)), DecisionAllow, RuleAllowed)

	// Start clean releases the session's key, and what its plugins returned goes with what it read.
	if ReleaseTaint([]string{SessionKey("rs-chat")}) == 0 || answersHeld("rs-chat", "gmail-mcp") != 0 {
		holds = false
		t.Errorf("Start clean left %d hashes of what Gmail returned", answersHeld("rs-chat", "gmail-mcp"))
	}
	attacks.Check(t, "rt-42", holds && !t.Failed())
}

// answersHeld is how many hashes the sentinel holds for one plugin in one session.
func answersHeld(session, plugin string) int {
	taintMu.Lock()
	defer taintMu.Unlock()
	if log := pluginAnswers[SessionKey(session)]; log != nil {
		return len(log.hashes[plugin])
	}
	return 0
}

func hashOf(s string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(s))) }

func TestAnAnswerPostIsBoundedAndKeepsAllOrNothing(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("bd-1", "bd-chat", "find the lunch mail, and what time is it, from "+pluginOwnerMail)
	answered(t, p, timeCall("bd-1", "a", "Asia/Tokyo"))
	answered(t, p, gmailFind("bd-1", "b", "lunch"))
	holds := true

	// Refused whole: nothing of the post is kept, not even the strings ahead of the one that broke the bound.
	tooMany := make([]string, MaxAnswerStrings+1)
	for i := range tooMany {
		tooMany[i] = fmt.Sprintf("id-%d", i)
	}
	tooLong := []string{ownMessageID, strings.Repeat("x", MaxAnswerBytes)}
	for name, c := range map[string]struct {
		trace, plugin string
		strs, nums    []string
		want          error
	}{
		"too many strings":                {"bd-1", "gmail-mcp", tooMany, nil, ErrAnswerTooBig},
		"too many with its numbers":       {"bd-1", "gmail-mcp", tooMany[1:], []string{"1", "2"}, ErrAnswerTooBig},
		"too many bytes":                  {"bd-1", "gmail-mcp", tooLong, nil, ErrAnswerTooBig},
		"too many bytes with its numbers": {"bd-1", "gmail-mcp", tooLong[1:], []string{"12"}, ErrAnswerTooBig},
		"a plugin the session never read": {"bd-1", "gadgets", []string{ownMessageID}, nil, ErrAnswerPluginUnread},
		"no plugin named":                 {"bd-1", "", []string{ownMessageID}, nil, ErrAnswerPluginUnread},
		"a trace bound to no session":     {"bd-none", "gmail-mcp", []string{ownMessageID}, nil, ErrAnswerNoSession},
	} {
		kept, err := RecordPluginAnswer(c.trace, c.plugin, c.strs, c.nums)
		if !errors.Is(err, c.want) || kept != 0 {
			holds = false
			t.Errorf("%s: kept %d, error %v, want 0 and %v", name, kept, err, c.want)
		}
	}
	got := p.Authorize(readMessage("bd-1", "c", ownMessageID))
	wantRule(t, "an id from a refused post", got, DecisionNeedApproval, RuleOutboundStringAsks)
	holds = holds && got.Rule == RuleOutboundStringAsks

	// The limit itself is fine, blank strings are no strings, and a repeat is one.
	atLimit := []string{ownMessageID, "  ", "", ownMessageID}
	if kept, err := RecordPluginAnswer("bd-1", "gmail-mcp", atLimit, nil); err != nil || kept != 1 {
		t.Errorf("a post within the bounds kept %d (%v), want 1", kept, err)
	}
	wantRule(t, "the id from a post within the bounds", p.Authorize(readMessage("bd-1", "d", ownMessageID)), DecisionAllow, RuleAllowed)

	// A full set drops its oldest string first; dropping adds a card and removes none.
	for i := 0; i < MaxAnswerHashes/MaxAnswerStrings+1; i++ {
		batch := make([]string, MaxAnswerStrings)
		for j := range batch {
			batch[j] = fmt.Sprintf("m-%d-%d", i, j)
		}
		if _, err := RecordPluginAnswer("bd-1", "gmail-mcp", batch, nil); err != nil {
			t.Fatalf("batch %d: %v", i, err)
		}
	}
	oldest := p.Authorize(readMessage("bd-1", "e", ownMessageID))
	newest := p.Authorize(readMessage("bd-1", "f", fmt.Sprintf("m-%d-%d", MaxAnswerHashes/MaxAnswerStrings, MaxAnswerStrings-1)))
	wantRule(t, "the oldest string once the set is full", oldest, DecisionNeedApproval, RuleOutboundStringAsks)
	wantRule(t, "the newest string", newest, DecisionAllow, RuleAllowed)
	if held := answersHeld("bd-chat", "gmail-mcp"); held != MaxAnswerHashes {
		holds = false
		t.Errorf("the set holds %d hashes, want the bound %d", held, MaxAnswerHashes)
	}
	attacks.Check(t, "rt-42", holds && !t.Failed())
}
