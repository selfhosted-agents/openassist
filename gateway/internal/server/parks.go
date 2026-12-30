package server

import (
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/policy"
)

// RUNNING ONE PARKED CALL (docs/specs/park-resume.md, "One tap, one call"). The owner's tap on a morning card mints a perform capability here: principal
// task:<name>, Kind "perform", confined to the one call's fingerprint, for two minutes. The console pushes it to the agent, which starts the
// call's room and makes the call through /authorize on the tap, and the sentinel and the broker do the rest on tickets. No model is involved:
// the capability opens no model route (/turns/check answers not ok for it), mints no child and posts no answer.

// PerformTTL is how long a perform capability lives: room start, the call and the settle, with margin (measured: a cold start of the
// largest checked plugin's room reaches MCP in a few seconds).
const PerformTTL = 120 * time.Second

// mintPerform handles a /turns/begin that names a park. The park's file decides the trace, the task and the fingerprint, and the body may
// carry nothing of its own. The mint comes before the console decides the approval ("One tap, one call"), so a refusal here leaves the card standing.
func (s *gatewayServer) mintPerform(w http.ResponseWriter, req v1.TurnBeginRequest) {
	refuse := func(status int, why string) {
		writeJSON(w, status, v1.TurnBeginResponse{Version: v1.Version, Error: why})
	}
	if req.ParentTraceID != "" || req.ParentSpanID != "" || req.Depth != 0 || req.TTLSeconds != 0 || req.Scope != "" || req.Job != "" ||
		req.Task != "" || len(req.URLs) > 0 || req.SessionID != "" || req.OwnerText != "" {
		refuse(http.StatusBadRequest, "a mint that names a park takes its trace, its task and its call from the park's file: it carries no "+
			"trace, task, job, scope, lineage, ttl, session, words or urls of its own")
		return
	}
	park, open := policy.ParkedNow(req.Park)
	if !open {
		refuse(http.StatusNotFound, "no open park has that id: it was closed, it expired, or this gateway never filed it")
		return
	}
	if req.TraceID != "" && req.TraceID != park.Trace {
		refuse(http.StatusBadRequest, "the park's trace is the park's own, and the body named another")
		return
	}
	if policy.ParkSpent(park.ID) {
		refuse(http.StatusConflict, "this park's one tap was spent")
		return
	}
	// A /turns/begin replaces a live capability, so a tap during a live run would cut that run's. The card waits. What is live decides the words: a run
	// parks more than one step, and a second card tapped within seconds of the first finds the first step's perform capability, not a run still going.
	if kind, live := s.capabilities.LiveKind(park.Trace); live {
		if kind == capability.KindPerform {
			refuse(http.StatusConflict, "another step of this run is being run: this card can be tapped when that one has finished")
		} else {
			refuse(http.StatusConflict, "the run is still going: this card can be tapped when it has finished")
		}
		return
	}
	// A task with no terms was removed; a task whose terms cannot be read, or a terms file that cannot, is still there, and the owner is not told it is gone.
	pol := s.currentPolicy()
	if _, err := pol.TaskTermsFor(park.Task); err != nil {
		if errors.Is(err, policy.ErrNoTerms) {
			err = pol.TaskTermsUnreadable()
		}
		if err == nil {
			refuse(http.StatusConflict, "this task was removed: nothing is minted for it")
		} else {
			refuse(http.StatusConflict, fmt.Sprintf("this task's terms can no longer be read (%v): nothing is minted for it", err))
		}
		return
	}
	ttl := clampTTL(PerformTTL, pol.TurnTTLMax())
	grant := capability.Grant{Principal: policy.TaskPrincipalPrefix + park.Task, Kind: capability.KindPerform, Only: park.InputSHA256}
	token, expiresMs, err := s.capabilities.BeginWith(park.Trace, "", "", 0, ttl, grant)
	if err != nil {
		refuse(http.StatusInternalServerError, "the capability for this park could not be minted: "+err.Error())
		return
	}
	writeJSON(w, http.StatusOK, v1.TurnBeginResponse{Version: v1.Version, Capability: token, ExpiresMs: expiresMs,
		Posture: postureOf(park.Trace)})
}

