package policy

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/digest"
)

// "Allow for this task" and the fetch that asks. A tap tagged `run` admits the same call — or,
// for a fetch, the same host — for the rest of THAT trace, and never in another one.

func runTagFor(key, id, trace, span, tool, decidedAt, content, scope string) string {
	parts := []string{"v2", id, trace, span, tool, "approved", decidedAt, content}
	if scope == ScopeRun || scope == ScopeMark || scope == ScopeChat || scope == ScopeChatPrefix {
		parts = append(parts, scope)
	}
	mac := hmac.New(sha256.New, []byte(key))
	mac.Write([]byte(strings.Join(parts, "|")))
	return hex.EncodeToString(mac.Sum(nil))
}

func fetchPolicy() *Policy {
	return &Policy{
		Version:           1,
		MaxSubagentDepth:  1,
		Allow:             []string{"web_fetch", "Bash", "bash"},
		IrreversibleBash:  []string{"rm"},
		PauseIrreversible: true,
		EgressAllowlist:   []string{"pypi.org"},
		Namespaces:        map[string]NamespacePolicy{"work": {}},
	}
}

func signed(call ToolCall, id, scope string) ToolCall {
	call.ApprovalID = id
	call.ApprovedTool = call.Tool
	call.ApprovedDigest = digest.Of(call.Tool, call.ToolInput)
	call.ApprovedSHA256 = digest.InputSHA256(call.Tool, call.ToolInput,
		digest.Context{Ns: call.Ns, Cwd: call.Cwd})
	call.ApprovalDecidedAt = decidedNow
	call.ApprovalScope = scope
	call.ApprovalMAC = runTagFor(testApprovalKey, id, call.TraceID, call.SpanID, call.Tool,
		call.ApprovalDecidedAt, call.ApprovedSHA256, scope)
	return call
}

func freshScope(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv(approvalKeyEnv, testApprovalKey)
	ForgetSpentApprovals()
	ForgetRunGrants()
	t.Cleanup(ForgetSpentApprovals)
	t.Cleanup(ForgetRunGrants)
	return dir
}

func fetchCall(dir, trace, span, url string) ToolCall {
	return ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "web_fetch", Cwd: dir,
		ToolInput: map[string]any{"url": url}}
}

// askingPolicy is fetchPolicy with the owner's `read` set to ask: an unlisted host is a card again, which is what the run-grant walls
// below are about. The default is allow (egress_asks.go).
func askingPolicy() *Policy {
	p := fetchPolicy()
	p.Ask = map[string]string{AskRead: PostureAsk}
	return p
}

func TestAFetchToAnUnlistedHostPassesUnlessTheOwnerSetReadToAsk(t *testing.T) {
	dir := freshScope(t)
	if got := fetchPolicy().Authorize(fetchCall(dir, "t-1", "s-0", "https://example.com/")); got.Decision != DecisionAllow || got.Rule != RuleAllowed {
		t.Fatalf("an unlisted read answered %s/%s; it should pass", got.Decision, got.Rule)
	}
	got := askingPolicy().Authorize(fetchCall(dir, "t-1", "s-1", "https://example.com/"))
	if got.Decision != DecisionNeedApproval || got.Rule != RuleEgressAsks {
		t.Fatalf("an unlisted read answered %s/%s with read set to ask", got.Decision, got.Rule)
	}
	if !strings.Contains(got.Reason, "example.com") {
		t.Errorf("the question does not name the host: %q", got.Reason)
	}
	// A LISTED host still needs no tap: the allowlist is the set that is not asked about.
	if got := fetchPolicy().Authorize(fetchCall(dir, "t-1", "s-2", "https://pypi.org/x")); got.Decision != DecisionAllow {
		t.Errorf("a listed host answered %s/%s", got.Decision, got.Rule)
	}
}

