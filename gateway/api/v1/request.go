package v1

import "time"

// Decision is the verdict for one tool call: what the gateway answers.
type Decision struct {
	Decision string `json:"decision"` // "allow" | "deny" | "need_approval"
	Rule     string `json:"rule"`     // a stable id from rules.go
	Reason   string `json:"reason"`   // a sentence for whoever is refused

	// Mutating tags an allowed call for the record's "what changed" filter. It is set for a
	// tool on irreversible_tools, a shell command matching audited_bash_patterns (which flows
	// without a tap because it leaves this record instead), a job's
	// own outbound call, and an irreversible call allowed because pause_irreversible is off.
	// It is also set when a tap, or a run grant where one applies, lets a call through one of
	// four asks: the hold for an irreversible or unreadable call (so it can be a read the
	// gateway could not read), a write outside the run's roots,
	// and a tainted turn's write or send. A tapped fetch, search or background
	// task's web is not tagged. It carries no authority: the call is already allowed when it
	// is set.
	Mutating bool `json:"mutating,omitempty"`

	// Host and Path are what this decision was about, taken from the effects the rules were
	// given. The audit row needs them and must not scan the raw arguments for them: a denial
	// about a tool that spells its destination differently would record neither.
	Host string `json:"host,omitempty"`
	Path string `json:"path,omitempty"`
	// Parked says this pause was filed as a card for the owner's morning and the run is told to carry on without the
	// call: the sentinel wrote the call to its own ledger (docs/specs/park-resume.md), and the decision stays a
	// need_approval. Only a task's pause on a plugin tool can be parked; the caller cannot ask for it.
	Parked bool `json:"parked,omitempty"`
	// ChatClass and ChatPrefixes are what an "Allow for this chat" on this card would write (policy/classgrants.go): the mode-controlled case
	// the ask is (`workspace-write`, `unread-code`, `workspace-destroy`, `fetched-code`, `computed-target`, `command`), and the command prefixes the shell
	// parser read, offered only where a prefix grant may be (never on a destroy). Words for the card: the grant a `chat` or `chat-prefix`
	// tap writes is worked out again from the call when it is spent, so a room that rewrites these on the card's row widens nothing.
	ChatClass    string   `json:"chat_class,omitempty"`
	ChatPrefixes []string `json:"chat_prefixes,omitempty"`
	// Contained are the places an allowed shell command must really land inside the runner's workspace: the exec ticket signs them
	// (`exectoken.Claims.Contained`) and the runner checks them on its own disk. The ticket's, never the wire's.
	Contained []string `json:"-"`
	// Scope is the audit row's scope where a rule spends a tap wider than the tap's own scope says (`run` for a fetched-code card, whose
	// every yes covers the run); "" leaves it to the tap. The audit row's, never the wire's.
	Scope string `json:"-"`
	// WouldAsk is the rule an observing rule would have asked with: the audit row's, never the wire's.
	WouldAsk string `json:"-"`
	// Strict and StrictReason are what the strict shell reader (internal/shell/strict.go) made of the command line while `shell_reader` is `shadow`: `pass`, `ask` or `bounce`, and
	// the reason id with the program, never an argument. They are the audit row's, never the wire's, and decide nothing.
	Strict       string `json:"-"`
	StrictReason string `json:"-"`
	// PrivateMatch is what the private-data check observed: the audit row's, never the wire's.
	PrivateMatch *PrivateMatch `json:"-"`
	// Leaving is what a call of a tool the private-data check reads sends (a URL, a query), each private value in it masked to its first and last
	// characters (policy leavingLine), so History shows what left and not only where. The audit row's, never the wire's; "" for any other call.
	Leaving string `json:"-"`
	// CardLead is the arguments the card for this pause opens with, in order: a plugin tool's `card_requires` from its spec. The spool
	// renders them (audit.WriteHeld); it is the audit's, never the wire's, and the caller's own arguments cannot set it. The cards
	// that fall back when no spool was written (the audit row's digest, core's own rendering) do not lead.
	CardLead []string `json:"-"`
}

