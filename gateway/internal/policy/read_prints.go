package policy

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"errors"
	"fmt"
	"maps"
	"regexp"
	"slices"
	"sort"
	"sync"
	"time"

	"openassist/gateway/internal/effects"
)

// WHAT A SESSION READ, AS KEYED PRINTS (docs/specs/read-leak.md, "Prints" and "Gaps").
//
// When a plugin, a note, a mail or a shell returns text, core posts it (/turns/answer, `text`) before the model is shown it. The
// sentinel takes every run of `words` consecutive words of it, hashes each under a key made at boot that lives only in this
// process, keeps the 48-bit hash with the read's 16-bit ordinal in its low bits, and throws the text away. A search or a URL that
// goes out is read the same way (read_check.go): a print in common means a run of words came from something this session read.
//
// THE REPORT IS THE AGENT'S OWN, so this catches a model pasting what it read and nothing that means to leak (docs/specs/read-leak.md, "What it cannot catch"). What it
// owes in return is that a LOST record never reads as a clean one. Every bound here drops or evicts, and every drop sets `gap`; a
// session that counted a read (the persisted `counted` bit, taint_session.go) and holds no prints is in gap too, which is what a
// restart leaves. In gap the sink cards what it cannot vouch for (read_check.go). The store is memory only: no file, no migration.
//
// Everything below runs under taintMu, the lock of the ledger the `counted` bit lives in, except hashing, which is done before
// it is taken. A store's `prints` slice is replaced and never changed in place, so a reader may keep the header it was handed.
const (
	// ReadWordsDefault is the shipped run length (docs/specs/read-leak.md, "Prints"). read_check.words in policy.json states it; a store keeps the one it was built with, and a post hashed at another is a gap.
	ReadWordsDefault = 5
	// longNumberDigits is how many digits make a token a long number, class 'd': an account number with no shape. The labels of a card mask a run this long too.
	longNumberDigits = 6
	// maxSpanBytes is the longest span a post may name.
	maxSpanBytes = 256
	// MaxReadChunkBytes is the most text one post carries; core cuts a longer answer into overlapping chunks that share a span.
	MaxReadChunkBytes = 64 << 10
	// readPostWait is how long a counted read may go without its post before the session is in gap: the call's deadline and a margin. A read whose
	// answer is shown whatever becomes of its post does not get it (shownAnyway).
	readPostWait = 35 * time.Second
)

// The bounds are variables only so a test can shrink them; nothing else writes them. maxReadPrints is how many prints one read keeps,
// maxSessionPrints one session (1 MiB at 8 bytes) and maxStorePrints all sessions (32 MiB). maxReadStores bounds how many sessions (and
// unbound traces) keep prints at once, and maxReadSpans the spans a store remembers for its chunks and its reads awaiting a post. A wrap of the
// 16-bit ordinal (readOrdinals reads) opens a gap, so a grant on an ordinal cannot alias a later read.
var (
	maxReadPrints    = 16384
	maxSessionPrints = 131072
	maxStorePrints   = 4 << 20
	maxReadStores    = 256
	maxReadSpans     = 4096
	readOrdinals     = 1 << 16
)

// The closed set of what a post may name as its source. A plugin is named by its `plugin` field, so a plugin that happens to be called
// `shell` is never confused with a shell.
const (
	ReadSourcePlugin = "plugin"
	ReadSourceMemory = "memory"
	ReadSourceShell  = "shell"
	// ReadSourceWeb is a page or a search's results: public, so not a counted read, and kept only for a future prompt's call (future_prints.go).
	ReadSourceWeb = "web"
)

var (
	ErrReadSourceUnknown = errors.New("a read's source is a connector (named), memory, shell or web")
	ErrReadNotSeen       = errors.New("this session has not made a read of that kind")
	ErrReadNoSpan        = errors.New("a read is posted under the span of the call that made it")
	ErrWebSpanUnknown    = errors.New("a web read is posted under the span of a web call the sentinel let through")
)

// countedKind says whether a read of `tool` is one the print check counts, and of what source: a plugin's tool, the notes (memory_read,
// memory_search), a shell. Web pages and searches are not counted (public, and a research turn must stay at no card): core posts them as `web`,
// for a spawn's brief and a standing task alone (future_prints.go). recall_output and a skill are not the owner's data (docs/specs/read-leak.md, "What counts as a read, and what is checked").
func countedKind(tool string) (kind, plugin string, ok bool) {
	switch tool {
	case "memory_read", "memory_search":
		return ReadSourceMemory, "", true
	case "bash", "Bash":
		return ReadSourceShell, "", true
	}
	if p := pluginOf(tool); p != "" {
		return ReadSourcePlugin, p, true
	}
	return "", "", false
}