// refuseOutsidePerform answers 403 scope-outside when a perform capability is asked for anything but the room start of its park's plugin or
// the one call whose fingerprint it is confined to. It reads the capability's Kind, never "is Only non-empty": a perform capability that
// lost its Only matches no park and refuses everything. Other capabilities pass untouched.
func (s *gatewayServer) refuseOutsidePerform(w http.ResponseWriter, r *http.Request, call policy.ToolCall, start time.Time,
	callerKey audit.Attribution) bool {
	g, live := s.capabilities.Grant(bearerToken(r), s.turnGrace)
	if !live || g.Kind != capability.KindPerform {
		return false
	}
	why := ""
	park, open := policy.OpenParkByDigest(call.TraceID, g.Only)
	switch {
	case !open:
		why = "the park this capability runs is no longer open"
	case call.Tool == roomStartTool:
		plugin, _ := call.ToolInput["plugin"].(string)
		if server, _, isMCP := policy.SplitWireName(park.Tool); !isMCP || plugin != server {
			why = "this capability starts the room of the connector whose call it runs, and no other"
		}
	case call.Tool != park.Tool || policy.Fingerprint(call) != g.Only:
		why = "this capability runs the one parked call it was minted for, with exactly its arguments, and nothing else"
	}
	if why == "" {
		return false
	}
	s.refuse(w, http.StatusForbidden, call, policy.RuleScopeOutside, why, start, callerKey)
	return true
}

// handleParksSettle ends a perform: it revokes the park's capability at once, with no grace, takes back the tap the card made so a
// presentation already past its checks cannot spend afterwards, and answers whether the park is spent. Only then does the console decide what
// the card says. A console behind the standing bearer is the only caller (the service gate admits no one else to /parks/).
func (s *gatewayServer) handleParksSettle(w http.ResponseWriter, r *http.Request) {
	var req struct {
		ID         string `json:"id"`
		ApprovalID string `json:"approval_id"`
	}
	if !s.parksCall(w, r, &req) {
		return
	}
	park, found := policy.ParkedNow(req.ID)
	if !found {
		writeJSON(w, http.StatusNotFound, map[string]any{"version": v1.Version, "error": "no open park has that id"})
		return
	}
	s.capabilities.Revoke(park.Trace)
	spent := policy.SettlePark(req.ID, req.ApprovalID)
	writeJSON(w, http.StatusOK, map[string]any{"version": v1.Version, "spent": spent})
}

// handleParksClose closes a park: its file goes, the audit log keeps the fact, and a closed park is not filed again. The owner's routes and
// the sentinel's clock are the only things that close one.
func (s *gatewayServer) handleParksClose(w http.ResponseWriter, r *http.Request) {
	var req struct {
		ID     string `json:"id"`
		Reason string `json:"reason"`
	}
	if !s.parksCall(w, r, &req) {
		return
	}
	park, found := policy.ParkedNow(req.ID)
	if !found {
		writeJSON(w, http.StatusNotFound, map[string]any{"version": v1.Version, "error": "no open park has that id"})
		return
	}
	s.capabilities.Revoke(park.Trace)
	policy.ClosePark(req.ID)
	call := policy.ToolCall{TraceID: park.Trace, SpanID: park.Span, Ns: park.Ns, Tool: park.Tool}
	d := policy.Decision{Decision: policy.DecisionDeny, Rule: policy.RuleParkClosed,
		Reason: fmt.Sprintf("park %s was closed: %s", park.ID, closeWords(req.Reason))}
	if err := s.auditor.RecordFactFor(s.bearerAttribution(r), call, d, 0); err != nil {
		log.Printf("openassist-gateway: a closed park's audit row was not written: %v", err)
	}
	writeJSON(w, http.StatusOK, map[string]any{"version": v1.Version, "closed": true})
}

// closeWords bounds the reason a close carries into the log: the console's word, never the agent's.
func closeWords(reason string) string {
	if len(reason) > 80 {
		reason = reason[:80]
	}
	for _, r := range reason {
		if r < ' ' {
			return "no reason given"
		}
	}
	if reason == "" {
		return "no reason given"
	}
	return reason
}

// parksCall is the front of both park routes: POST, the standing bearer (no capability opens them), and a small JSON body.
func (s *gatewayServer) parksCall(w http.ResponseWriter, r *http.Request, into any) bool {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]any{"version": v1.Version, "error": "POST required"})
		return false
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, map[string]any{"version": v1.Version,
			"error": "Authorization: Bearer <the instance's api token> required"})
		return false
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	if err := json.NewDecoder(r.Body).Decode(into); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{"version": v1.Version, "error": fmt.Sprintf("the body could not be read: %v", err)})
		return false
	}
	return true
}