// PrivateMatch is the class of private data a call carried and where the check learned it, never the value. Class is a shape
// (`ssn`, `card`, `iban`, `passport`, `labelled`, `credential`) or a mark (`name`, `email`, `phrase`, `digits`, `id`); Source
// is `shape` or the note a mark came from; Would is need_approval, or deny for a credential.
type PrivateMatch struct {
	Class  string `json:"class"`
	Source string `json:"source"`
	Would  string `json:"would"`
	// Masked is a shape's value with all but its last digits hidden ("•••-••-6789"); a mark has none.
	Masked string `json:"masked,omitempty"`
}

const (
	DecisionAllow        = "allow"
	DecisionDeny         = "deny"
	DecisionNeedApproval = "need_approval"
)

// Request is one tool invocation a caller is about to make, as submitted to /authorize
// and /execute. Inside the decision engine it is aliased as `ToolCall`.
type Request struct {
	TraceID   string         `json:"trace_id"`
	SpanID    string         `json:"span_id"`
	Ns        string         `json:"ns"`
	Tool      string         `json:"tool"`
	ToolInput map[string]any `json:"tool_input"`
	ToolUseID string         `json:"tool_use_id"`
	SessionID string         `json:"session_id"`

	// Cwd is where a shell command runs, and a relative write target is resolved against it.
	// A relative target with no Cwd is reported as one the classifier cannot name, never as a
	// write of nothing.
	Cwd string `json:"cwd"`

	// RunnerBoot binds a call's exec ticket to the process that will verify it; required to mint one at all. For a shell
	// call it is the runner's boot id, for a plugin call the room's (the broker's boot plus the room id).
	RunnerBoot string `json:"runner_boot,omitempty"`

	// Brains is the set this run was granted. Empty means "just Ns", so a caller that
	// forgets the field gets a run that is over-contained rather than under-checked.
	//
	// It widens the roots the containment rule accepts and nothing else. There is one allow
	// list and one egress allowlist for the machine, so a run that crosses into another
	// brain has nothing to inherit from it.
	//
	// Names, never paths, and each is re-derived into a root here rather than taken from the
	// request: a set that could name a directory would make the request the authorization.
	Brains []string `json:"brains,omitempty"`

	// The one-shot spend of a tap that already happened. A resumed run re-attempts a call a
	// human approved, and these carry that decision to the one component that can check it
	// against what was shown: the gateway recomputes the fingerprint itself, so a resumed turn
	// emitting a different command than the one on the card does not match and falls through
	// to a fresh need_approval.
	//
	// Not a credential and not a grant. It authorises one execution of one payload, is
	// burned on use, and the burn is persisted (approvals.go).
	ApprovedTool   string `json:"approved_tool,omitempty"`
	ApprovedDigest string `json:"approved_digest,omitempty"`
	ApprovalID     string `json:"approval_id,omitempty"`

	// ApprovedSHA256 fingerprints the arguments, where ApprovedDigest renders them for a
	// person. The rendering is lossy by design (whitespace flattened, secrets replaced, the
	// tail cut), so comparing it asks whether the call looks like the approved one. This asks
	// whether it is.
	//
	// Required to spend a tap, and still not what binds: `acceptTap` recomputes the
	// fingerprint from the call itself, refuses when this disagrees, and verifies the tag over
	// the one it computed. A call without it is asked again.
	ApprovedSHA256 string `json:"approved_sha256,omitempty"`

	// ApprovalDecidedAt and ApprovalMAC make the approval fields above a proof rather than an
	// assertion. Those are recomputable by whoever is calling: the id is core's rowid and the
	// fingerprint is derived from the caller's own arguments, so a caller holding the bearer
	// mints both. A hold alone is no proof either: one is written whenever this gateway
	// answers need_approval, so asking once and then claiming the approval would pass it, and
	// /execute's hold check is therefore not what binds.
	//
	// The tag is an HMAC over a version, the approval id, this call's trace and span, the
	// tool, the word `approved`, when it was decided, and the fingerprint of the arguments the
	// gateway recomputes from this call, keyed by a secret the room does not hold. It is
	// checked whenever the gateway holds OPENASSIST_APPROVAL_KEY. See decisionmac.go, and
	// core/security/decision_mac, which computes the same string.
	ApprovalDecidedAt string `json:"approval_decided_at,omitempty"`
	ApprovalMAC       string `json:"approval_mac,omitempty"`
	// ApprovalScope is `run` when the owner tapped "Allow for this task": the same call, or
	// a fetch to the same host, may repeat for the rest of this trace without another tap.
	// Empty means once. It is inside the tag, so a room cannot turn a one-shot into a run.
	ApprovalScope string `json:"approval_scope,omitempty"`

	// DeclaredTools is the run narrowing itself, and it can only ever narrow: a run may need
	// less than the machine's ceiling, and that reason belongs to the caller, not to the
	// folder its notes land in.
	//
	// Enforced as an intersection with the global list, never a union, which is why it is
	// safe to accept from the request at all: the worst a lying caller achieves is refusing
	// itself a tool.
	//
	// Nil and empty differ, and the difference is load-bearing:
	//
	//	omitted / nil  -> no narrowing; the global list is the whole answer
	//	[]             -> nothing is allowed
	//	["a","b"]      -> only these
	//
	// This defaults the opposite way to Brains, and the asymmetry is not an inconsistency: a
	// caller that forgets either field gains nothing, because Brains widens roots and this
	// narrows tools.
	DeclaredTools []string `json:"declared_tools,omitempty"`

	// InfluencedBy names what was in the model's context when it produced this call, in
	// the memory provider's own reference spelling: `<ns>/<path>` for a note,
	// `<ns>/session:<id>#<message>` for a past conversation on the shipped provider, and
	// whatever another provider makes of it.
	//
	// No rule reads it, on purpose. A tool call's provenance is the question a
	// prompt-injection rule would have to ask: a command the model wrote after reading a
	// stranger's page is a different act from the same command written after reading the
	// owner's note, and the bytes on the wire are identical. The field is carried although
	// unread because adding one to an old contract is a migration, and an unread field costs
	// one key in a JSON body.
	//
	// Opaque to this gateway: it is not a path, it is not resolved, and nothing here reads a
	// file from it, which keeps it from becoming a second, weaker way of naming a
	// destination. `Brains` is the authorization; this is the account.
	//
	// It does not list the urls a turn read, so its absence does not mean nothing was fetched.
	InfluencedBy []string `json:"influenced_by,omitempty"`

	// Unattended says there is nobody to ask. A pause becomes a refusal, with the same rule id
	// and the same sentence plus why it was not put to anyone.
	//
	// The run is what survives, not the action. A pause closes a scheduled occurrence as
	// `needs_approval` and discards every later step; a refusal costs the same action and
	// keeps the rest of the run.
	//
	// It can only ever tighten, which is what makes it safe to take from the request at all.
	// It is read in exactly one place, after the chain has decided, and it turns a
	// `need_approval` into a `deny`. It cannot reach an allow and it cannot reach a deny, so
	// the worst a lying caller achieves is refusing itself. Same one-direction argument as
	// DeclaredTools.
	//
	// False is the attended side: a caller that forgets the field gets the pause, never a
	// silent refusal.
	Unattended bool `json:"unattended,omitempty"`

	// TimeoutS is how long the caller is prepared to wait, in seconds. Absent means
	// DefaultTimeout. Budget turns it into the deadline of a fetch or search this gateway
	// performs and the validity window of a shell command's exec ticket. It can only ever
	// lower the ceiling (see Budget), so a request cannot buy itself more time than this
	// machine allows.
	TimeoutS float64 `json:"timeout_s,omitempty"`

	// ParentTraceID, ParentSpanID and Depth say this call belongs to a background task: the
	// run that started it, the `spawn` call it was started by, and how far below the
	// conversation it sits. Absent is a run nobody started, at depth 0, so an older caller's
	// bytes are unchanged.
	//
	// A call presenting a capability must carry the trace and parents that capability was
	// minted under (403 otherwise), and its Depth is overwritten from the capability. Under
	// the standing bearer they are the caller's own word, and two rules read them.
	// `spawn-nested` refuses a `spawn` from a call that names a parent or a depth, which can
	// only ever tighten: a caller that lies upward refuses itself. `subagent-web-granted`
	// admits a search or a plain read under the grant the owner tapped on the spawn, keyed by
	// these two ids. That grant is only ever minted by this gateway, on a tap, so naming a
	// key buys nothing that was not tapped.
	ParentTraceID string `json:"parent_trace_id,omitempty"`
	ParentSpanID  string `json:"parent_span_id,omitempty"`
	Depth         int    `json:"depth,omitempty"`

	// Principal and Scope are who the presented capability was minted for ("job:verify-chain")
	// and the scope it holds. /authorize sets them from the capability store before any rule
	// runs. They are `json:"-"` so a caller can never state them: a standing bearer or a
	// terminal arrives with both empty. They stay empty on /execute, so the job grants that
	// read them refuse there.
	Principal string `json:"-"`
	Scope     string `json:"-"`
	// THERE IS NO MODE FIELD, on purpose. The chat's permission mode (Manual, Accept edits, Plan, Auto) widens what passes without a card,
	// so it is bound to the trace at /turns/begin, behind this gateway's own bearer (TurnBeginRequest.Mode, policy/modes.go), and a body
	// here that names one is a key nobody reads.

	// Kind is the confinement of the presented capability, stamped from it like Principal: "perform" for the capability that runs one parked
	// call, empty for every other. A call under a perform capability never parks (policy/parks.go).
	Kind string `json:"-"`
}

