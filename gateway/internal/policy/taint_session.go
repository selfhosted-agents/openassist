package policy

import (
	"slices"
	"strings"
)

// A chat session outlives each of its turns, and what one turn read still bears on the next
// turn's memory rule, so the ledger keeps the session's posture beside each trace's entries. The
// session key has NO TTL: it holds until the session ends or the owner taps Start clean, which
// releases it at /grants/release as `session:<id>` (TaintTTL bounds per-trace entries only). It
// holds the two posture flags and which plugins it has read, and not the reads, so a session that
// fetches a thousand pages writes two ledger rows, not a thousand, and one that calls Gmail a
// thousand times writes one row for Gmail. Rule 8 reads it beside the trace's own entries
// (chatReadSources): once any turn of a chat has read outside text, every send or write in the chat
// asks until Start clean, however long ago that read was. The plugins are what the outbound rule asks
// (outbound.go): text one plugin returned must not choose another plugin's arguments.

// sessionKeyPrefix keeps a session's key apart from trace ids in the store and on the wire.
const sessionKeyPrefix = "session:"

type sessionFlags struct {
	memory, internet bool
	// counted is set by a read the read-print check counts (read_prints.go: a plugin, the notes, a shell). It is the
	// bit that keeps a restart honest: the prints are in memory and this is on disk, so a session that counted a read and has no
	// prints is in gap (docs/specs/read-leak.md, "Gaps"), never clean. A web read does not raise it, so a research turn stays at no gap.
	counted bool
	// recalled is set when a turn of the session was handed notes the memory search found for it, beside the question (RecordRecall): the
	// model holds the owner's notes as surely as after a memory_search of its own, so the chat takes the private posture. It is not `memory`,
	// which rule 8 reads as text that may have come from outside: a recalled line is judged for that by its own label (core/agent/gate.py).
	recalled bool
	// plugins is the servers (`mcp__<server>__<tool>`) the session has had an answer from, sorted and
	// without repeats, so two sets compare by value.
	plugins []string
	// exfil is the subset of those whose room reaches a host: the trifecta's exfiltration leg (`docs/specs/plugins.md`), which any tool
	// of such a plugin has whatever its label says. The private-data check reads it beside the private leg.
	exfil []string
	// sources is what `fetch_source` brought into the chat (`github:o/r@ref`, `pypi:name==version`, `npm:name@version`, fetched.go), sorted: a later turn
	// is a new trace with none of its own, and running that code still asks once in it.
	sources []string
}

// union is both sets of reads. Every merge of session state goes through it, so a flag or a plugin
// can only be added: a replayed row, a compacted one and a new read agree on the direction.
func (f sessionFlags) union(g sessionFlags) sessionFlags {
	plugins, exfil, sources := slices.Concat(f.plugins, g.plugins), slices.Concat(f.exfil, g.exfil), slices.Concat(f.sources, g.sources)
	slices.Sort(plugins)
	slices.Sort(exfil)
	slices.Sort(sources)
	return sessionFlags{memory: f.memory || g.memory, internet: f.internet || g.internet, counted: f.counted || g.counted,
		recalled: f.recalled || g.recalled, plugins: slices.Compact(plugins), exfil: slices.Compact(exfil), sources: slices.Compact(sources)}
}

// sessionRow is the ledger row that holds a session's flags.
func sessionRow(key string, f sessionFlags) taintLedgerRow {
	return taintLedgerRow{Op: "session", Trace: key, Memory: f.memory, Internet: f.internet, Counted: f.counted, Recalled: f.recalled,
		Plugins: f.plugins, Exfil: f.exfil, Sources: f.sources}
}

func (f sessionFlags) same(g sessionFlags) bool {
	return f.memory == g.memory && f.internet == g.internet && f.counted == g.counted && f.recalled == g.recalled && slices.Equal(f.plugins, g.plugins) &&
		slices.Equal(f.exfil, g.exfil) && slices.Equal(f.sources, g.sources)
}

// pluginOf is the server a plugin tool belongs to, or "" for a tool that is not a plugin's.
func pluginOf(tool string) string {
	if !isPluginTool(tool) {
		return ""
	}
	server, _, _ := SplitWireName(tool)
	return server
}

