package server

import (
	"net/http"
	"strings"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
	"openassist/gateway/internal/ticket"
)

const roomDigest = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

// startCall is a room start as core/security/roomticket.py writes it: the plugin, the stored spec's digest, its
// secret names and its tools.
func startCall(trace, span, plugin, digest string, names, tools []string) policy.ToolCall {
	if names == nil {
		names = []string{} // a start with no secrets sends [], never null
	}
	return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "room_start", ToolInput: map[string]any{
		"plugin": plugin, "spec_digest": digest, "secret_names": names, "tools": tools}}
}

func redeemStart(t *testing.T, srv *gatewayServer, id, path string) int {
	t.Helper()
	code, _ := redeem(t, srv, v1.RedeemRequest{Ticket: id, Slug: "room-secret", Method: "START", Path: path})
	return code
}

func ticketOf(got map[string]any) string {
	id, _ := got["ticket"].(string)
	return id
}

// A ROOM START IS A DECISION THIS GATEWAY TAKES AND hostd PERFORMS. The turn that needs a plugin asks with its own
// capability and gets a ticket bound to the spec's digest and the sorted secret names, in the form hostd redeems
// them (slug room-secret, method START, the digest then each name, one per line). It is spent once.
func TestARoomStartMintsATicketForExactlyTheFormHostdRedeems(t *testing.T) {
	srv, dir, _ := standingServer(t)
	tok := begin(t, srv, "the-bearer", "turn-1")

	code, got := doJSON(t, srv, http.MethodPost, "/authorize", tok,
		startCall("turn-1", "rs-1", "time", roomDigest, []string{"token", "api-key"}, []string{"get_current_time"}))
	id := ticketOf(got)
	if code != http.StatusOK || got["decision"] != "allow" || id == "" {
		t.Fatalf("a room start under its capability: %d %v", code, got)
	}
	hostdPath := "turn-1\n" + roomDigest + "\napi-key\ntoken"
	if code := redeemStart(t, srv, id, hostdPath); code != http.StatusOK {
		t.Errorf("hostd's redeem of the ticket: %d", code)
	}
	if code := redeemStart(t, srv, id, hostdPath); code != http.StatusForbidden {
		t.Errorf("a second redeem of one ticket: %d, want 403", code)
	}

	rows := 0
	for _, row := range auditRows(t, dir) {
		if row["tool"] == "room_start" && row["decision"] == "allow" && strings.Contains(row["reason"].(string), "connector time") &&
			strings.Contains(row["reason"].(string), roomDigest) {
			rows++
		}
	}
	if rows != 1 {
		t.Errorf("%d allow rows name the plugin and the digest, want 1", rows)
	}
}

// A ROOM START'S ALLOW ROW SAYS A SIGNED PERMIT WENT OUT: the ticket is what hostd spends before it opens the room's secrets, so a row without the flag would read as a
// start nothing was signed for. A refused start mints none and its row says nothing of one.
func TestARoomStartsAllowRowSaysItsTicketWentOut(t *testing.T) {
	srv, dir, _ := standingServer(t)
	tok := begin(t, srv, "the-bearer", "turn-1")
	_, allowed := doJSON(t, srv, http.MethodPost, "/authorize", tok,
		startCall("turn-1", "rs-ok", "time", roomDigest, []string{"token"}, []string{"get_current_time"}))
	if ticketOf(allowed) == "" {
		t.Fatalf("control: the start minted no ticket: %v", allowed)
	}
	doJSON(t, srv, http.MethodPost, "/authorize", tok, startCall("turn-1", "rs-bad", "time", "not-a-digest", nil, nil))

	seen := map[string]bool{}
	for _, row := range auditRows(t, dir) {
		if row["tool"] == "room_start" && (row["span_id"] == "rs-ok" || row["span_id"] == "rs-bad") {
			seen[row["span_id"].(string)] = true
			if got, want := row["ticket"] == true, row["span_id"] == "rs-ok"; got != want {
				t.Errorf("span %v (%v): ticket %v on its row, want %v", row["span_id"], row["decision"], got, want)
			}
		}
	}
	if !seen["rs-ok"] || !seen["rs-bad"] {
		t.Errorf("rows read for %v, want both the start and the refusal", seen)
	}
}

