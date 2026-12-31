package policy

import (
	"errors"
	"fmt"
	"io/fs"
	"log"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"

	"openassist/gateway/internal/ledgerfile"
)

var (
	spentMu     sync.Mutex
	spent       = map[string]bool{}
	spentLoaded bool
	// spentLedgerBroken fails every presented approval closed once this process cannot trust its
	// spent-approval ledger (see failSpentClosedLocked).
	spentLedgerBroken bool
)

// ForgetSpentApprovals drops the ledger, on disk and in memory. Only for tests, which need
// each case to start from a process that has burned nothing.
func ForgetSpentApprovals() {
	spentMu.Lock()
	defer spentMu.Unlock()
	spent = map[string]bool{}
	spentLoaded = false
	spentLedgerBroken = false
	if path := spentLedgerPath(); path != "" {
		_ = os.Remove(path)
	}
}

// spentLedgerDir is where burned approvals outlive the process, set once at startup beside
// the audit directory.
var spentLedgerDir string

// SetSpentLedgerDir names that directory, called from main before the server starts. It is
// explicit, not derived from paths.DataDir(), whose relative "./data" fallback would move the
// ledger with the working directory, and a ledger that moves refunds. An empty dir keeps the
// in-memory-only behaviour.
func SetSpentLedgerDir(dir string) {
	spentMu.Lock()
	defer spentMu.Unlock()
	spentLedgerDir = dir
	spentLoaded = false
	spentLedgerBroken = false
}

func spentLedgerPath() string {
	if spentLedgerDir == "" {
		return ""
	}
	return filepath.Join(spentLedgerDir, "spent-approvals")
}

// failSpentClosedLocked flips the flag that decideSpentLedgerUnreadable and acceptTap read, and
// logs loudly: an already-spent approval reading as fresh is the bug this ledger exists to
// close. Every cause is in the file, so a restart alone does not clear it: an operator repairs
// or removes the file and then restarts (the ledger loads once per process). Caller holds
// spentMu.
func failSpentClosedLocked(err error) {
	spentLedgerBroken = true
	log.Printf("openassist-gateway: the spent-approval ledger cannot be trusted (%v) — every "+
		"approval redemption is refused; a broken ledger may refuse a spend, never grant one. "+
		"This flag does not clear itself: the ledger loads once per process, so repairing or "+
		"removing the file by hand (removing it drops the record of every approval already "+
		"spent, so treat it as a last resort) refuses nothing new until this gateway is "+
		"RESTARTED — without a restart, the repair sits on disk unread and every tap still "+
		"meets this same refusal", err)
}

// brokenSpentLedger reports whether this process cannot trust its spent-approval ledger. It
// loads the ledger first, so even the first approval presented in a fresh process sees the
// real answer.
func brokenSpentLedger() bool {
	spentMu.Lock()
	defer spentMu.Unlock()
	loadSpentLocked()
	return spentLedgerBroken
}

// LoadSpentLedger reads the ledger now, called from main beside LoadTaintLedger and
// PruneHolds, so a corrupt ledger shows in the startup log. It closes no race:
// brokenSpentLedger loads on demand.
func LoadSpentLedger() {
	spentMu.Lock()
	defer spentMu.Unlock()
	loadSpentLocked()
}

// loadSpentLocked reads the ledger once per process; caller holds spentMu. Any read error
// other than "no file yet" fails closed: an unreadable ledger must not read as "nothing has
// ever been spent".
func loadSpentLocked() {
	if spentLoaded {
		return
	}
	spentLoaded = true
	path := spentLedgerPath()
	if path == "" {
		return
	}
	data, err := os.ReadFile(path)
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			return // no ledger yet is the ordinary first-run case
		}
		failSpentClosedLocked(fmt.Errorf("reading the spent-approval ledger (%s): %w", path, err))
		return
	}
	// Zero bytes reads the same as no ledger: an empty ledger cannot be told from one truncated to
	// nothing without integrity metadata this ledger does not keep.
	text := string(data)
	// A torn final line is corruption, never a shorter id: every append is an id plus "\n", and a
	// crash can leave "4729" as "47", a valid id, so 4729 would never register as spent and
	// could be redeemed again.
	if text != "" && !strings.HasSuffix(text, "\n") {
		failSpentClosedLocked(fmt.Errorf("the spent-approval ledger (%s) does not end in a "+
			"newline: its last write was torn and the id it names cannot be trusted", path))
		return
	}
	for i, line := range strings.Split(text, "\n") {
		id := strings.TrimSpace(line)
		if id == "" {
			continue
		}
		if !validSpentID(id) {
			// Structurally invalid fails closed too: skipping the line would forget that an id was ever
			// spent.
			failSpentClosedLocked(fmt.Errorf("the spent-approval ledger (%s) line %d is "+
				"unparseable: %q is not a decimal approval id", path, i+1, id))
			return
		}
		spent[id] = true
	}
}