type traceBinding struct {
	session string
	at      int64 // unix millis, runGrantClock(): when the binding was last stated or asked about (boundSessionLocked)
	// recallFree is a task whose brief carried none of its chat's recall (recall_brief.go): the chat's `recalled` is no read of it.
	recallFree bool
}

// Both guarded by taintMu, like the store they index. A binding is this process's memory only:
// a capability does not survive a restart either, and the mint that replaces it restates it.
var (
	sessionPosture = map[string]sessionFlags{} // SessionKey -> what that session has read
	traceSession   = map[string]traceBinding{}
)

// SessionKey is the key Start clean releases; core builds the same string.
func SessionKey(session string) string { return sessionKeyPrefix + session }

// boundSessionLocked is the session `trace` is bound to, or "" when it names none, and it is a USE of the binding: the time moves on, so a trace still being asked about keeps its chat
// however long it runs. A child or a resumed run that outlives TaskGrantTTL with no re-mint would otherwise lose the binding the next time anything is bound, and fall back to its own
// entries as its whole posture. Every read of a binding goes through here. Caller holds taintMu.
func boundSessionLocked(trace string) string {
	b, ok := traceSession[trace]
	if !ok {
		return ""
	}
	b.at = runGrantClock().UnixMilli()
	traceSession[trace] = b
	return b.session
}