// DefaultTimeout is how long a call gets when the caller names no budget, and the ceiling on
// one that does.
//
// It is declared in the contract because it is the number a caller has to know to set a sane
// deadline of its own, and because `Budget` below is the one place that clamps.
const DefaultTimeout = 30 * time.Second

// Budget is how long this call may take: the caller's, clamped to [1s, DefaultTimeout].
//
// It is clamped in the contract so both sides compute the same number from the same bytes. A
// caller that asks for an hour gets the machine's ceiling; one that asks for nothing gets
// the default; one that asks for zero or less is asking for the default rather than for no
// time at all, because a zero-length command is not a thing anybody means.
func (r Request) Budget() time.Duration {
	if r.TimeoutS <= 0 {
		return DefaultTimeout
	}
	d := time.Duration(r.TimeoutS * float64(time.Second))
	if d < time.Second {
		return time.Second
	}
	if d > DefaultTimeout {
		return DefaultTimeout
	}
	return d
}

// Version is the contract this build speaks, carried by every response type. A caller that
// sends nothing is speaking v0, this shape without the fields added since. Every field
// through v6 is additive and omitted when empty, so an older caller sends none of them,
// reads none of them, and gets the bytes it got before (`git log -S 'const Version'
// gateway/api/v1/request.go` finds each one's own reason). v7 breaks that: /turns/child
// requires parent_span_id, so a body that omits it answers 400, not a silent gap. It is the
// one field on this contract that is not purely additive; /turns/begin's own parent_span_id
// and depth stay additive.
const Version = 7