// validSpentID reports whether a ledger line is a decimal approval id — core's rowid,
// stringified, which is the only shape recordSpentLocked ever writes.
func validSpentID(id string) bool {
	for _, r := range id {
		if r < '0' || r > '9' {
			return false
		}
	}
	return true
}

// decideSpentLedgerUnreadable refuses every call presenting an approval while this process
// cannot trust its record of spent approvals. It runs ahead of every rule that calls acceptTap
// (chain.go), so none of them reaches a tap this process cannot vouch for.
func decideSpentLedgerUnreadable(r *request) (Decision, bool) {
	c := r.call
	if c.ApprovalID == "" || c.ApprovedDigest == "" || c.ApprovedTool == "" {
		return Decision{}, false
	}
	if !brokenSpentLedger() {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RuleSpentLedgerUnreadable,
		Reason: fmt.Sprintf("approval #%s cannot be redeemed: this gateway's own record of "+
			"which approvals are already spent could not be read, so it can no longer tell a "+
			"fresh approval from one already used. Every redemption is refused until the "+
			"ledger is repaired or removed by hand AND this gateway is restarted — the ledger "+
			"loads once per process, so a repair alone does not end this while it keeps "+
			"running; a fresh tap after the restart costs one more ask and never a second "+
			"execution of an old one", c.ApprovalID),
	}, true
}

// recordSpentLocked appends one burned approval id, synced so it survives a power cut. Caller
// holds spentMu.
//
// The file is a deny-list: every line is an approval already spent, so it can only refuse more
// than an empty one, whereas an in-memory set refunded every burned approval on restart. A
// failed write is a failed spend: marking only the in-memory map would let a restart allow the
// same id and payload a second time (one tap, two irreversible acts), so the error is returned
// and the caller refuses the spend.
func recordSpentLocked(id string) error {
	path := spentLedgerPath()
	if path == "" {
		// No ledger directory configured: the in-memory map is the whole mechanism, which
		// is what tests run with. Nothing was promised, so nothing is broken.
		return nil
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o750); err != nil {
		return fmt.Errorf("creating the spent-approval ledger dir: %w", err)
	}
	f, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_RDWR, 0o640)
	if err != nil {
		return fmt.Errorf("opening the spent-approval ledger: %w", err)
	}
	defer f.Close()
	// A failed append can leave "47" where "4729" was meant. Written straight after it, "4730"
	// would read "474730" and a restart would find 4730 unspent. The fragment stays, as a line of
	// its own (a stray id can only refuse an approval, never admit one: bytes of a deny-list are
	// never removed), and this id starts on a new line.
	fragment, err := ledgerfile.Fragment(f)
	if err != nil {
		return fmt.Errorf("reading the end of the spent-approval ledger: %w", err)
	}
	line := id + "\n"
	if len(fragment) > 0 {
		line = "\n" + line
	}
	if _, err := f.WriteString(line); err != nil {
		return fmt.Errorf("recording a spent approval: %w", err)
	}
	if err := f.Sync(); err != nil {
		return fmt.Errorf("flushing the spent-approval ledger: %w", err)
	}
	return nil
}

// tap is an approval the chain accepted for exactly this call and has not spent. Deciding and
// spending are two steps because `/execute` checks a hold between them: the chain only
// accepts, and `spendTap` burns.
type tap struct {
	id string
	// park is the parked call this tap is for, when it is a task occurrence's: its single use is the park's marker (spendPark).
	park string
	// grants are the "Allow for this task" entries this tap writes when it is spent, and only
	// then: a run grant from a tap that was never spent would be a permission nobody paid for.
	grants []string
	// under is the run key the grants are written under, when it is not the call's own trace:
	// a web grant tapped on a `spawn` belongs to the task that spawn starts (subagents.go).
	under string
	// lasts is how long the grants may wait for their run to be released (rungrants.go).
	lasts time.Duration
	// shown is the tool and target the card named, kept on the grant for the Approvals page.
	shown grantShown
	// mark is the grant on a private mark a run-scoped tap on a private-data card writes beside the others (private.go).
	mark *markAllow
	// chat are the "Allow for this chat" grants a `chat` or `chat-prefix` tap writes under the chat's key (classgrants.go).
	chat []markAllow
}

// markAllow is one grant on a private mark: `what` under `key`, which is the chat's session key or, outside a chat, the run's.
type markAllow struct {
	key, what string
	lasts     time.Duration
	shown     grantShown
}