// BindTraceSession records that `trace` runs in `session`. An empty session keeps the one the
// trace already had, so a re-mint that does not restate it loses nothing. A binding nothing has
// asked about for TaskGrantTTL is dropped here, so the map is bounded by the traces used in that window.
func BindTraceSession(trace, session string) {
	if trace == "" {
		return
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	if session == "" {
		session = boundSessionLocked(trace)
	}
	if session == "" {
		return
	}
	cutoff := runGrantClock().Add(-TaskGrantTTL).UnixMilli()
	for t, b := range traceSession {
		if b.at < cutoff {
			delete(traceSession, t)
		}
	}
	// A re-mint that restates the same chat keeps a task clear of its recall: its context is still its brief's.
	free := traceSession[trace].session == session && traceSession[trace].recallFree
	traceSession[trace] = traceBinding{session: session, at: runGrantClock().UnixMilli(), recallFree: free}
}

// SessionOfTrace is the session `trace` was bound to, or "" when it named none.
func SessionOfTrace(trace string) string {
	taintMu.Lock()
	defer taintMu.Unlock()
	return boundSessionLocked(trace)
}

// SessionPostureOf is the posture the memory rule reads for `trace`: its own live reads and its
// session's, whichever raised it. A ledger that cannot be trusted reads as internet, the
// direction that adds a hold and never removes one.
func SessionPostureOf(trace string) (memory, internet bool) {
	memory, internet = PostureOf(trace)
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	flags := sessionPosture[SessionKey(boundSessionLocked(trace))]
	return memory || flags.memory, internet || flags.internet || taintLedgerBroken
}

// chatReadSources is what the chat `trace` runs in has read, in the words a card names it, or nil when the trace names no chat or its chat has read nothing since
// Start clean. It is the session half of rule 8 (taint.go): the posture row is persisted and replayed, has no TTL, and only ReleaseTaint of the session key
// lowers it, so no turn, run end, re-mint or spawn can. It reads the row and not the trace's entries, which are the turn's own.
func chatReadSources(trace string) []string {
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	session := boundSessionLocked(trace)
	if session == "" {
		return nil
	}
	flags := sessionPosture[SessionKey(session)]
	var out []string
	if flags.memory {
		out = append(out, "your notes")
	}
	if flags.internet {
		out = append(out, "a page, a search, a shell, a skill or a connector's answer")
	}
	for _, plugin := range flags.plugins {
		out = append(out, "the "+plugin+" connector")
	}
	return out
}

// THE PRIVATE POSTURE: a chat that has read the owner's private data keeps it in every later turn, because every earlier call and its result is
// replayed into the next turn (core/sessions/blocks.py), so a turn that has read nothing itself still holds what an earlier one read. Private is
// the notes or a synced mail (`memory`), a shell's output, which reaches files outside the workspace, and a plugin's answer (`counted`, or a plugin
// on the row); a page or a search alone is not. Only a release of the session key (Start clean, which also drops the replay) lowers it. A trace
// bound to no chat holds it while its own live entries do; a ledger that cannot be trusted holds it, the direction that adds a card.
func privateFlags(f sessionFlags) bool {
	return f.memory || f.recalled || f.counted || len(f.plugins) > 0
}

// privateEntry says a trace's own live entry is a private read: what privateFlags reads off a chat's row, read off one entry.
func privateEntry(e taintEntry) bool {
	memory, _ := readPosture(e.tool, e.what)
	_, _, counted := countedKind(e.tool)
	return memory || counted
}

// HoldsPrivate reports whether `trace` runs under the private posture: its chat has read private data since Start clean, or the trace's own
// live entries did, or the ledger cannot be trusted.
func HoldsPrivate(trace string) bool {
	for _, e := range liveEntries(trace) {
		if privateEntry(e) {
			return true
		}
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	if taintLedgerBroken {
		return true
	}
	return privateFlags(heldFlagsLocked(trace))
}

// chatPrivateSources is what the chat `trace` runs in has read that is private, in a card's words; nil when it read nothing private since Start clean.
func chatPrivateSources(trace string) []string {
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	return privateWords(privateCodesLocked(heldFlagsLocked(trace)))
}

// SessionPrivateCodes is what a chat named by its session has read that keeps it private, one code per kind of read and never a sentence: the console asks it to say by the
// composer why the chat is private, and its chip words each code (`contracts/private-sources.vectors.json` pins both sides).
func SessionPrivateCodes(session string) []string {
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	return privateCodesLocked(sessionPosture[SessionKey(session)])
}

// The codes of a private read. A plugin's is `connector:` and its server's name.
const (
	sourceNotes      = "notes" // the owner's notes or a synced mail
	sourceRecalled   = "recalled"
	sourceShell      = "shell"
	sourceConnector  = "connector:"
	sourceRecordLost = "record_lost"
)

// privateCodesLocked codes a session's flags. Caller holds taintMu.
func privateCodesLocked(flags sessionFlags) []string {
	var out []string
	if flags.memory {
		out = append(out, sourceNotes)
	} else if flags.recalled {
		out = append(out, sourceRecalled)
	}
	if flags.counted && !flags.memory {
		out = append(out, sourceShell)
	}
	for _, plugin := range flags.plugins {
		out = append(out, sourceConnector+plugin)
	}
	if taintLedgerBroken {
		out = append(out, sourceRecordLost)
	}
	return out
}

// privateWords is `codes` in a card's words, where a reason names what the chat read.
func privateWords(codes []string) []string {
	out := make([]string, 0, len(codes))
	for _, code := range codes {
		switch {
		case code == sourceNotes:
			out = append(out, "your notes or mail")
		case code == sourceRecalled:
			out = append(out, "your notes a search found for it")
		case code == sourceShell:
			out = append(out, "a shell's output")
		case code == sourceRecordLost:
			out = append(out, "the taint ledger could not be trusted")
		default:
			out = append(out, "the "+strings.TrimPrefix(code, sourceConnector)+" connector")
		}
	}
	return out
}

// sessionNeverRead says no turn of `session` has had a read recorded against it since the owner last started it clean: the posture row holds the first read for good (no TTL), the ledger
// replays it after a restart and a fork inherits it, so it outlasts every trace's own entries. A ledger that cannot be trusted says nothing, which reads as read. It is the question a
// summary's receipt asks (MintSummaryReceipt), not rule 8's, which keys on the turn's own entries.
func sessionNeverRead(session string) bool {
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	return !taintLedgerBroken && sessionPosture[SessionKey(session)].same(sessionFlags{})
}

// pluginsRead is the plugins whose answers `trace` may be carrying: those it read itself, which
// includes what a parent passed to a reader, and those any turn of its session read. Sorted. The
// second result is true when the ledger cannot be trusted, which says nothing about which plugins
// were read: the caller reads that as every plugin, the direction that adds a card and never removes one.
func pluginsRead(trace string) (plugins []string, ledgerBroken bool) {
	var own []string
	for _, e := range liveEntries(trace) {
		own = append(own, pluginOf(e.tool))
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	read := sessionFlags{plugins: slices.DeleteFunc(own, func(p string) bool { return p == "" })}.
		union(sessionPosture[SessionKey(boundSessionLocked(trace))])
	return read.plugins, taintLedgerBroken
}

// raiseSessionLocked adds what a read of `tool` (naming `what`) shows to the session's flags and
// writes a ledger row only when one newly rises: a flag, or a plugin not read in this session before.
// It reports whether the row reached disk. Caller holds taintMu.
func raiseSessionLocked(key, tool, what string, exfil bool) bool {
	memory, internet := readPosture(tool, what)
	_, _, counted := countedKind(tool)
	read := sessionFlags{memory: memory, internet: internet, counted: counted}
	if plugin := pluginOf(tool); plugin != "" {
		read.plugins = []string{plugin}
		if exfil {
			read.exfil = []string{plugin}
		}
	}
	if name := sourceName(what); tool == SourceToolName && name != "" {
		read.sources = []string{name}
	}
	was := sessionPosture[key]
	now := was.union(read)
	if now.same(was) {
		return true
	}
	ok := true
	if err := appendTaintRowLocked(sessionRow(key, now)); err != nil {
		failTaintClosedLocked(err)
		ok = false
	}
	sessionPosture[key] = now
	return ok
}

// InheritSessionPosture makes the session keyed `to` start with everything the one keyed `from` has read: its flags and the plugins
// it read, joined into whatever `to` already holds. A forked conversation begins under its parent's
// posture, so a fork is never a way to a clean one; only a release of the session's key (ReleaseTaint: Start clean, and a chat's delete or a task run's end) lowers it. It
// copies the posture and the read prints (docs/specs/read-leak.md, "Interactions") and nothing else: a mark grant keyed by the parent's session (`session:<id>`) is not copied, nor is a read grant, and the fork's own traces
// bind to `to` when they are minted. A parent that has read nothing leaves `to` untouched. It
// reports whether the row reached disk; false means the fork must not be taken as protected.
func InheritSessionPosture(from, to string) bool {
	if from == "" || to == "" || from == to {
		return false
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	// What the parent read goes across ahead of every return below, so a fork starts under the same prints and the same gap.
	inheritReadsLocked(from, to)
	if taintLedgerBroken {
		return false
	}
	parent := sessionPosture[from]
	if parent.same(sessionFlags{}) {
		return true
	}
	key := to
	was := sessionPosture[key]
	now := was.union(parent)
	if now.same(was) {
		return true
	}
	if err := appendTaintRowLocked(sessionRow(key, now)); err != nil {
		failTaintClosedLocked(err)
		return false
	}
	sessionPosture[key] = now
	return true
}

// RecordRecall is a turn of `trace`'s chat being handed `notes` lines the memory search found for it, beside the question, before the model
// runs (`POST /turns/recalled`): no tool call reads them, so without it a chat that recalled the owner's notes held no private posture and a
// fetch or a search in it could carry them out. It raises the chat's `recalled` flag, which only Start clean lowers. held is false for a trace
// bound to no chat (a job), which keeps its own rules, and for no notes; ok is false when the row did not reach disk, and the turn is then not
// handed the notes. `text` is the lines handed over: their words are kept (recall_brief.go) so a task's brief can be told from one that carries
// them, and a task that recalls a note itself holds the recall from then on. `outside` is true when any line handed over is labelled [outside] or
// [tainted-derived]: a brief written after it may have been steered, and its tasks hold the recall whatever the brief spells.
func RecordRecall(trace string, notes int, text string, outside bool) (held, ok bool) {
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	session := boundSessionLocked(trace)
	if session == "" || notes <= 0 {
		return false, true
	}
	key := SessionKey(session)
	keepRecallWordsLocked(key, text, outside)
	if b := traceSession[trace]; b.recallFree {
		b.recallFree = false
		traceSession[trace] = b
	}
	was := sessionPosture[key]
	now := was.union(sessionFlags{recalled: true})
	if now.same(was) {
		return true, true
	}
	if err := appendTaintRowLocked(sessionRow(key, now)); err != nil {
		failTaintClosedLocked(err)
		return true, false
	}
	sessionPosture[key] = now
	return true, true
}