func TestAHostAllowedForTheTaskIsAdmittedInThatRunOnly(t *testing.T) {
	dir := freshScope(t)
	p := askingPolicy()
	first := signed(fetchCall(dir, "t-1", "s-1", "https://example.com/"), "7", "run")
	if got := p.Authorize(first); got.Decision != DecisionAllow || got.Rule != RuleApproved {
		t.Fatalf("the tapped fetch answered %s/%s", got.Decision, got.Rule)
	}
	again := p.Authorize(fetchCall(dir, "t-1", "s-2", "https://example.com/other"))
	if again.Decision != DecisionAllow || again.Rule != RuleApprovedForTask {
		t.Errorf("a second fetch to the same host in the same run answered %s/%s",
			again.Decision, again.Rule)
	}
	other := p.Authorize(fetchCall(dir, "t-2", "s-3", "https://example.com/"))
	if other.Decision != DecisionNeedApproval {
		t.Errorf("a fetch in a NEW run was admitted by another run's tap: %s/%s",
			other.Decision, other.Rule)
	}
}

func TestARunScopedTapAdmitsTheSameCallInThatRunOnly(t *testing.T) {
	dir := freshScope(t)
	p := fetchPolicy()
	cmd := map[string]any{"command": "rm -rf /workspace/*"}
	call := ToolCall{TraceID: "t-1", SpanID: "s-1", Ns: "work", Tool: "Bash", Cwd: dir,
		ToolInput: cmd}
	if got := p.Authorize(signed(call, "9", "run")); got.Rule != RuleApproved {
		t.Fatalf("the tapped call answered %s/%s", got.Decision, got.Rule)
	}
	repeat := call
	repeat.SpanID = "s-2"
	if got := p.Authorize(repeat); got.Decision != DecisionAllow || got.Rule != RuleApprovedForTask {
		t.Errorf("the same call again in the same run answered %s/%s", got.Decision, got.Rule)
	}
	elsewhere := call
	elsewhere.TraceID, elsewhere.SpanID = "t-2", "s-3"
	if got := p.Authorize(elsewhere); got.Decision != DecisionNeedApproval {
		t.Errorf("the same call in ANOTHER run was admitted: %s/%s", got.Decision, got.Rule)
	}
	different := call
	different.SpanID, different.ToolInput = "s-4", map[string]any{"command": "rm -rf /data"}
	if got := p.Authorize(different); got.Decision != DecisionNeedApproval {
		t.Errorf("a DIFFERENT call in the same run was admitted: %s/%s", got.Decision, got.Rule)
	}
}

func TestAOnceTapAdmitsNoRepeatAndCannotBeWidenedToRun(t *testing.T) {
	dir := freshScope(t)
	p := fetchPolicy()
	call := ToolCall{TraceID: "t-1", SpanID: "s-1", Ns: "work", Tool: "Bash", Cwd: dir,
		ToolInput: map[string]any{"command": "rm -rf /workspace/*"}}
	// A tag signed as ONCE, presented claiming RUN: the scope is inside the tag.
	widened := signed(call, "11", "once")
	widened.ApprovalScope = "run"
	if got := p.Authorize(widened); got.Decision == DecisionAllow {
		t.Fatalf("a once tag presented as run was accepted: %s", got.Rule)
	}
	if got := p.Authorize(signed(call, "12", "once")); got.Rule != RuleApproved {
		t.Fatalf("the once tap answered %s/%s", got.Decision, got.Rule)
	}
	repeat := call
	repeat.SpanID = "s-2"
	if got := p.Authorize(repeat); got.Decision != DecisionNeedApproval {
		t.Errorf("a once tap admitted a repeat: %s/%s", got.Decision, got.Rule)
	}
}