type readInfo struct {
	kind, plugin string
	n            int // prints this read holds
	// key and age are a future-only read's own (future_prints.go): the registration it is held under, and its place in the order they came in.
	key string
	age uint32
}

// label is the From of a card: the plugin's name, else the kind of read.
func (i readInfo) label() string {
	if i.kind == ReadSourcePlugin {
		return i.plugin
	}
	return i.kind
}

type readStore struct {
	words int
	// prints are sorted, without repeats, and replaced rather than changed.
	prints []uint64
	reads  map[uint16]*readInfo
	spans  map[string]uint16 // span -> the ordinal its chunks share
	// awaiting is the counted reads the sentinel let through and has had no post for, by span, with the time a post is due by.
	awaiting map[string]int64
	next     uint32
	// gap is set by anything that loses a record: a read left unrecorded or evicted, the ordinal wrapped, a store that restarted empty.
	gap bool
	at  int64
	// future is the prints of the words only a future prompt reads (future_prints.go), sorted and replaced like prints, with its own ordinals and budget. A search,
	// a fetch and a plugin call never look at it, and nothing here sets `gap` or the session's `counted` bit.
	future      []uint64
	futureReads map[uint16]*readInfo
	futureKeys  map[string]uint16 // registration key -> the ordinal its prints carry
	futureNext  uint32
	// webSpans is the spans of the web calls the sentinel let through (noteWebRead): the only spans a web post may be kept under. At most maxReadSpans, cleared when full.
	webSpans map[string]struct{}
}

var (
	// readStores is SessionKey (or the trace, for a trace bound to no session) -> what that key read. Guarded by taintMu.
	readStores   = map[string]*readStore{}
	readKeyOnce  sync.Once
	readKeyBytes []byte
)

// readKey is made at the first use, from crypto/rand, and never written, logged or sent: nothing outside this process can recompute a print.
func readKey() []byte {
	readKeyOnce.Do(func() {
		readKeyBytes = make([]byte, 32)
		if _, err := rand.Read(readKeyBytes); err != nil {
			panic("policy: no randomness for the read-print key: " + err.Error())
		}
	})
	return readKeyBytes
}

// readKeyLocked is the key a trace's prints live under: its session's, else the trace itself, so a job's run with no session is checked too.
func readKeyLocked(trace string) string {
	if s := boundSessionLocked(trace); s != "" {
		return SessionKey(s)
	}
	return trace
}

// printOf is the 48-bit keyed hash of one class and gram, shifted up to leave the ordinal's 16 bits clear.
func printOf(class byte, gram []byte) uint64 {
	mac := hmac.New(sha256.New, readKey())
	mac.Write([]byte{class, 0})
	mac.Write(gram)
	sum := mac.Sum(nil)
	return (uint64(sum[0])<<40 | uint64(sum[1])<<32 | uint64(sum[2])<<24 | uint64(sum[3])<<16 | uint64(sum[4])<<8 | uint64(sum[5])) << 16
}

// reURL is the contract's URL shape (core/security/turn.py _URL): a link in a read is not private text, and fetching it is what a file's
// links are for, so it is cut out before anything is hashed.
var reURL = regexp.MustCompile("(?i)https?://[^\\s\"'<>()\\[\\]{}\\\\^`|]+")

// readGrams calls yield for what a text makes prints of, class by class: every run of `words` tokens ('r'), a token of six or more digits
// ('d') and an address ('e'). The tokens are the marks contract's (fold, tokenize), and a run never spans a cut URL. It stops when yield says so.
func readGrams(text string, words int, cutURLs bool, yield func(class byte, gram []byte) bool) {
	segments := []string{text}
	if cutURLs {
		segments = reURL.Split(text, -1)
	}
	for _, segment := range segments {
		folded := fold(segment)
		for _, address := range reEmail.FindAll(folded, -1) {
			if !yield('e', address) {
				return
			}
		}
		toks := tokenize(folded)
		for _, tok := range toks {
			if len(tok) >= longNumberDigits && len(trimDigits(tok)) == 0 && !yield('d', tok) {
				return
			}
		}
		for i := 0; i+words <= len(toks); i++ {
			if !yield('r', joinTokens(toks[i:i+words])) {
				return
			}
		}
	}
}