// acceptTap reports whether a human has already tapped for exactly this call, and records the
// tap on the request for `Spend` to burn; it spends nothing. The match is never on the
// approval id alone: the tool must be the one shown, the fingerprint (sha256 over the
// arguments and their context) is recomputed here from the live call, the tag must be one the
// door wrote over that fingerprint, and the approval must not be spent. A fifth check is asked
// on the executing door only: see Spendable.
func (r *request) acceptTap() (*tap, bool) {
	c := r.call
	if c.ApprovalID == "" || c.ApprovedDigest == "" || c.ApprovedTool == "" {
		return nil, false
	}
	if brokenSpentLedger() {
		// Fail closed, belt and braces: decideSpentLedgerUnreadable refuses this earlier (chain.go),
		// but every rule that pauses reaches here directly.
		return nil, false
	}
	if c.ApprovedTool != c.Tool {
		return nil, false
	}
	// The fingerprint is required; what binds is the tag over the fingerprint computed here. A
	// call without one means ask again.
	live := liveFingerprint(c)
	if live == "" || c.ApprovedSHA256 != live {
		return nil, false
	}
	// The decision itself must be one the door wrote over these arguments. The id and fingerprint
	// are recomputable by the caller and say only that this call is the one some approval was
	// about; the tag, keyed by a secret the room does not hold, says somebody approved it.
	if decisionTagRequired() && !decisionTagMatches(c, live) {
		return nil, false
	}
	if tapTooOld(r.policy, c) {
		return nil, false
	}
	// A TAP ON A TASK'S OCCURRENCE IS FOR A PARKED CALL AND NOTHING ELSE ("One tap, one call"). It needs a park this gateway filed and has not closed, for this
	// trace, this span and this fingerprint, and its single use is the park's, not the approval id's: the id is a plain integer the agent can
	// steer, so a re-filed row could land on one already spent. This is keyed on the trace and not on the principal, so a call under the
	// standing bearer, or one whose capability the sentinel has forgotten, cannot skip it. No grant is written by such a tap.
	parkID := ""
	if strings.HasPrefix(c.TraceID, TaskLegPrefix) {
		park, ok := OpenParkFor(c.TraceID, c.SpanID, live)
		if !ok || park.Tool != c.Tool || ParkSpent(park.ID) {
			return nil, false
		}
		parkID = park.ID
	} else if tapSpent(c.ApprovalID) {
		return nil, false
	}
	t := &tap{id: c.ApprovalID, park: parkID, lasts: grantLifetime(r.policy, c), shown: shownFor(c)}
	// "ALLOW FOR THIS TASK". Recorded here, written by `spendTap` after the tag verified and
	// the tap was burned, so the room has no way to create one; see rungrants.go. The grant on a private mark comes only from a tap whose signed
	// scope is `mark`, which the console gives only a private-data card: a `run` tap on any other card for this call mints none.
	scope := c.ApprovalScope
	if parkID != "" || r.gapCard || r.heldAtAsk() {
		// A gap card (read_check.go) is Allow once and Deny: no tap on it writes a grant of any kind, whatever scope the room says it signed. So is the card of a tool its
		// connector holds at Ask for good (a send to people): the next call asks again.
		scope = ""
	}
	if scope == ScopeMark {
		// The console offers `mark` where its `rule` column says private-data, and the room can write that column. The guard's own record of what
		// asked about this exact call decides: a tap on a call it held for any other reason is a tap for once.
		if h, held := HeldNow(live); !held || h.Rule != RulePrivateData {
			scope = ""
		}
	}
	if scope == ScopeRun || scope == ScopeMark {
		t.grants = append(t.grants, fingerprintGrant(live))
	}
	if scope == ScopeMark {
		t.mark = r.mark
	}
	if scope == ScopeChat || scope == ScopeChatPrefix {
		// "Allow for this chat": on what the chain itself reached for this call (classgrants.go), never on the card's row.
		t.chat = chatGrantsFor(r, scope)
	}
	r.tap = t
	return t, true
}

// DefaultApprovalMaxAge is how long a decided approval may wait to be spent when policy.json
// sets no `approval_max_age_secs`.
const DefaultApprovalMaxAge = time.Hour

// approvalClock is "now" for a tap's age; a variable so a test can age one without waiting.
var approvalClock = time.Now

// tapTooOld reports whether the console decided this approval longer ago than the bound, or
// stamped it with a time that is not a unix-millisecond count. The stamp is inside the tag, so
// the caller cannot make an old approval young. A bound is a refusal to accept, not a spend.
func tapTooOld(p *Policy, c ToolCall) bool {
	if c.ApprovalDecidedAt == "" {
		// An unsigned deployment stamps nothing; where a key is held the tag over the stamp
		// refuses a missing one (decisionTagMatches), so an empty stamp is never a way round.
		return false
	}
	ms, err := strconv.ParseInt(c.ApprovalDecidedAt, 10, 64)
	if err != nil {
		return true
	}
	limit := DefaultApprovalMaxAge
	if p != nil && p.ApprovalMaxAgeSecs > 0 {
		limit = time.Duration(p.ApprovalMaxAgeSecs) * time.Second
	}
	return approvalClock().Sub(time.UnixMilli(ms)) > limit
}