// A TAP AUTHORISES THE EXACT CALL IT WAS SHOWN; a call whose tool, fingerprint or id differs
// is decided as if no tap existed. Each variation below carries a tag the door really signed
// for the original, so the only thing that differs is the one field under test.
func TestATapAuthorisesTheExactCallItWasShownAndAnythingElseIsDecidedAfresh(t *testing.T) {
	dir := freshScope(t)
	p := fetchPolicy()
	shown := ToolCall{TraceID: "t-1", SpanID: "s-1", Ns: "work", Tool: "Bash", Cwd: dir,
		ToolInput: map[string]any{"command": "rm -rf /workspace/*"}}
	tap := signed(shown, "22", "once")

	mutated := tap
	mutated.ToolInput = map[string]any{"command": "rm -rf /memory"}
	if got := p.Authorize(mutated); got.Decision != DecisionNeedApproval {
		t.Errorf("a different command under the tap answered %s/%s", got.Decision, got.Rule)
	}
	otherTool := tap
	otherTool.Tool = "bash"
	if got := p.Authorize(otherTool); got.Decision != DecisionNeedApproval {
		t.Errorf("a different tool under the tap answered %s/%s", got.Decision, got.Rule)
	}
	otherID := tap
	otherID.ApprovalID = "23"
	if got := p.Authorize(otherID); got.Decision != DecisionNeedApproval {
		t.Errorf("a different id under the tap answered %s/%s", got.Decision, got.Rule)
	}
	// None of those spent it: the call that was shown still runs, exactly once.
	if got := p.Authorize(tap); got.Rule != RuleApproved {
		t.Fatalf("the shown call answered %s/%s after the attempts", got.Decision, got.Rule)
	}
	if got := p.Authorize(tap); got.Decision != DecisionNeedApproval {
		t.Errorf("a spent tap was spent again: %s/%s", got.Decision, got.Rule)
	}
}

// A SEARCH PASSES: no card, whatever it says, once the private-data check ahead of it has read what it sends. `send: deny`
// refuses it with no card, and a query longer than a search sends is refused outright.

func searchPolicy() *Policy {
	p := fetchPolicy()
	p.Allow = append(p.Allow, SearchToolName)
	p.NetworkTools = []string{"web_fetch", SearchToolName}
	p.ToolHosts = map[string]string{SearchToolName: "html.duckduckgo.com"}
	p.EgressAllowlist = append(p.EgressAllowlist, "html.duckduckgo.com")
	return p
}

func searchCall(dir, trace, span, query string) ToolCall {
	return ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: SearchToolName, Cwd: dir,
		ToolInput: map[string]any{"query": query}}
}

func TestASearchPassesAndTheRowNamesTheHost(t *testing.T) {
	dir := freshScope(t)
	got := searchPolicy().Authorize(searchCall(dir, "t-1", "s-1", "fernhollow weather"))
	if got.Decision != DecisionAllow || got.Rule != RuleAllowed {
		t.Fatalf("a search answered %s/%s; it should pass", got.Decision, got.Rule)
	}
	if got.Host != "html.duckduckgo.com" {
		t.Errorf("the decision records host %q, not the search host", got.Host)
	}
	if strings.Contains(got.Reason, "fernhollow weather") {
		t.Errorf("the reason repeats the query, which the ledger would keep: %q", got.Reason)
	}
}

func TestASearchPassesAfterAPageWasReadAndInAnyRun(t *testing.T) {
	dir := freshTaintScope(t)
	p := searchPolicy()
	readAPage(t, p, dir, "t-1")
	for _, trace := range []string{"t-1", "t-2"} {
		if got := p.Authorize(searchCall(dir, trace, "s-"+trace, "a different question")); got.Decision != DecisionAllow || got.Rule != RuleAllowed {
			t.Errorf("%s: a search answered %s/%s; rule 8 does not ask about a search", trace, got.Decision, got.Rule)
		}
	}
	// A search is no grant for a fetch: an unlisted host still follows the owner's standing answer.
	p.Ask = map[string]string{AskRead: PostureAsk}
	if fetch := p.Authorize(fetchCall(dir, "t-1", "s-4", "https://example.com/")); fetch.Rule != RuleEgressAsks {
		t.Errorf("a fetch of an unlisted host answered %s/%s with read set to ask", fetch.Decision, fetch.Rule)
	}
}

func TestSendSetToDenyRefusesASearchWithoutACard(t *testing.T) {
	dir := freshScope(t)
	p := searchPolicy()
	p.Ask = map[string]string{AskSend: PostureDeny}
	got := p.Authorize(searchCall(dir, "t-1", "s-1", "anything"))
	if got.Decision != DecisionDeny || got.Rule != RuleAskFirst {
		t.Fatalf("send=deny answered %s/%s for a search", got.Decision, got.Rule)
	}
	if !strings.Contains(got.Reason, "send to deny in what asks first") {
		t.Errorf("the refusal does not say which lever: %q", got.Reason)
	}
}

