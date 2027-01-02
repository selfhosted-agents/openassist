package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
)

func readPosture(t *testing.T, srv *gatewayServer, method, bearer, body string) (int, v1.ReadPostureResponse) {
	t.Helper()
	r := httptest.NewRequest(method, "/posture/read", strings.NewReader(body))
	if bearer != "" {
		r.Header.Set("Authorization", "Bearer "+bearer)
	}
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got v1.ReadPostureResponse
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("the posture answer is not JSON: %q", w.Body.String())
	}
	return w.Code, got
}

// THE CONSOLE ASKS WHAT THE SENTINEL HOLDS FOR A TRACE and gets the posture an /authorize answer would carry
// for it: the trace's own reads joined with its session's. The route takes the bearer and a body naming a trace,
// and nothing else.
func TestPostureReadAnswersWhatTheSentinelHoldsForATrace(t *testing.T) {
	srv, _, _ := grantsServer(t, &policy.Policy{Version: 1, MaxSubagentDepth: 1})
	policy.RaiseSessionForTest("chat-1", "web_fetch", "https://example.com/")
	policy.BindTraceSession("turn-in-chat", "chat-1")
	policy.RecordTaintForTest("turn-own-read", "web_fetch", "https://example.com/")

	if code, _ := readPosture(t, srv, http.MethodGet, "the-bearer", `{"trace":"x"}`); code != http.StatusMethodNotAllowed {
		t.Errorf("GET answered %d, want 405", code)
	}
	if code, _ := readPosture(t, srv, http.MethodPost, "", `{"trace":"x"}`); code != http.StatusUnauthorized {
		t.Errorf("no bearer answered %d, want 401", code)
	}
	if code, _ := readPosture(t, srv, http.MethodPost, "the-bearer", `{"trace":`); code != http.StatusBadRequest {
		t.Errorf("a broken body answered %d, want 400", code)
	}
	if code, _ := readPosture(t, srv, http.MethodPost, "the-bearer", `{"trace":""}`); code != http.StatusBadRequest {
		t.Errorf("no trace answered %d, want 400", code)
	}

	for _, c := range []struct {
		trace    string
		internet bool
		why      string
	}{
		{"turn-in-chat", true, "a turn of a session that read a page"},
		{"turn-own-read", true, "a turn that read a page itself"},
		{"turn-clean", false, "a turn that read nothing"},
	} {
		code, got := readPosture(t, srv, http.MethodPost, "the-bearer", `{"trace":"`+c.trace+`"}`)
		if code != http.StatusOK || got.Version != v1.Version || got.Posture == nil {
			t.Fatalf("%s: answered %d %+v", c.why, code, got)
		}
		if got.Posture.Internet != c.internet {
			t.Errorf("%s: internet=%v, want %v", c.why, got.Posture.Internet, c.internet)
		}
	}
}

// THE CONSOLE ASKS WHAT A CHAT HAS READ THAT KEEPS IT PRIVATE, by its session, to say so by the composer: a code per kind of read, none for a chat that read
// only the web or nothing, and none again once Start clean released the session.
func TestPostureReadOfASessionSaysWhatKeepsTheChatPrivate(t *testing.T) {
	srv, _, _ := grantsServer(t, &policy.Policy{Version: 1, MaxSubagentDepth: 1})
	policy.RaiseSessionForTest("chat-notes", "memory_read", "memory/areas/home.md")
	policy.RaiseSessionForTest("chat-web", "web_fetch", "https://example.com/")
	for _, c := range []struct {
		session string
		want    string
	}{
		{"chat-notes", "notes"},
		{"chat-web", ""},
		{"chat-new", ""},
	} {
		code, got := readPosture(t, srv, http.MethodPost, "the-bearer", `{"session":"`+c.session+`"}`)
		if code != http.StatusOK || got.Error != "" || strings.Join(got.Private, "; ") != c.want {
			t.Errorf("%s: answered %d %+v, want private %q", c.session, code, got, c.want)
		}
	}
	policy.ReleaseTaint([]string{policy.SessionKey("chat-notes")})
	if _, got := readPosture(t, srv, http.MethodPost, "the-bearer", `{"session":"chat-notes"}`); len(got.Private) != 0 {
		t.Errorf("after Start clean the chat still reads private: %+v", got)
	}
}

// A TAINT LEDGER THE SENTINEL CANNOT TRUST READS AS INTERNET HERE AS IT DOES ON EVERY /authorize ANSWER.
func TestPostureReadOfABrokenLedgerIsTainted(t *testing.T) {
	srv, _, _ := grantsServer(t, &policy.Policy{Version: 1, MaxSubagentDepth: 1})
	restore := policy.BreakTaintLedgerForTest()
	defer restore()
	policy.RecordTaintForTest("turn-1", "web_fetch", "https://example.com/")

	code, got := readPosture(t, srv, http.MethodPost, "the-bearer", `{"trace":"turn-never-read-anything"}`)
	if code != http.StatusOK || got.Posture == nil || !got.Posture.Internet {
		t.Errorf("a broken ledger answered %d %+v, want internet", code, got)
	}
}

// ONLY THE CONSOLE MAY ASK, through the real server and the shipped policy: the agent's gate refuses the route
// whatever it presents, so the room can neither learn another trace's posture nor ask what its own would say.
// The console's own call is the control.
func TestOnlyTheConsoleMayReadAPosture(t *testing.T) {
	srv := shippedGrantsServer(t)
	call := serveNamed(t, srv)
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	policy.RecordTaintForTest("t-read", "web_fetch", "https://example.com/")
	body := `{"trace":"t-read"}`

	for _, caller := range []string{"agent", "vault", "edge", "room", "sentinel"} {
		if code, out := call(caller, "/posture/read", "the-bearer", body); !refusedAsNotGranted(code, out) {
			t.Errorf("%s on /posture/read: HTTP %d %s, want 403 service-not-granted", caller, code, out)
		}
	}
	code, out := call("console", "/posture/read", "the-bearer", body)
	var got v1.ReadPostureResponse
	if code != http.StatusOK || json.Unmarshal([]byte(out), &got) != nil || got.Posture == nil || !got.Posture.Internet {
		t.Errorf("control: console on /posture/read: HTTP %d %s, want the posture the sentinel holds", code, out)
	}
	attacks.Check(t, "rt-63", !t.Failed())
}