// A SECRET NAMED IN THE SPEC'S GRAMMAR STARTS, DOT AND ALL: the Gmail manifest names `oauth-client.google`, and a
// start the sentinel refused for it would be the first real plugin's first failure.
func TestARoomStartMayNameASecretWithADot(t *testing.T) {
	srv, _, _ := standingServer(t)
	tok := begin(t, srv, "the-bearer", "turn-1")
	code, got := doJSON(t, srv, http.MethodPost, "/authorize", tok,
		startCall("turn-1", "gm", "gmail", roomDigest, []string{"token", "oauth-client.google"}, []string{"create_draft"}))
	if code != http.StatusOK || ticketOf(got) == "" {
		t.Fatalf("a start naming oauth-client.google: %d %v", code, got)
	}
	if code := redeemStart(t, srv, ticketOf(got), "turn-1\n"+roomDigest+"\noauth-client.google\ntoken"); code != http.StatusOK {
		t.Errorf("hostd's redeem for the dotted name: %d", code)
	}
}

// A TICKET IS WORTH NOTHING FOR ANOTHER TURN, SPEC OR SET OF SECRETS, and nothing minted for another purpose
// opens a room's secrets: each variant is a fresh ticket, because a wrong presentation burns the one it used.
func TestARoomStartTicketBuysNothingElse(t *testing.T) {
	srv, _, _ := standingServer(t)
	tok := begin(t, srv, "the-bearer", "turn-1")
	ask := func(span string) string {
		_, got := doJSON(t, srv, http.MethodPost, "/authorize", tok,
			startCall("turn-1", span, "time", roomDigest, []string{"alpha", "zeta"}, []string{"get_current_time"}))
		return ticketOf(got)
	}
	other := strings.Repeat("f", 64)
	for name, path := range map[string]string{
		"another digest": "turn-1\n" + other + "\nalpha\nzeta",
		"a name added":   "turn-1\n" + roomDigest + "\nalpha\nbeta\nzeta",
		"a name dropped": "turn-1\n" + roomDigest + "\nalpha",
		"unsorted":       "turn-1\n" + roomDigest + "\nzeta\nalpha",
		"no names":       "turn-1\n" + roomDigest,
		"another turn":   "turn-2\n" + roomDigest + "\nalpha\nzeta",
		"no trace":       roomDigest + "\nalpha\nzeta",
	} {
		if code := redeemStart(t, srv, ask("v-"+name), path); code != http.StatusForbidden {
			t.Errorf("%s: redeemed (%d)", name, code)
		}
	}
	id := ask("wrong-words")
	if code, _ := redeem(t, srv, v1.RedeemRequest{Ticket: id, Slug: "box-secret", Method: "START", Path: "turn-1\n" + roomDigest + "\nalpha\nzeta"}); code != http.StatusForbidden {
		t.Errorf("redeemed under another slug: %d", code)
	}
	// The generic binding for the same words is another domain.
	path := "turn-1\n" + roomDigest + "\nalpha\nzeta"
	forged, err := srv.tickets.Mint(ticket.Binding("room-secret", "START", path, ""))
	if err != nil {
		t.Fatal(err)
	}
	if code := redeemStart(t, srv, forged, path); code != http.StatusForbidden {
		t.Errorf("a connector-bound ticket opened a room start: %d", code)
	}
	if code := redeemStart(t, srv, ask("control"), path); code != http.StatusOK {
		t.Errorf("control, the exact presentation: %d", code)
	}
	// THE TRACE IS THE ASKING TURN'S, not a constant: a start asked under turn-2 is redeemed for turn-2 alone, and the room
	// the broker records for it is turn-2's.
	second := begin(t, srv, "the-bearer", "turn-2")
	_, got := doJSON(t, srv, http.MethodPost, "/authorize", second,
		startCall("turn-2", "t2", "time", roomDigest, []string{"alpha", "zeta"}, []string{"get_current_time"}))
	if code := redeemStart(t, srv, ticketOf(got), "turn-1\n"+roomDigest+"\nalpha\nzeta"); code != http.StatusForbidden {
		t.Errorf("a start asked under turn-2 was redeemed as turn-1's: %d", code)
	}
	_, got = doJSON(t, srv, http.MethodPost, "/authorize", second,
		startCall("turn-2", "t2b", "time", roomDigest, []string{"alpha", "zeta"}, []string{"get_current_time"}))
	if code := redeemStart(t, srv, ticketOf(got), "turn-2\n"+roomDigest+"\nalpha\nzeta"); code != http.StatusOK {
		t.Errorf("a start asked under turn-2, redeemed as turn-2's: %d", code)
	}
	attacks.Check(t, "rt-44", !t.Failed())
}