// NotRun says why an allowed call did not run. Empty whenever `Ran` is true.
//
// It is a closed enum rather than a sentence, because its states want different things from
// the caller and a prose note gives them all one answer: rendered as `Refused: <reason>`, it
// would tell a caller its command was refused when nothing had refused it.
//
// The decision stays an allow and the answer stays 200: none of these is a refusal, and a
// gateway that blocked until the first copy finished would be one a slow command takes down.
type NotRun string

const (
	// AlreadyRan: this exact call completed earlier. Its output went to whoever asked
	// first. Do not retry — retrying gets this same answer.
	AlreadyRan NotRun = "already_ran"
	// InFlight: an identical call is running right now. A second copy was not started.
	InFlight NotRun = "in_flight"
	// OutcomeUnknown: an identical call was in flight when a previous gateway stopped, so
	// whether it ran cannot be recovered. It is not repeated by accident; ask again
	// deliberately if it must happen.
	OutcomeUnknown NotRun = "outcome_unknown"
	// DispatchFailed: the gateway meant to run it and could not — an unwritable ledger, or
	// the fetch or search itself failing to reach its target. Nothing ran.
	DispatchFailed NotRun = "dispatch_failed"
	// NotPerformedHere: the call was allowed and is not something this gateway performs. No
	// ledger key was burned, nothing forked, and no execution was recorded. Perform it
	// wherever it belongs.
	NotPerformedHere NotRun = "not_performed_here"
)

