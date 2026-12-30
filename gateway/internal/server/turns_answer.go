package server

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/policy"
)

// maxAnswerBodyBytes caps what this door reads: room for MaxAnswerBytes of text with every byte escaped as \u00XX (six bytes each).
const maxAnswerBodyBytes = 512 << 10

// handleTurnsAnswer takes the strings of a plugin's answer from the turn that called the plugin (rt-42). The
// bearer is that turn's own capability, because the call runs in the agent, which holds no standing bearer; the standing
// bearer owns no session and is refused. The session is the one the capability's trace is bound to and the body names
// none, so a post cannot land anywhere its bearer does not own. It decides nothing and is not audited: what it keeps
// is hashes in memory, and the call they bear on is decided, and recorded, when it arrives.
func (s *gatewayServer) handleTurnsAnswer(w http.ResponseWriter, r *http.Request) {
	refuse := func(status int, why string) {
		writeJSON(w, status, v1.TurnAnswerResponse{Version: v1.Version, Error: why})
	}
	if r.Method != http.MethodPost {
		refuse(http.StatusMethodNotAllowed, "POST required")
		return
	}
	trace, _, _, _, viaCapability, ok, _ := s.bearerOrCapability(r)
	if !ok {
		refuse(http.StatusUnauthorized, "Authorization: Bearer <the turn's capability> required")
		return
	}
	if !viaCapability {
		refuse(http.StatusForbidden, "a connector's answer is posted under the turn's own capability; the standing bearer owns no session")
		return
	}
	if g, _ := s.capabilities.Grant(bearerToken(r), s.turnGrace); g.Kind == capability.KindPerform {
		refuse(http.StatusForbidden, "a capability that runs one parked call posts no answer: no model reads it")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxAnswerBodyBytes)
	var req v1.TurnAnswerRequest
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		var tooBig *http.MaxBytesError
		if errors.As(err, &tooBig) {
			refuse(http.StatusRequestEntityTooLarge, fmt.Sprintf("the body is over %d bytes", maxAnswerBodyBytes))
			return
		}
		// err names a field or a type, never a value of the body.
		refuse(http.StatusBadRequest, fmt.Sprintf("the body could not be read as {\"plugin\": \"...\", \"strings\": [...]} or {\"source\": \"...\", \"span\": \"...\", \"text\": \"...\"}: %v", err))
		return
	}
	if req.Source != "" || req.Span != "" || req.Text != "" {
		s.postReadText(w, trace, req, refuse)
		return
	}
	kept, err := policy.RecordPluginAnswer(trace, req.Plugin, req.Strings, req.Numbers)
	switch {
	case errors.Is(err, policy.ErrAnswerTooBig):
		refuse(http.StatusRequestEntityTooLarge, fmt.Sprintf("a post carries at most %d strings and %d bytes of text",
			policy.MaxAnswerStrings, policy.MaxAnswerBytes))
	case err != nil:
		refuse(http.StatusConflict, err.Error())
	default:
		writeJSON(w, http.StatusOK, v1.TurnAnswerResponse{Version: v1.Version, Kept: kept})
	}
}

// postReadText is the text post (docs/specs/read-leak.md, "How core tells the sentinel"): the words of a read, hashed under the session's keyed prints and dropped. The text
// is in no message here, no log line and no error: a refusal names the rule it broke and never what was posted. With no read_check in the policy
// the post is accepted and nothing is kept, so a core that posts and a sentinel that does not check agree.
func (s *gatewayServer) postReadText(w http.ResponseWriter, trace string, req v1.TurnAnswerRequest, refuse func(int, string)) {
	if len(req.Strings) > 0 || len(req.Numbers) > 0 {
		refuse(http.StatusBadRequest, "a post carries the strings of an answer or the text of a read, not both")
		return
	}
	check := s.currentPolicy().ReadCheck
	if check == nil {
		writeJSON(w, http.StatusOK, v1.TurnAnswerResponse{Version: v1.Version})
		return
	}
	added, err := policy.RecordReadText(trace, policy.ReadPost{Source: req.Source, Plugin: req.Plugin, Span: req.Span, Text: req.Text}, check.Words)
	switch {
	case errors.Is(err, policy.ErrAnswerTooBig):
		refuse(http.StatusRequestEntityTooLarge, fmt.Sprintf("a chunk of a read carries at most %d bytes of text", policy.MaxReadChunkBytes))
	case errors.Is(err, policy.ErrReadSourceUnknown), errors.Is(err, policy.ErrReadNoSpan):
		refuse(http.StatusBadRequest, err.Error())
	case err != nil:
		refuse(http.StatusConflict, err.Error())
	default:
		writeJSON(w, http.StatusOK, v1.TurnAnswerResponse{Version: v1.Version, Prints: added})
	}
}
