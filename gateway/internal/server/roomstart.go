package server

import (
	"fmt"
	"log"
	"net/http"
	"regexp"
	"sync"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/mcpname"
	"openassist/gateway/internal/policy"
	"openassist/gateway/internal/ticket"
)

// roomStartTool is the /authorize tool name of a room start. It is decided here, before the rule chain: no
// rule reads it, so the allow list never names it and no run can be handed it by a policy edit. A scope may list it
// (policy.RoomStartTool), which is how the plugin-install job is minted a capability that may start a room and nothing else.
const roomStartTool = policy.RoomStartTool

// Bounds on one room start. A secret count is hostd's own cap on a room's names; the others keep a live
// capability from filling this process's memory with allow-lists.
const (
	maxRoomSecrets = 16
	maxRoomTools   = 256
	maxRoomPlugins = 16
)

var (
	specDigestRE = regexp.MustCompile(`^[0-9a-f]{64}$`)
	// roomSecretRE is the spec's secret-name grammar (core/plugins/domain/workload_spec.py SECRET), which allows a
	// dot: a connector's OAuth client is named `oauth-client.<vendor>`.
	roomSecretRE = regexp.MustCompile(`^[a-z][a-z0-9_.-]{0,31}$`)
	// roomToolRE is the spec's tool grammar (core/plugins/domain/workload_spec.py TOOL): a bare name, as the
	// server advertises it, not the wire name the model sees.
	roomToolRE = regexp.MustCompile(`^[a-z][a-z0-9_.-]{0,63}$`)
)

type roomStart struct {
	plugin, digest string
	names, tools   []string
}

// parseRoomStart reads a room start's arguments, or says what is wrong with them.
func parseRoomStart(in map[string]any) (roomStart, string) {
	plugin, _ := in["plugin"].(string)
	digest, _ := in["spec_digest"].(string)
	names, okNames := stringList(in["secret_names"], roomSecretRE.MatchString, maxRoomSecrets)
	tools, okTools := stringList(in["tools"], roomToolRE.MatchString, maxRoomTools)
	switch {
	case !mcpname.RE.MatchString(plugin):
		return roomStart{}, "a room start names the connector as an MCP closure name"
	case !specDigestRE.MatchString(digest):
		return roomStart{}, "a room start names its spec by the 64 hex digits of its digest"
	case !okNames:
		return roomStart{}, fmt.Sprintf("secret_names must be at most %d distinct names in the spec's secret-name grammar", maxRoomSecrets)
	case !okTools:
		return roomStart{}, fmt.Sprintf("tools must be at most %d distinct bare tool names", maxRoomTools)
	}
	return roomStart{plugin: plugin, digest: digest, names: names, tools: tools}, ""
}

// stringList is v as a list of at most max distinct strings each of which valid accepts. A missing list is
// not one: a start that names no secrets sends [].
func stringList(v any, valid func(string) bool, max int) ([]string, bool) {
	raw, ok := v.([]any)
	if !ok || len(raw) > max {
		return nil, false
	}
	seen := map[string]bool{}
	out := make([]string, 0, len(raw))
	for _, item := range raw {
		s, isString := item.(string)
		if !isString || !valid(s) || seen[s] {
			return nil, false
		}
		seen[s] = true
		out = append(out, s)
	}
	return out, true
}