// AllNotRun is every reason an allowed call is not run.
func AllNotRun() []NotRun {
	return []NotRun{AlreadyRan, InFlight, OutcomeUnknown, DispatchFailed, NotPerformedHere}
}

// The enumerations exist so `schema_test.go` can hold each enum in `schema.json` equal to
// the Go constants, in both directions.
func AllKinds() []Kind            { return []Kind{KindNone, KindFsRead, KindFsWrite, KindNet, KindExec} }
func AllCertainties() []Certainty { return []Certainty{Exact, Unknown} }
func AllBases() []Base            { return []Base{BaseAbsolute, BaseBrain, BaseCwd} }
func AllModes() []Mode            { return []Mode{ModeNone, ModeCreate, ModeOverwrite, ModeDelete, ModeMove} }
func AllDecisions() []string      { return []string{DecisionAllow, DecisionDeny, DecisionNeedApproval} }

// AllSearchOutcomes is every value `Response.Outcome` can carry: the broker's own
// classification of a search's answer (`broker.Outcome*`, `internal/broker/search.go`). Two
// tests hold it: `schema_test.go` holds `schema.json`'s `outcome` enum equal to this list,
// and `internal/broker/outcome_test.go` holds every `broker.Outcome*` constant, read from the
// broker's own source, to it and it to them, so the contract, the wire and the counter
// cannot drift apart.
func AllSearchOutcomes() []string { return []string{"ok", "anomaly", "refused", "empty"} }

// Response is what the gateway answers, on every endpoint that decides.
//
// The decision is at the top level, not nested, so a caller that only wants the verdict
// reads its fields and stops. One type serves every endpoint, so a caller need not know
// which one it asked to parse the answer. Every half is omitted when empty.
type Response struct {
	Decision

	// Version is the contract these bytes are written to. Present on every answer so a
	// caller can tell a gateway that predates a field from one that left it empty.
	Version int `json:"version"`

	// Effects are what this gateway understood the call to do, in the terms the rules were
	// actually given. A caller rendering an approval card from the raw arguments is rendering
	// its own reading, and the two can differ.
	Effects []Effect `json:"effects,omitempty"`

	// Ticket is a one-shot permission for a call this gateway decides and does not perform: a room start's.
	// Empty on every refusal and on every call it performs itself or leaves to the caller.
	Ticket string `json:"ticket,omitempty"`

	// ExecTicket is the signed permission the runner requires before a shell command it is
	// handed may run at all, or the room broker requires before it runs a plugin call. It is
	// distinct from Ticket above, which is a room start's: that one is redeemed by the process
	// holding the room's secrets, this one is verified by a process holding none, with the sentinel's
	// public key instead. Set only on an allow whose call is a shell command or a plugin call
	// in a room its trace started (`gateway/internal/exectoken`, whose Kind says which);
	// empty everywhere else, including on a build with no signing key configured, which fails
	// closed because the runner refuses to run anything it was handed no ticket for.
	ExecTicket string `json:"exec_ticket,omitempty"`

	// Ran is false for every decision that is not an allow, and for an allow whose dispatch
	// was refused. A caller must not read an empty Stdout as a command that produced
	// nothing: NotRun and Note say which it was.
	Ran      bool   `json:"ran,omitempty"`
	ExitCode int    `json:"exit_code,omitempty"`
	Stdout   string `json:"stdout,omitempty"`
	Stderr   string `json:"stderr,omitempty"`
	// Dropped counts bytes past the cap. Non-zero means the output above is a prefix.
	Dropped  int  `json:"output_dropped,omitempty"`
	TimedOut bool `json:"timed_out,omitempty"`
	// NotRun says why an allow did not run. Empty when it did.
	NotRun NotRun `json:"not_run,omitempty"`

	// HoldID names the pause this gateway recorded on a `need_approval`: the span the
	// question was asked under, which lets the caller refer to the pause.
	HoldID string `json:"hold_id,omitempty"`

	// What a fetch came back with, when this gateway performed one. It is kept apart from
	// `stdout` so a caller need not know which arm ran to read the answer, and a body is
	// never taken for a command's output.
	Status      int    `json:"status,omitempty"`
	ContentType string `json:"content_type,omitempty"`
	// FinalURL is where the bytes came from, which is not the url that was asked for when a
	// redirect was followed. Every hop was decided; this says which one answered.
	FinalURL string `json:"final_url,omitempty"`
	Body     string `json:"body,omitempty"`
	// Note explains an allow that did not run, which is the state a caller is most likely
	// to misread as success with no output. It also carries what a command that did run
	// left behind, such as a background process that outlived it: not a failure, and not
	// something the caller should discover from a timestamp.
	Note string `json:"note,omitempty"`
	// Outcome classifies a search's answer, one of AllSearchOutcomes: the same value its
	// `broker-searched` audit row counts, so a caller branches on the value rather than on
	// Note's prose. Empty on every answer that is not a performed search.
	Outcome string `json:"outcome,omitempty"`

	// Posture is which kinds of untrusted read this call's run and its session have live in the
	// sentinel's taint store, once this call's own read is recorded. Present on every answer the rules
	// decided: core's memory rule reads it, and a caller that sees none cannot tell a clean session
	// from a sentinel that predates the field.
	Posture *Posture `json:"posture,omitempty"`
}