// tapSpent reports whether an approval has already been burned. A read, taken again under the
// same lock by `spendTap`, which is the one that counts.
func tapSpent(id string) bool {
	spentMu.Lock()
	defer spentMu.Unlock()
	loadSpentLocked()
	return spent[id]
}

// spendTap burns one approval, atomically: of any number of presentations, one spends and
// every other is refused. It is keyed on the approval id alone, because a caller-supplied key
// (the digest, the trace id) would make "one tap, one execution" mean one per value the caller
// chooses; the id is safe only because the tag binds it. A failed write is a failed spend (see
// recordSpentLocked).
func spendTap(t *tap, trace string) error {
	if t.park != "" {
		// Not the approval ledger: the park's own marker, taken under the parks lock (parks.go).
		return spendPark(t.park, t.id)
	}
	spentMu.Lock()
	defer spentMu.Unlock()
	loadSpentLocked()
	// Belt and braces at the write: acceptTap already refuses while the flag is set, but a future
	// caller must not be able to spend against a ledger this process cannot read back. Read
	// directly, since brokenSpentLedger takes spentMu, which is held.
	if spentLedgerBroken {
		return fmt.Errorf("approval #%s cannot be spent: the spent-approval ledger cannot be "+
			"trusted", t.id)
	}
	if spent[t.id] {
		return fmt.Errorf("approval #%s is already spent", t.id)
	}
	if err := recordSpentLocked(t.id); err != nil {
		log.Printf("openassist-gateway: refusing an approval spend that cannot be persisted: %v", err)
		return err
	}
	spent[t.id] = true
	if t.under != "" {
		trace = t.under
	}
	for _, what := range t.grants {
		grantForRun(trace, what, t.lasts, t.shown, t.id)
	}
	if m := t.mark; m != nil {
		grantForRun(m.key, m.what, m.lasts, m.shown, t.id)
	}
	for _, c := range t.chat {
		grantForRun(c.key, c.what, c.lasts, c.shown, t.id)
	}
	return nil
}

// alreadyGrantedForRun reports whether an "Allow for this task" tap earlier in this trace
// covers this exact call, by the fingerprint recomputed from the call. It applies doctrine
// rule 8's narrowing through taintNarrowedGrant (taint.go): a grant minted before the trace's
// first taint does not cover a send or a write, while one minted after (the owner saw the
// sources and approved anyway) still covers a repeat. The narrowing lives here because
// ruleHold, outsideWriteHolds and decideTaintedTurnAsks all ask this question, and ruleHold
// precedes ruleTaintedTurnAsks in the chain.
func alreadyGrantedForRun(r *request) bool {
	if r.heldAtAsk() {
		return false
	}
	c := r.call
	return taintNarrowedGrant(r, c.TraceID, fingerprintGrant(liveFingerprint(c)), c.TraceID)
}

// Spendable reports whether this gateway may spend an approval for this call on the door that
// runs it, which needs one thing more than `/authorize`. acceptTap proves the arguments are
// the ones approved and the tap is unspent, not that this gateway ever asked anybody, so the
// executing door also requires a hold this process wrote when it answered `need_approval`:
// core decides whether the owner said yes, the holds file decides whether what they were shown is
// what is about to run.
//
// `/authorize` does not ask this, deliberately: the cloud lane relays core's rowid for a call
// the vendor CLI performs, so there is no dispatch here to bind. That door grants an opinion;
// this one grants a process.
func (p *Policy) Spendable(c ToolCall) (Hold, bool) {
	h, found := HeldNow(liveFingerprint(c))
	if !found {
		return Hold{}, false
	}
	// The hold must be about the same tool: agreeing on the fingerprint while disagreeing on the
	// tool would mean two tools were shown identical arguments and only one was asked about.
	if h.Tool != c.Tool {
		return Hold{}, false
	}
	return h, true
}

// HumanApproved reports whether d is an allow that rests on a human's yes to THIS EXACT call: a tap the door verified over the call's own fingerprint and spent
// (`RuleApproved`), or the "Allow for this task" a tap gave earlier for the same fingerprint (`RuleApprovedForTask`). It is what lets an exec ticket carry
// `Approved`: the owner was shown the exact line, environment changes and sourced scripts included, and said yes to it. Every other allow is nobody's yes.
func HumanApproved(d Decision) bool {
	return d.Decision == DecisionAllow && (d.Rule == RuleApproved || d.Rule == RuleApprovedForTask)
}