// decideRoomStart answers a room start: a one-shot ticket bound to the spec's digest and secret names, which the
// vault's holder spends before it hands a room its secrets, and the plugin's tool list for this trace.
//
// THIS PROCESS CANNOT READ data/workloads, so the digest, the names and the tools are what the agent
// presented, and the ticket binds exactly that. They are the first wall, not the only one: the second is the
// vault's holder, which checks them against the stored instance before it opens a secret. A compromised agent
// can ask for a ticket for a spec it invented; it cannot make the holder believe it.
//
// The caller must hold a live capability, so a room starts only inside a turn that is running.
func (s *gatewayServer) decideRoomStart(w http.ResponseWriter, call policy.ToolCall, viaCapability bool,
	key audit.Attribution, start time.Time) {
	if !viaCapability {
		s.refuse(w, http.StatusForbidden, call, policy.RuleTraceNeedsCapability,
			"a room is started by the turn that needs it, with that turn's capability", start, key)
		return
	}
	req, why := parseRoomStart(call.ToolInput)
	if why == "" && !s.rooms.register(call.TraceID, req.plugin, req.tools) {
		why = fmt.Sprintf("this run has started %d connectors already", maxRoomPlugins)
	}
	if why != "" {
		s.refuse(w, http.StatusBadRequest, call, policy.RuleMalformedRequest, why, start, key)
		return
	}
	id, err := s.tickets.MintFor(ticket.RoomStartBinding(ticket.RoomStartPath(call.TraceID, req.digest, req.names)), ticket.RoomStartTTL)
	if err != nil {
		log.Printf("openassist-gateway: could not mint a room-start ticket: %v", err)
		s.refuse(w, http.StatusInternalServerError, call, policy.RuleGatewayPanic,
			"the gateway could not mint the ticket for this room start", start, key)
		return
	}
	d := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed,
		Reason: fmt.Sprintf("connector %s may start a room from spec %s with %d secrets and %d tools",
			req.plugin, req.digest, len(req.names), len(req.tools))}
	if err := s.auditor.RecordTicketedFor(key, call, d, time.Since(start).Microseconds(), true); err != nil {
		log.Printf("openassist-gateway: audit write failed, refusing the room start: %v", err)
		s.refuse(w, http.StatusServiceUnavailable, call, policy.RuleAuditUnwritable,
			"this room start could not be recorded, and a start that leaves no record is not one this machine takes", start, key)
		return
	}
	writeJSON(w, http.StatusOK, v1.Response{Version: v1.Version, Decision: d, Ticket: id})
}

// roomTools is, per trace, the tools each started plugin's spec names. A call to an MCP tool is checked against it
// whatever the model was offered: a plugin call runs in a room, and a room is started per trace, so the call of
// a trace that started none is refused, as are a plugin it did not start and a tool the plugin's spec does not name.
type roomTools struct {
	mu      sync.Mutex
	byTrace map[string]map[string]map[string]bool // trace -> plugin -> bare tool names
	// alive says whether a trace can still make a call. A start is rare, so the sweep runs on it, not on a timer.
	alive func(trace string) bool
}

func newRoomTools(alive func(trace string) bool) *roomTools {
	return &roomTools{byTrace: map[string]map[string]map[string]bool{}, alive: alive}
}

// register records the tools a plugin's spec names for this trace, replacing an earlier list for the same
// plugin, and says false when the trace already holds the most plugins it may. It runs before the ticket is
// minted: a list with no ticket behind it only narrows what the trace may call.
func (r *roomTools) register(trace, plugin string, tools []string) bool {
	set := make(map[string]bool, len(tools))
	for _, tool := range tools {
		set[tool] = true
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	for t := range r.byTrace {
		if t != trace && !r.alive(t) {
			delete(r.byTrace, t)
		}
	}
	held := r.byTrace[trace]
	if held == nil {
		held = map[string]map[string]bool{}
		r.byTrace[trace] = held
	}
	if held[plugin] == nil && len(held) >= maxRoomPlugins {
		return false
	}
	held[plugin] = set
	return true
}

// refusal is why this trace may not call tool, or "" when it may. Only an MCP tool is refused: for a plugin this trace
// started no room for (the sentinel remembers starts in memory, so after its restart a trace starts a fresh room; a trace whose
// turn has lapsed has started none, and its list goes) and for a tool the plugin's spec does not name.
func (r *roomTools) refusal(trace, tool string) string {
	plugin, bare, isMCP := policy.SplitWireName(tool)
	if !isMCP {
		return ""
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.byTrace[trace] != nil && !r.alive(trace) {
		delete(r.byTrace, trace)
	}
	names, started := r.byTrace[trace][plugin]
	switch {
	case !started:
		return fmt.Sprintf("no room was started for connector %q in this run, so none of its tools is offered", plugin)
	case !names[bare]:
		return fmt.Sprintf("connector %q's spec does not name the tool %q; a room offers only the tools its spec names", plugin, bare)
	}
	return ""
}