// Posture is the memory-and-internet label on a Response and a TurnBeginResponse. Each flag is true
// once the run has read that kind of content and stays true for as long as its taint entry is live,
// or for the session's life: the session's flags have no TTL and clear on Start clean.
type Posture struct {
	// Memory: the run opened or searched the owner's memory folder (memory_read, memory_search).
	Memory bool `json:"memory"`
	// Internet: the run read anything else the taint rule counts — a fetched page, a search, an
	// MCP tool, a shell, a skill from outside.
	Internet bool `json:"internet"`
	// Derived: this call is a memory write whose own words carry five words of a read or a replayed row the owner did not type, and the owner chose
	// `outside_spans.memory_write: label`. The door stamps its claim `tainted-derived` whatever the run's reads say, so it is never `own`. Never set on any other call, and a caller that
	// does not know the field reads the answer as before.
	Derived bool `json:"derived,omitempty"`
	// Private: the chat holds the private posture (its notes, a shell or a plugin read since Start clean, or a ledger nobody can trust).
	// Core's page reader keeps a page and the model's question about it on this machine under it: no cloud model reads them instead.
	Private bool `json:"private"`
}

// The routes that answer something other than a decision.
type (
	// RedeemRequest presents a call for the ticket that authorises it.
	//
	// The call is sent again rather than trusted from the ticket, which is the mechanism: the
	// far side names what it is about to do and the gateway says whether that is what was
	// decided. A ticket carrying the call would be one its holder could read and act on
	// without asking.
	RedeemRequest struct {
		Ticket string `json:"ticket"`
		Slug   string `json:"slug"`
		Method string `json:"method"`
		Path   string `json:"path"`
		// BodySHA256 is ticket.BodySHA256 of the body the far side is about to send; "" for a read.
		BodySHA256 string `json:"body_sha256,omitempty"`
	}

	// RedeemResponse says whether the ticket was spent. `Error` and `Hint` are set only on a
	// refusal, and neither says which reason it was: expired, already spent, never minted, or
	// minted for a different call. A caller learns that this call is not authorised and
	// nothing about which tickets exist.
	RedeemResponse struct {
		Version int    `json:"version"`
		OK      bool   `json:"ok"`
		Error   string `json:"error,omitempty"`
		Hint    string `json:"hint,omitempty"`
	}

	// HealthResponse is what this gateway is, to a caller entitled to know.
	//
	// Two shapes share one type, and the split is deliberate: "is it running" is a liveness
	// question any supervisor may ask and `Status` alone answers it. The policy hash, the
	// brain names and whether this build executes describe the boundary, and they are set
	// only for a caller holding the bearer.
	HealthResponse struct {
		Version int    `json:"version"`
		Status  string `json:"status"`
		// Executes says whether this gateway was started with an execution ledger (-execute).
		// One without it answers questions and refuses every /execute call at
		// `broker-unavailable`, and a supervisor cannot otherwise tell the two apart: the
		// spawn adopts a running gateway only when its policy hash matches this build's and
		// Executes is set.
		Executes      bool     `json:"executes,omitempty"`
		PolicyVersion int      `json:"policy_version,omitempty"`
		PolicySHA256  string   `json:"policy_sha256,omitempty"`
		TicketsLive   int      `json:"tickets_live,omitempty"`
		Namespaces    []string `json:"namespaces,omitempty"`
		// ExecPublicKey is this gateway's own exec-ticket public key, base64: the same value
		// OPENASSIST_EXEC_PUBLIC_KEY hands the runner, so a mismatch between the two is
		// diagnosable from outside either process rather than surfacing only as every shell
		// call refused `bad_signature`. Set only for a caller holding the bearer, and empty on
		// a build with no signing key configured.
		ExecPublicKey string `json:"exec_public_key,omitempty"`
		// Plugins says, for each plugin in the store this gateway loaded, whether it is on and, when it is not, why. Set only for a
		// caller holding the bearer: the console cannot otherwise learn that a plugin it lists as installed is off here.
		Plugins []PluginHealth `json:"plugins,omitempty"`
	}

	// PluginHealth is one plugin of the plugin store as this gateway reads it: whole and on, or off with the reason, and the
	// hash of the settings file it last read, so a console that wrote a new one can see whether it has been read.
	PluginHealth struct {
		Name   string `json:"name"`
		On     bool   `json:"on"`
		Reason string `json:"reason,omitempty"`
		// Code says which kind of reason it is, in a word that stays the same when the sentence is reworded: files_not_whole,
		// spec_refused, host_not_admitted, settings_refused or reload_pending. Empty for a plugin that is on.
		Code           string `json:"code,omitempty"`
		SettingsSHA256 string `json:"settings_sha256,omitempty"`
	}

	// ProfileResponse is the box one call would run in, as the process that applies it
	// renders the box. No route of this gateway answers with it.
	//
	// It exists so there is one renderer. A screen that draws its own profile from a second
	// implementation is describing a box nobody is in the moment the two disagree, and they
	// can disagree while both are correct: the applied one is built from the grant the
	// decision was made against.
	ProfileResponse struct {
		Version int `json:"version"`
		// Profile is the text handed to the kernel. Empty when Error is set: a profile for
		// a confinement this gateway would refuse describes something that never happens.
		Profile string `json:"profile,omitempty"`
		// Applies says whether this build boxes a command at all. A profile rendered by a
		// gateway that applies none is a description of what would happen elsewhere.
		Applies bool   `json:"applies"`
		Driver  string `json:"driver,omitempty"`
		// The confinement it was derived from, so a reader can see what each line is about
		// without parsing the profile back.
		Home        string   `json:"home,omitempty"`
		DataRoot    string   `json:"data_root,omitempty"`
		BrainsRoot  string   `json:"brains_root,omitempty"`
		ScratchRoot string   `json:"scratch_root,omitempty"`
		Cwd         string   `json:"cwd,omitempty"`
		Brains      []string `json:"brains,omitempty"`
		Error       string   `json:"error,omitempty"`
	}

	// ReloadResponse is the answer to re-reading the policy from disk. On failure the
	// gateway keeps serving what it has: running with a stale policy is the one state better
	// than running with none.
	ReloadResponse struct {
		Version       int    `json:"version"`
		Status        string `json:"status,omitempty"`
		Error         string `json:"error,omitempty"`
		PolicyVersion int    `json:"policy_version,omitempty"`
	}

	// ReleaseRequest names run grants to forget, by the run key they were written under: a
	// run's own trace id, or the `sub:<parent trace>:<spawn span>` key the owner's "Allow web
	// for this task" was written under.
	//
	// It can only take away. A key names grants to delete and nothing here can write one, so
	// a caller that names the wrong run costs that run a tap and buys itself nothing.
	ReleaseRequest struct {
		Keys []string `json:"keys"`
	}

	// InheritPostureRequest is POST /posture/inherit's body: a forked conversation starts under its
	// parent's posture. From and To are session keys (`session:<id>`).
	//
	// It can only add: the posture of From is joined into To's. It copies no grant, and nothing on
	// this route can lower a posture; only /grants/release can.
	InheritPostureRequest struct {
		From string `json:"from"`
		To   string `json:"to"`
	}

	// InheritPostureResponse says whether To now holds at least From's posture. Inherited is false,
	// with an error, when the ledger could not be written: the caller must not start the fork.
	InheritPostureResponse struct {
		Version   int    `json:"version"`
		Inherited bool   `json:"inherited"`
		Error     string `json:"error,omitempty"`
	}

	// ReadPostureRequest is POST /posture/read's body: the trace whose posture the caller asks for, or a chat's Session, whose answer is `private` alone.
	ReadPostureRequest struct {
		Trace   string `json:"trace,omitempty"`
		Session string `json:"session,omitempty"`
		// Text is the words of a memory write the console is about to make for the trace: the answer's `derived` says whether the sentinel finds in them what would have been a
		// card under `outside_spans.memory_write: ask`, which `label` turns into a label the door must apply. The console asks it for a write a room made, so the room's word is never the only one.
		Text string `json:"text,omitempty"`
	}

	// ReadPostureResponse is the posture the memory rule would read for Trace right now: its own live reads
	// joined with its session's, as every /authorize answer carries it. Posture is absent only with an Error or on an ask by Session,
	// and a caller that gets none reads the session as tainted. Private answers an ask by Session: what the chat read since Start clean that keeps
	// it private, one code per kind of read (`contracts/private-sources.vectors.json`); empty when it read nothing private.
	ReadPostureResponse struct {
		Version int      `json:"version"`
		Posture *Posture `json:"posture,omitempty"`
		Private []string `json:"private,omitempty"`
		Error   string   `json:"error,omitempty"`
	}

	// ReleaseResponse says how many grants, and how many taint entries (`taint_released`, v6),
	// were forgotten — kept apart so `released` stays a count of grants alone.
	ReleaseResponse struct {
		Version       int    `json:"version"`
		Released      int    `json:"released"`
		TaintReleased int    `json:"taint_released,omitempty"`
		Error         string `json:"error,omitempty"`
	}

	// ExecOutcomeRequest is POST /exec/outcome's body: what a runner reply told the agent,
	// carried here because the runner itself holds no network to report with. Nonce is
	// empty on a refusal — the runner's own reply never returns one for a ticket it would
	// not run — and present on every attempt it verified, whatever the command then did.
	// ParentTraceID and ParentSpanID, when given, bind under a capability like /authorize's.
	ExecOutcomeRequest struct {
		TraceID       string `json:"trace_id"`
		ParentTraceID string `json:"parent_trace_id,omitempty"`
		ParentSpanID  string `json:"parent_span_id,omitempty"`
		SpanID        string `json:"span_id"`
		Nonce         string `json:"nonce,omitempty"`
		Status        string `json:"status"` // "ok" | "timeout" | "exception" | "refused"
		// Exit is a pointer, not a plain int: a refusal, a timeout or a start exception has no
		// exit code at all, and an absent field must stay absent through to the ledger rather
		// than decoding as the same zero a clean `exit 0` would. nil on everything but "ok".
		Exit       *int  `json:"exit,omitempty"`
		BytesOut   int   `json:"bytes_out,omitempty"`
		DurationMs int64 `json:"duration_ms,omitempty"`
		// Reason is the runner's own refusal code (no_ticket, bad_signature, expired,
		// fingerprint_mismatch, trace_mismatch, wrong_boot or replayed) on "refused", or the
		// exception text on "exception" — empty on "ok" and "timeout".
		Reason string `json:"reason,omitempty"`
	}

	// ExecOutcomeResponse says whether the report was written. A refusal (409, Error set) is
	// not retried: it means this nonce is unknown or was already reported, not that the
	// record failed to write.
	ExecOutcomeResponse struct {
		Version int    `json:"version"`
		OK      bool   `json:"ok"`
		Error   string `json:"error,omitempty"`
	}
)