func trimDigits(tok []byte) []byte {
	i := 0
	for i < len(tok) && tok[i] >= '0' && tok[i] <= '9' {
		i++
	}
	return tok[i:]
}

func joinTokens(toks [][]byte) []byte {
	var n int
	for _, t := range toks {
		n += len(t) + 1
	}
	out := make([]byte, 0, n)
	for i, t := range toks {
		if i > 0 {
			out = append(out, ' ')
		}
		out = append(out, t...)
	}
	return out
}

// readPrintsOf is a read's prints, in the order the text makes them and without repeats, at most maxReadPrints of them; the second result says
// the text made more, so the rest of that read is unrecorded.
func readPrintsOf(text string, words int) (prints []uint64, truncated bool) {
	return printsOf(text, words, false)
}

// printsOf is readPrintsOf, and with `ids` the text's ID values too (class `i`, idValues): a counted read's, which only the private-data check looks
// up (read_check.go). A future prompt's words make none, so the outside-span rule reads what it always read.
func printsOf(text string, words int, ids bool) (prints []uint64, truncated bool) {
	seen := map[uint64]struct{}{}
	keep := func(class byte, gram []byte) bool {
		p := printOf(class, gram)
		if _, dup := seen[p]; dup {
			return true
		}
		if len(prints) == maxReadPrints {
			truncated = true
			return false
		}
		seen[p] = struct{}{}
		prints = append(prints, p)
		return true
	}
	readGrams(text, words, true, keep)
	if ids && !truncated {
		idValues(text, func(id []byte) bool { return keep('i', id) })
	}
	return prints, truncated
}

// mergePrints is the sorted union of two sorted lists, as a new slice.
func mergePrints(a, b []uint64) []uint64 {
	out := make([]uint64, 0, len(a)+len(b))
	i, j := 0, 0
	for i < len(a) || j < len(b) {
		switch {
		case j == len(b) || (i < len(a) && a[i] < b[j]):
			out = append(out, a[i])
			i++
		case i == len(a) || b[j] < a[i]:
			out = append(out, b[j])
			j++
		default:
			out = append(out, a[i])
			i++
			j++
		}
	}
	return out
}

// ordinalsOf is every ordinal whose print is `hash` (a hash with its low 16 bits clear) in the sorted prints.
func ordinalsOf(prints []uint64, hash uint64) []uint16 {
	i := sort.Search(len(prints), func(i int) bool { return prints[i] >= hash })
	var out []uint16
	for ; i < len(prints) && prints[i]>>16 == hash>>16; i++ {
		out = append(out, uint16(prints[i]))
	}
	return out
}

// countedTraceLocked reports whether the trace's own live entries include a counted read: how an unbound trace remembers, since it has no session row.
func countedTraceLocked(trace string) bool {
	for _, e := range liveEntriesLocked(trace, runGrantClock().Add(-TaintTTL()).UnixMilli()) {
		if _, _, ok := countedKind(e.tool); ok {
			return true
		}
	}
	return false
}

// countedLocked: a bound trace counted a read if its session row says so (Start clean clears the row, and what a bound trace's own entries say is
// then not the session's), an unbound trace if its own entries do.
func countedLocked(trace string) bool {
	if boundSessionLocked(trace) != "" {
		return sessionPosture[readKeyLocked(trace)].counted
	}
	return countedTraceLocked(trace)
}

// storeLocked is the store for `key`, made if it has none. A store made for a key that had already counted a read starts in gap: whatever it
// read before is gone (a restart, an eviction), and a lost record adds cards and never removes one.
func storeLocked(key string, wasCounted bool, words int) *readStore {
	if st := readStores[key]; st != nil {
		return st
	}
	if len(readStores) >= maxReadStores {
		dropOldestReadStoreLocked("", false)
	}
	st := &readStore{words: words, reads: map[uint16]*readInfo{}, spans: map[string]uint16{}, awaiting: map[string]int64{}, gap: wasCounted,
		futureReads: map[uint16]*readInfo{}, futureKeys: map[string]uint16{}, webSpans: map[string]struct{}{}}
	readStores[key] = st
	return st
}

