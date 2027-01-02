package server

import (
	"encoding/json"
	"fmt"
	"net/http"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// handleReadPosture answers POST /posture/read {trace, text?}: the posture the memory rule reads for that
// trace right now, its own live reads joined with its session's, exactly as every /authorize answer
// carries it. The console asks it before a change to memory that the room asked for, so the room's
// own word about its session is never the only one: a room that states a clean session is ORed with
// this and cannot lower it.
//
// The standing bearer and a route the policy grants the console alone (`services.sentinel.console`);
// the agent's gate refuses it, so the room cannot ask what its own posture would say or learn what
// another trace has read. It decides nothing, writes nothing and is not audited. An unknown trace
// reads as the sentinel reads it everywhere: clean until it reads something, and a broken taint
// ledger as internet (policy.SessionPostureOf). Asked by `session` instead, it answers `private` alone: what that chat read that keeps it
// private (policy.SessionPrivateCodes), as codes the console's chip words.
func (s *gatewayServer) handleReadPosture(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.ReadPostureResponse{Version: v1.Version, Error: "POST required"})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, v1.ReadPostureResponse{Version: v1.Version,
			Error: "Authorization: Bearer <the instance's api token> required"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var asked v1.ReadPostureRequest
	if err := json.NewDecoder(r.Body).Decode(&asked); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.ReadPostureResponse{Version: v1.Version,
			Error: fmt.Sprintf("the body could not be read as {\"trace\": ...}: %v", err)})
		return
	}
	if asked.Session != "" && asked.Trace == "" {
		writeJSON(w, http.StatusOK, v1.ReadPostureResponse{Version: v1.Version, Private: policy.SessionPrivateCodes(asked.Session)})
		return
	}
	if asked.Trace == "" {
		writeJSON(w, http.StatusBadRequest, v1.ReadPostureResponse{Version: v1.Version,
			Error: "a trace or a session is required"})
		return
	}
	posture := postureOf(asked.Trace)
	// A memory write a room asked the console to make: `derived` is the sentinel's own reading of its words, so the room's word about them is never the only one.
	posture.Derived = asked.Text != "" && s.currentPolicy().DerivedWriteText(asked.Trace, asked.Text)
	writeJSON(w, http.StatusOK, v1.ReadPostureResponse{Version: v1.Version, Posture: posture})
}