// A ROOM START WITHOUT THE TURN'S CAPABILITY IS REFUSED, and so is one whose arguments are not a start. Nothing
// is minted, and each refusal leaves a row.
func TestARoomStartNeedsALiveCapabilityAndWellFormedArguments(t *testing.T) {
	srv, dir, _ := standingServer(t)
	tok := begin(t, srv, "the-bearer", "turn-1")
	live := srv.tickets.Live()

	refused := func(label, bearer string, want int, rule string, call policy.ToolCall) {
		t.Helper()
		code, got := doJSON(t, srv, http.MethodPost, "/authorize", bearer, call)
		if code != want || ruleOf(got) != rule || ticketOf(got) != "" {
			t.Errorf("%s: %d %v, want %d %s and no ticket", label, code, got, want, rule)
		}
	}
	good := func(span string) policy.ToolCall {
		return startCall("turn-1", span, "time", roomDigest, []string{"token"}, []string{"get_current_time"})
	}
	// The standing bearer naming a trace nobody minted a capability for holds none.
	refused("no capability", "the-bearer", 403, policy.RuleTraceNeedsCapability,
		startCall("nobody", "a", "time", roomDigest, nil, nil))
	// ... and naming a live turn's trace is the replay refusal.
	refused("a replayed trace", "the-bearer", 403, policy.RuleTraceNeedsCapability, good("b"))
	refused("no bearer", "", 401, policy.RuleUnauthenticated, good("c"))
	refused("another trace", tok, 403, policy.RuleTraceNotYours, startCall("turn-2", "d", "time", roomDigest, nil, nil))

	malformed := map[string]func(map[string]any){
		"a plugin that is no closure name": func(in map[string]any) { in["plugin"] = "Time/../x" },
		"a short digest":                   func(in map[string]any) { in["spec_digest"] = roomDigest[:63] },
		"an upper-case digest":             func(in map[string]any) { in["spec_digest"] = strings.ToUpper(roomDigest) },
		"a name outside the spec grammar":  func(in map[string]any) { in["secret_names"] = []any{"Token"} },
		"a name past the spec's length":    func(in map[string]any) { in["secret_names"] = []any{"a" + strings.Repeat("b", 32)} },
		"a name that starts with a dot":    func(in map[string]any) { in["secret_names"] = []any{".token"} },
		"a name listed twice":              func(in map[string]any) { in["secret_names"] = []any{"token", "token"} },
		"a name with a newline":            func(in map[string]any) { in["secret_names"] = []any{"a\nb"} },
		"too many names": func(in map[string]any) {
			names := make([]any, maxRoomSecrets+1)
			for i := range names {
				names[i] = "n" + strings.Repeat("a", i)
			}
			in["secret_names"] = names
		},
		"secrets that are not a list": func(in map[string]any) { in["secret_names"] = "token" },
		"no secrets key":              func(in map[string]any) { delete(in, "secret_names") },
		"a tool listed twice":         func(in map[string]any) { in["tools"] = []any{"x", "x"} },
		"no tools key":                func(in map[string]any) { delete(in, "tools") },
	}
	for label, mutate := range malformed {
		call := good("m-" + label)
		mutate(call.ToolInput)
		refused(label, tok, 400, policy.RuleMalformedRequest, call)
	}
	if srv.tickets.Live() != live {
		t.Errorf("a refused room start minted %d tickets", srv.tickets.Live()-live)
	}
	deny := 0
	for _, row := range auditRows(t, dir) {
		if row["tool"] == "room_start" && row["decision"] == "deny" {
			deny++
		}
	}
	if want := 3 + len(malformed); deny != want {
		t.Errorf("%d deny rows for the refused starts, want %d", deny, want)
	}

	// CONTROLS: the same start is served, and a start that names no secrets (a plugin with none) is too.
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", tok, good("ok")); code != 200 || ticketOf(got) == "" {
		t.Errorf("control, a well-formed start: %d %v", code, got)
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", tok,
		startCall("turn-1", "none", "clock", roomDigest, []string{}, []string{"now"})); code != 200 || ticketOf(got) == "" {
		t.Errorf("control, a start with no secrets: %d %v", code, got)
	}
}