// dropOldestReadStoreLocked takes out the store touched longest ago, but a store that holds nothing a sink needs as a counted read goes before one that does: it holds only a thread's
// or a page's future-only prints, which lose nothing a search is looked up against (the thread presents itself again), where dropping a counted store reads as a gap. That is the order
// when the store COUNT is full and a slot is wanted. `withPrints` is the counted-print budget's (keepWithinBoundsLocked): only a store that holds counted prints can free any of it, so
// only such a store is a candidate. It says whether a store went.
func dropOldestReadStoreLocked(except string, withPrints bool) bool {
	oldest, oldestAt, oldestCounted := "", int64(0), false
	for key, st := range readStores {
		if key == except || (withPrints && len(st.prints) == 0) {
			continue
		}
		counted := len(st.prints) > 0 || st.gap || len(st.awaiting) > 0 || sessionPosture[key].counted
		if oldest == "" || (oldestCounted && !counted) || (counted == oldestCounted && st.at < oldestAt) {
			oldest, oldestAt, oldestCounted = key, st.at, counted
		}
	}
	if oldest == "" {
		return false
	}
	delete(readStores, oldest)
	return true
}

// shownAnyway says whether the model is shown this counted read's answer whatever becomes of its post: a shell command and a plugin
// tool that is not sealed as a read (the same cut as core's `only_looks` and `Attached.call`). A send reported as failed would be sent again, so these are
// never withheld, and a post that does not land leaves the model holding text no print covers. A note and a plugin read are withheld
// on a failed post. A direction the sentinel cannot read is a send.
func (p *Policy) shownAnyway(c ToolCall) bool {
	switch kind, _, _ := countedKind(c.Tool); kind {
	case ReadSourceMemory:
		return false
	case ReadSourceShell:
		return true
	}
	return p.Declared[c.Tool].Direction != effects.DirectionRead
}