func TestASearchQueryLongerThanASearchSendsIsRefused(t *testing.T) {
	dir := freshScope(t)
	got := searchPolicy().Authorize(searchCall(dir, "t-1", "s-1",
		strings.Repeat("a", MaxSearchQuery+1)))
	if got.Decision != DecisionDeny || got.Rule != RuleSearchQueryTooLong {
		t.Fatalf("an over-long query answered %s/%s", got.Decision, got.Rule)
	}
	if got := searchPolicy().Authorize(searchCall(dir, "t-1", "s-2",
		strings.Repeat("a", MaxSearchQuery))); got.Rule != RuleAllowed {
		t.Errorf("a query of exactly the cap answered %s/%s", got.Decision, got.Rule)
	}
}

// restartGrants is a fresh gateway process as the grants see one: the map empty and the ledger not yet read, the audit dir where it was.
func restartGrants() {
	runGrantsMu.Lock()
	defer runGrantsMu.Unlock()
	runGrants, runGrantsLoaded = map[string]grant{}, false
}

// A GRANT OUTLIVES A REDEPLOY, AND SO DO START CLEAN AND A REVOKE: a restart that forgot a tap asked the owner again for what the owner allowed.
func TestARunGrantAndAChatGrantSurviveAGatewayRestart(t *testing.T) {
	dir := freshScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := askingPolicy()
	if got := p.Authorize(signed(fetchCall(dir, "t-1", "s-1", "https://example.com/"), "7", "run")); got.Rule != RuleApproved {
		t.Fatalf("the tapped fetch answered %s/%s", got.Decision, got.Rule)
	}
	chat := SessionKey("chat-1")
	grantForRun(chat, classGrantName(CaseCommand), SessionGrantTTL, grantShown{tool: "bash", target: "commands"}, "8")
	restartGrants()
	if got := p.Authorize(fetchCall(dir, "t-1", "s-2", "https://example.com/other")); got.Rule != RuleApprovedForTask {
		t.Errorf("after a restart the host allowed for the task answered %s/%s", got.Decision, got.Rule)
	}
	if !grantedForRun(chat, classGrantName(CaseCommand)) {
		t.Error("after a restart the chat's class grant was gone")
	}
	// The one tap wrote two grants, the exact call's and the host's. Only the host's answers a fetch, and the list's order does not tell
	// them apart: two written in one millisecond sort by their random ids.
	var host string
	for _, g := range LiveGrants() {
		if g.ApprovalID == "7" && g.Target == "example.com" {
			host = g.ID
		}
	}
	if host == "" || !RevokeGrant(host) || ReleaseRunGrants([]string{chat}) != 1 {
		t.Fatalf("control: the revoke or Start clean took nothing (grants %v)", LiveGrants())
	}
	restartGrants()
	if got := p.Authorize(fetchCall(dir, "t-1", "s-3", "https://example.com/")); got.Decision != DecisionNeedApproval {
		t.Errorf("a revoked grant came back with the restart: %s/%s", got.Decision, got.Rule)
	}
	if grantedForRun(chat, classGrantName(CaseCommand)) {
		t.Error("a grant Start clean released came back with the restart")
	}
}

// An expired grant is not read back, and a ledger that cannot be read loads nothing: a restart may cost a tap, never grant one.
func TestARestartReadsBackNoExpiredOrUnreadableGrant(t *testing.T) {
	dir := freshScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir(""); runGrantClock = time.Now })
	grantForRun("t-1", hostGrant("example.com"), time.Minute, grantShown{}, "7")
	runGrantClock = func() time.Time { return time.Now().Add(2 * time.Minute) }
	restartGrants()
	if grantedForRun("t-1", hostGrant("example.com")) {
		t.Error("an expired grant was read back after a restart")
	}
	runGrantClock = time.Now
	grantForRun("t-2", hostGrant("example.com"), time.Hour, grantShown{}, "8")
	if err := os.WriteFile(filepath.Join(dir, "run-grants"), []byte("{not json\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	restartGrants()
	if grantedForRun("t-2", hostGrant("example.com")) {
		t.Error("a ledger that cannot be read granted something")
	}
}