// A TICKET OUTLIVES NOTHING: past RoomStartTTL the redeem is refused.
func TestARoomStartTicketExpires(t *testing.T) {
	srv, _, _ := standingServer(t)
	now := time.Now()
	srv.tickets = ticket.NewTicketsWithClock(func() time.Time { return now })
	tok := begin(t, srv, "the-bearer", "turn-1")
	_, got := doJSON(t, srv, http.MethodPost, "/authorize", tok,
		startCall("turn-1", "a", "time", roomDigest, []string{"token"}, []string{"get_current_time"}))
	now = now.Add(ticket.RoomStartTTL)
	if code := redeemStart(t, srv, ticketOf(got), "turn-1\n"+roomDigest+"\ntoken"); code != http.StatusForbidden {
		t.Errorf("an expired ticket redeemed: %d", code)
	}
}

// A SCOPED CAPABILITY MAY NOT START A ROOM unless its scope names the tool: a narrower job is not handed secrets.
func TestAScopedCapabilityCannotStartARoom(t *testing.T) {
	srv, _ := scopeServer(t)
	scoped := beginScoped(t, srv, "scoped-1", "notes-read")
	code, got := doJSON(t, srv, http.MethodPost, "/authorize", scoped,
		startCall("scoped-1", "a", "time", roomDigest, nil, []string{"get_current_time"}))
	if code != http.StatusForbidden || ruleOf(got) != policy.RuleScopeOutside || ticketOf(got) != "" {
		t.Errorf("a scoped capability's room start: %d %v", code, got)
	}
}

// A TOOL THE SPEC DOES NOT NAME IS REFUSED IF IT IS CALLED ANYWAY, and so is every plugin call before a room is started.
// An MCP call to a tool outside the started plugin's tools, to a plugin the trace did not start, or in a trace that started
// no room is a 403 room-tool-unnamed with a row; only the named tool is served, and no tool that is no plugin's is judged.
func TestAToolOutsideTheSpecIsRefusedAtTheSentinel(t *testing.T) {
	srv, dir, _ := standingServer(t)
	pol := srv.currentPolicy()
	pol.Allow = append(pol.Allow, "mcp__time__get_current_time", "mcp__time__convert_time", "mcp__other__ping")
	tok := begin(t, srv, "the-bearer", "turn-1")
	free := begin(t, srv, "the-bearer", "turn-2")
	call := func(trace, tool string) policy.ToolCall {
		return policy.ToolCall{TraceID: trace, SpanID: "c-" + trace + tool, Ns: "work", Tool: tool, ToolInput: map[string]any{}}
	}
	outside := func(trace, bearer, tool string) bool {
		t.Helper()
		_, got := doJSON(t, srv, http.MethodPost, "/authorize", bearer, call(trace, tool))
		return ruleOf(got) == policy.RuleRoomToolUnnamed
	}

	// Before any start no plugin call is served: a plugin runs in a room its own trace started.
	if !outside("turn-1", tok, "mcp__time__convert_time") {
		t.Fatal("a plugin call in a trace that started no room was not refused by the room check")
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", tok,
		startCall("turn-1", "rs", "time", roomDigest, nil, []string{"get_current_time"})); code != 200 {
		t.Fatalf("the start: %d", code)
	}
	for _, tool := range []string{"mcp__time__convert_time", "mcp__other__ping", "mcp__time__", "mcp__time"} {
		if !outside("turn-1", tok, tool) {
			t.Errorf("%s was not refused after a start whose spec names only get_current_time", tool)
		}
	}
	if outside("turn-1", tok, "mcp__time__get_current_time") {
		t.Error("the tool the spec names was refused by the room check")
	}
	if !outside("turn-2", free, "mcp__time__convert_time") {
		t.Error("another trace was served on a start it did not make")
	}
	if outside("turn-1", tok, "web_fetch") {
		t.Error("a tool that is no plugin's was judged by the room check")
	}

	// A start for the same plugin replaces its list; a later spec does not widen the earlier one in place.
	doJSON(t, srv, http.MethodPost, "/authorize", tok, startCall("turn-1", "rs2", "time", roomDigest, nil, []string{"convert_time"}))
	if !outside("turn-1", tok, "mcp__time__get_current_time") || outside("turn-1", tok, "mcp__time__convert_time") {
		t.Error("a second start did not replace the plugin's list")
	}

	refusals := 0
	for _, row := range auditRows(t, dir) {
		if row["rule"] == policy.RuleRoomToolUnnamed && row["decision"] == "deny" {
			refusals++
		}
	}
	if refusals != 7 {
		t.Errorf("%d room-tool-unnamed rows, want one per refusal (7)", refusals)
	}
}