// noteCountedRead is what RecordRead tells the store before it writes the read's taint rows: this counted read is let through and its post
// is due. It must run BEFORE the rows are written, because whether the key had counted a read already is what tells a fresh store from a
// lost one. `words` is the policy's run length, which is what a store made here looks up at (RecordReadText hashes at the same). A read whose
// answer is shown whatever becomes of its post (shownAnyway) is due at once: from this call until its post lands, the session is in gap.
func noteCountedRead(trace, span, tool string, words int, shownAnyway bool) {
	if _, _, ok := countedKind(tool); !ok || trace == "" {
		return
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	now := runGrantClock().UnixMilli()
	st := storeLocked(readKeyLocked(trace), countedLocked(trace), words)
	st.at = now
	if span == "" {
		return
	}
	if _, posted := st.spans[span]; posted {
		return
	}
	if _, waiting := st.awaiting[span]; waiting {
		return
	}
	if len(st.awaiting) >= maxReadSpans {
		// More reads waiting than can be told apart: the oldest is no longer watched, and not watching is a gap.
		oldest, oldestAt := "", int64(0)
		for s, due := range st.awaiting {
			if oldest == "" || due < oldestAt {
				oldest, oldestAt = s, due
			}
		}
		delete(st.awaiting, oldest)
		st.gap = true
	}
	if shownAnyway {
		st.awaiting[span] = now
	} else {
		st.awaiting[span] = now + readPostWait.Milliseconds()
	}
}

// readSeen reports whether the ledger shows `trace` (or its session) made a read of that source. It reads the taint ledger, not the plugins
// list alone, because a shell and the notes raise only flags.
func readSeen(trace, kind, plugin string) bool {
	switch kind {
	case ReadSourcePlugin:
		read, _ := pluginsRead(trace)
		return plugin != "" && slices.Contains(read, plugin)
	case ReadSourceMemory:
		memory, _ := SessionPostureOf(trace)
		return memory
	case ReadSourceShell:
		for _, e := range liveEntries(trace) {
			if k, _, ok := countedKind(e.tool); ok && k == kind {
				return true
			}
		}
	case ReadSourceWeb:
		for _, e := range liveEntries(trace) {
			if readSinkTool(e.tool) { // the four web tools: a fetch and a search of either lane
				return true
			}
		}
	}
	return false
}

// ReadPost is one chunk of a read's text as core posts it.
type ReadPost struct {
	Source string // plugin, memory, shell or web
	Plugin string // the plugin's name, for source plugin
	Span   string // the call's span: all chunks of one read share it, and so share an ordinal
	Text   string // empty for a call that failed: its span is answered, nothing is kept
}

// RecordReadText keeps the prints of one chunk of a read under `trace`'s session (or the trace); a web read is kept for a future prompt alone (keepWeb). It refuses a source the ledger does not
// show the trace read, a post with no span, an unknown source and a chunk over MaxReadChunkBytes. The text is hashed and dropped, and is
// never logged, audited or returned. It says how many prints the chunk added.
func RecordReadText(trace string, post ReadPost, words int) (int, error) {
	switch {
	case post.Span == "" || len(post.Span) > maxSpanBytes:
		return 0, ErrReadNoSpan
	case len(post.Text) > MaxReadChunkBytes:
		return 0, ErrAnswerTooBig
	case post.Source != ReadSourcePlugin && post.Source != ReadSourceMemory && post.Source != ReadSourceShell && post.Source != ReadSourceWeb:
		return 0, ErrReadSourceUnknown
	case post.Source != ReadSourcePlugin && post.Plugin != "":
		return 0, ErrReadSourceUnknown
	}
	if !readSeen(trace, post.Source, post.Plugin) {
		if post.Source == ReadSourcePlugin {
			return 0, ErrAnswerPluginUnread
		}
		return 0, ErrReadNotSeen
	}
	if words <= 0 {
		words = ReadWordsDefault
	}
	if post.Source == ReadSourceWeb {
		return keepWeb(trace, post, words)
	}
	// Hashing is the cost of a post and is done before the lock the whole ledger waits on.
	prints, truncated := printsOf(post.Text, words, true)

	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	key := readKeyLocked(trace)
	st := storeLocked(key, countedLocked(trace), words)
	st.at = runGrantClock().UnixMilli()
	delete(st.awaiting, post.Span)
	if st.words != words {
		// A reload moved the run length under a live session: this post cannot be looked up at the length the store keeps, which is a lost record.
		st.gap = true
	}
	if post.Text == "" {
		return 0, nil
	}
	ord, chunked := st.spans[post.Span]
	if !chunked {
		if int(st.next) >= readOrdinals {
			st.gap = true // the ordinal wrapped: a later read now shares one with an earlier, so a grant on it would alias
		}
		ord = uint16(int(st.next) % readOrdinals)
		st.next++
		if len(st.spans) >= maxReadSpans {
			clear(st.spans)
		}
		st.spans[post.Span] = ord
	}
	info := st.reads[ord]
	if info == nil {
		info = &readInfo{kind: post.Source, plugin: post.Plugin}
		st.reads[ord] = info
	}
	if room := maxReadPrints - info.n; truncated || len(prints) > room {
		st.gap = true // the rest of this read is unrecorded
		prints = prints[:min(len(prints), max(room, 0))]
	}
	tagged := make([]uint64, len(prints))
	for i, p := range prints {
		tagged[i] = p | uint64(ord)
	}
	slices.Sort(tagged)
	before := len(st.prints)
	st.prints = mergePrints(st.prints, tagged)
	info.n += len(st.prints) - before
	keepWithinBoundsLocked(key, st)
	return len(st.prints) - before, nil
}

// keepWithinBoundsLocked enforces the session's and the store's budget. A session over its own takes the largest read out first, so one big
// answer cannot push out the others; all sessions over theirs lose the one touched longest ago. Whatever it takes sets gap on the session.
func keepWithinBoundsLocked(key string, st *readStore) {
	for len(st.prints) > maxSessionPrints {
		var biggest uint16
		var most int
		found := false
		for ord, info := range st.reads {
			if !found || info.n > most || (info.n == most && ord < biggest) {
				biggest, most, found = ord, info.n, true
			}
		}
		if !found {
			st.prints, st.gap = nil, true
			return
		}
		st.prints = slices.DeleteFunc(slices.Clone(st.prints), func(p uint64) bool { return uint16(p) == biggest })
		delete(st.reads, biggest)
		st.gap = true
	}
	// A COUNTED OVERFLOW DROPS ONLY A STORE THAT HOLDS COUNTED PRINTS: totalPrintsLocked sums those alone, so a thread-only store freed nothing and was lost for no gain,
	// every one of them before the counted store that caused it. Their own budget (maxStoreFuturePrints) bounds them.
	for total := totalPrintsLocked(); total > maxStorePrints && len(readStores) > 1; total = totalPrintsLocked() {
		if !dropOldestReadStoreLocked(key, true) {
			break
		}
	}
	keepStoresFutureWithinBoundsLocked(key)
}

// totalPrintsLocked is the counted prints of all sessions: the future-only ones have their own bounds (future_prints.go) and a session is never pushed out for them.
func totalPrintsLocked() int {
	n := 0
	for _, st := range readStores {
		n += len(st.prints)
	}
	return n
}

// inheritReadsLocked gives the session keyed `to` a copy of what `from` read: its prints, which carry `from`'s ordinals and so are renumbered into `to`'s own,
// and its gap. A fork is never a way to a clean session. The reads still awaiting a post stay with `from`: the fork was not shown them.
func inheritReadsLocked(from, to string) {
	parent := readStores[from]
	if parent == nil {
		return
	}
	st := storeLocked(to, sessionPosture[to].counted, parent.words)
	st.at = runGrantClock().UnixMilli()
	if parent.gap {
		st.gap = true
	}
	renumber := map[uint16]uint16{}
	for ord, info := range parent.reads {
		if int(st.next) >= readOrdinals {
			st.gap = true
		}
		fresh := uint16(int(st.next) % readOrdinals)
		renumber[ord] = fresh
		st.reads[fresh] = &readInfo{kind: info.kind, plugin: info.plugin}
		st.next++
	}
	moved := make([]uint64, 0, len(parent.prints))
	for _, p := range parent.prints {
		if mapped, ok := renumber[uint16(p)]; ok {
			moved = append(moved, p&^0xFFFF|uint64(mapped))
			st.reads[mapped].n++
		}
	}
	slices.Sort(moved)
	st.prints = mergePrints(st.prints, moved)
	inheritFutureLocked(parent, st)
	keepWithinBoundsLocked(to, st)
}

// readSnapshot is what a sink looks the outbound string up in: the prints (not to be changed), what each ordinal was, and whether the session
// is in gap.
type readSnapshot struct {
	prints  []uint64
	words   int
	reads   map[uint16]readInfo
	counted bool
	gap     bool
	// future and futureReads are the words only a future prompt reads, filled by futureSnapshotOf and by nothing else, so a search never holds them.
	future      []uint64
	futureReads map[uint16]readInfo
	// recalled are the values the chat's recalls handed over (recall_values.go), which History masks as it masks a mark's.
	recalled map[uint64]byte
}

// readSnapshotOf reads the store of `trace`'s session once, under the lock, and returns what the sink needs without it.
func readSnapshotOf(trace string) readSnapshot { return snapshotOf(trace, false) }

func snapshotOf(trace string, withFuture bool) readSnapshot {
	if trace == "" {
		return readSnapshot{}
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	key := readKeyLocked(trace)
	snap := readSnapshot{counted: countedLocked(trace), words: ReadWordsDefault}
	if log := recallWords[key]; log != nil && len(log.values) > 0 {
		snap.recalled = maps.Clone(log.values)
	}
	st := readStores[key]
	if st == nil {
		// Counted and no store: the prints were lost with a restart or an eviction.
		snap.gap = snap.counted
		return snap
	}
	snap.prints, snap.words = st.prints, st.words
	snap.reads = make(map[uint16]readInfo, len(st.reads))
	for ord, info := range st.reads {
		snap.reads[ord] = *info
	}
	snap.gap = st.gap
	if withFuture {
		snap.future = st.future
		snap.futureReads = make(map[uint16]readInfo, len(st.futureReads))
		for ord, info := range st.futureReads {
			snap.futureReads[ord] = *info
		}
	}
	now := runGrantClock().UnixMilli()
	for _, due := range st.awaiting {
		if now >= due {
			snap.gap = true
		}
	}
	return snap
}

// ReadsUnchecked reports whether `trace`'s session counted a read it can no longer vouch for the whole of: the check cannot say, for what it
// sends, that none of it came from a read.
func ReadsUnchecked(trace string) bool { return readSnapshotOf(trace).gap }

// readRecorded is the number of prints the session of `trace` holds.
func readRecorded(trace string) int {
	taintMu.Lock()
	defer taintMu.Unlock()
	if st := readStores[readKeyLocked(trace)]; st != nil {
		return len(st.prints)
	}
	return 0
}

// describe is for the failure messages of this file's tests.
func (s readSnapshot) describe() string {
	return fmt.Sprintf("%d prints, gap=%v, counted=%v", len(s.prints), s.gap, s.counted)
}