// A RUN HOLDS AT MOST maxRoomPlugins PLUGINS: the one past it is refused, a restart of one it holds is not.
func TestARunCannotStartUnboundedPlugins(t *testing.T) {
	srv, _, _ := standingServer(t)
	tok := begin(t, srv, "the-bearer", "turn-1")
	start := func(i int) int {
		code, _ := doJSON(t, srv, http.MethodPost, "/authorize", tok,
			startCall("turn-1", "p", "plug"+strings.Repeat("a", i), roomDigest, nil, []string{"x"}))
		return code
	}
	for i := 0; i < maxRoomPlugins; i++ {
		if code := start(i); code != 200 {
			t.Fatalf("plugin %d: %d", i, code)
		}
	}
	if code := start(maxRoomPlugins); code != http.StatusBadRequest {
		t.Errorf("the plugin past the cap: %d", code)
	}
	if code := start(0); code != 200 {
		t.Errorf("a restart of a plugin the run holds: %d", code)
	}
}

// THE PLUGIN-INSTALL JOB IS MINTED A CAPABILITY THAT MAY START A ROOM AND DO NOTHING ELSE. An install runs in the console and not in
// a turn: it lists a checked server's tools in a room of its own, on a ticket asked as job:plugin-install, whose scope names the
// room start alone, and which names no parent, so no run's lineage or taint reaches it. Controls: another job's capability is refused
// a room start by its own scope, and the install's is refused a shell and a fetch.
func TestThePluginInstallJobIsMintedACapabilityThatMayStartARoomAndNothingElse(t *testing.T) {
	srv, _, _ := standingServer(t)
	pol := srv.currentPolicy()
	pol.Scopes = map[string]policy.Scope{"room-start": {Tools: []string{policy.RoomStartTool}}, "fetch": {Tools: []string{"web_fetch"}}}
	pol.Jobs = map[string]policy.Job{"plugin-install": {Scope: "room-start", TTLSecsMax: 600, RootOnly: true},
		"fetcher": {Scope: "fetch", TTLSecsMax: 600}}
	ceiling := 900
	pol.TurnTTLSecsMax = &ceiling

	mint := func(trace, job string) string {
		t.Helper()
		code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: trace, Job: job})
		tok, _ := got["capability"].(string)
		if code != http.StatusOK || tok == "" {
			t.Fatalf("/turns/begin for %s answered %d %v", job, code, got)
		}
		return tok
	}
	install, fetcher := mint("pi-1", "plugin-install"), mint("pf-1", "fetcher")
	if g, _ := srv.capabilities.Grant(install, srv.turnGrace); g.Principal != "job:plugin-install" || g.Scope != "room-start" {
		t.Errorf("the install holds %+v, want job:plugin-install under room-start", g)
	}

	code, got := doJSON(t, srv, http.MethodPost, "/authorize", install, startCall("pi-1", "rs-1", "widgets", roomDigest, nil, []string{}))
	if code != http.StatusOK || got["decision"] != "allow" || ticketOf(got) == "" {
		t.Fatalf("the install's room start: %d %v", code, got)
	}
	for label, call := range map[string]policy.ToolCall{"a shell": bashCall("pi-1", "b-1"), "a fetch": standingFetch("pi-1", "f-1")} {
		if code, out := doJSON(t, srv, http.MethodPost, "/authorize", install, call); code != http.StatusForbidden || ruleOf(out) != policy.RuleScopeOutside {
			t.Errorf("the install running %s: %d/%v, want 403/%s", label, code, ruleOf(out), policy.RuleScopeOutside)
		}
	}
	code, out := doJSON(t, srv, http.MethodPost, "/authorize", fetcher, startCall("pf-1", "rs-2", "widgets", roomDigest, nil, []string{}))
	if code != http.StatusForbidden || ruleOf(out) != policy.RuleScopeOutside {
		t.Errorf("another job's room start: %d/%v, want 403/%s", code, ruleOf(out), policy.RuleScopeOutside)
	}
	if code, _ := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "pi-2", ParentTraceID: "pi-1", Job: "plugin-install"}); code == http.StatusOK {
		t.Errorf("the install job was minted under a parent trace")
	}
}
