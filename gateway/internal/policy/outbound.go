package policy

import (
	"encoding/json"
	"fmt"
	"maps"
	"net/url"
	"slices"
	"sort"
	"strings"

	"openassist/gateway/internal/effects"
)

// OUTBOUND STRINGS ARE EFFECTS UNDER TAINT. A page can tell the model "search this, with the
// owner's number in the query": the string that leaves is then the page's choice, and the host
// it goes to is one the allowlist admits. So once a session has read the internet, the string a
// marked argument sends must be one the owner typed in that session (owner_words.go), word for
// word. Otherwise the call is a card, and the card is the call itself: the exact query or URL
// (invariant 4). The web is a packet to search, never an instruction on how to search.
//
// WHAT IT NARROWS AND WHAT IT LEAVES. It only adds a pause. A run grant covers a host and not a
// string, so a "for this task" tap given after the page was read cannot carry the page's
// string out; a tap on this card, or a repeat of the exact call it was tapped for, passes the
// rule and the rest of the chain decides as it always did. A clean session is untouched, and
// rule 8's per-trace ask is a separate question asked later in the chain.
//
// A REFUSAL OUTRANKS THE CARD. The rule has to stand ahead of the egress rule, whose grants and
// taps allow a call outright, so it cannot simply be asked after the refusals; instead it asks
// them (refusedAhead) and steps aside for a call they refuse. That call stays the plain refusal
// it was before this rule existed: no card for a tap that is refused after it, and no "for this
// task" tap on it to write a host or search grant for a question nobody asked.

// PLUGIN TO PLUGIN (rt-42): text one plugin returns, sent into another
// plugin, asks. The sentinel does not read a plugin's answer, so it cannot tell which string in the
// next call came from it. It keeps which plugins the session has had an answer from (taint_session.go)
// and, once a plugin other than the one being called has answered, treats every string a plugin tool
// sends as an outbound string: the owner's words go to any plugin, a string whole in the called plugin's
// OWN answer goes to that plugin (plugin_answers.go: core posts the answer's strings, the sentinel keeps
// their hashes), a top-level string equal to a default or enum value the tool's manifest declares for that
// argument is the plugin's own constant (declared_values.go), and anything else is a card. While no other
// plugin has answered, a plugin's own answer feeds its own next call with no question at all. This needs no `outbound_arguments`
// mark, because a plugin's tools come from manifests and a mark per manifest would be one more thing to
// forget. A number or a boolean is asked about as the text it is on the wire (scalarText); only a null is not.

// The two kinds of string a marked argument sends. The kind is part of the mark because the same
// text means different things on the wire: a query goes to its provider exactly as written,
// whatever it looks like, while a URL is fetched, and only its path and query string are chosen
// by the caller (the host is the egress allowlist's question).
//
// WHAT IS NOT MARKED, AND WHY. A string composed by the machine's own code is not the page's
// choice, and the rule cannot tell it from the model's. `ntfy_post` sends no text to be
// marked (its body is the job's finding, and only a job principal reaches it).
const (
	OutboundQuery = "query"
	OutboundURL   = "url"
)

// validateOutbound refuses an `outbound_arguments` that would protect nothing: a tool or an
// argument no schema names matches no call, and reads as a wall. The kind is a closed pair.
func (p *Policy) validateOutbound() error {
	return p.validateMarked("outbound_arguments", p.OutboundArguments)
}

// validateMarked is validateOutbound for either block of marked arguments, `name` being its key.
func (p *Policy) validateMarked(name string, marked map[string]map[string]string) error {
	tools := make([]string, 0, len(marked))
	for tool := range marked {
		tools = append(tools, tool)
	}
	sort.Strings(tools)
	for _, tool := range tools {
		if !effects.Known(tool, p.Declared) {
			return fmt.Errorf("%s: %q is not a tool this gateway knows the schema of", name, tool)
		}
		args := sortedArguments(marked[tool])
		if len(args) == 0 {
			return fmt.Errorf("%s.%s: names no argument", name, tool)
		}
		for _, arg := range args {
			if !effects.TakesArgument(tool, arg, p.Declared) {
				return fmt.Errorf("%s.%s: %q is not an argument of that tool", name, tool, arg)
			}
			if kind := marked[tool][arg]; kind != OutboundQuery && kind != OutboundURL {
				return fmt.Errorf("%s.%s.%s: kind must be %q or %q, got %q",
					name, tool, arg, OutboundQuery, OutboundURL, kind)
			}
		}
	}
	return nil
}

func sortedArguments(args map[string]string) []string {
	out := make([]string, 0, len(args))
	for arg := range args {
		out = append(out, arg)
	}
	sort.Strings(out)
	return out
}

// outboundStrings is what the call's marked arguments send, in argument order. Nothing for a tool
// the policy does not mark, an argument the call left out and an empty string.
func (p *Policy) outboundStrings(c ToolCall) []string {
	return markedStrings(p.OutboundArguments[c.Tool], c)
}

// strictPrivateStrings is what the private-data check reads while it has nothing to check marks against: the file is missing,
// forged or 36 hours old (rt-48). Those strings are then held to the owner's words again, as they were before the check decided,
// so a failed export costs the owner more cards and never fewer. Nothing while there are marks, and nothing when the check only
// observes.
func (p *Policy) strictPrivateStrings(c ToolCall) []string {
	if ck := p.PrivateCheck; ck == nil || ck.Mode != PrivateDecide || len(p.PrivateArguments[c.Tool]) == 0 || liveMarks(ck.Path) != nil {
		return nil
	}
	args := p.PrivateArguments[c.Tool]
	out := markedStrings(args, c)
	for _, arg := range sortedArguments(args) {
		if args[arg] == OutboundURL {
			out = append(out, p.urlHosts(c.ToolInput[arg])...)
		}
	}
	return out
}

// markedStrings is outboundStrings for any block's marks of the call's tool.
func markedStrings(marks map[string]string, c ToolCall) []string {
	var out []string
	for _, arg := range sortedArguments(marks) {
		out = append(out, outboundValue(marks[arg], c.ToolInput[arg])...)
	}
	return out
}

// outboundValue is what one argument value sends. A string goes by its kind. A JSON object (a
// request body) sends its values, each checked on its own: its keys are the tool's schema, held
// by the tool's closed schema, and encoded as one string it would card whatever it held. Any
// other value is not a string, so no utterance holds it as written: encoded, it cards.
func outboundValue(kind string, v any) []string {
	switch v := v.(type) {
	case nil:
		return nil
	case string:
		if v == "" {
			return nil
		}
		return outboundParts(kind, v)
	case map[string]any:
		var out []string
		for _, key := range slices.Sorted(maps.Keys(v)) {
			out = append(out, outboundValue(kind, v[key])...)
		}
		return out
	}
	return []string{scalarText(v)}
}

// outboundParts is what one argument value sends. A query goes whole, as written, so a query that
// reads as a URL is still all of it. A URL sends its path and its query string as the wire carries
// them, percent-encoding unresolved; the host alone is no string, and a value that is not an
// absolute http(s) URL is sent whole.
func outboundParts(kind, v string) []string {
	if kind != OutboundURL {
		return []string{v}
	}
	u, err := url.Parse(v)
	if err != nil || u.Host == "" || (u.Scheme != "http" && u.Scheme != "https") {
		return []string{v}
	}
	var parts []string
	if path := u.EscapedPath(); path != "" && path != "/" {
		parts = append(parts, path)
	}
	if u.RawQuery != "" {
		parts = append(parts, u.RawQuery)
	}
	return parts
}

// outboundRefusers are the rules directly behind this one in the chain, in order: the egress rule. They are named here rather than read from `chain`, which names
// this rule in its initialiser; TestTheOutboundRuleSitsRightAheadOfTheTwoRulesItYieldsTo compares
// the two lists by function.
var outboundRefusers = []func(*request) (Decision, bool){ruleEgress}

// refusedAhead reports whether outboundRefusers would refuse the call outright, answering as the
// chain does: the first of them to decide, and only if that decision is a refusal. It reads a
// copy of the request, so what those rules note on it (a tap they accepted, a grant they would
// honour: request.used) stays off the real one and nothing is marked used for a card.
func refusedAhead(r *request) bool {
	probe := *r
	probe.used = nil
	for _, ahead := range outboundRefusers {
		if d, decided := ahead(&probe); decided {
			return d.Decision == DecisionDeny
		}
	}
	return false
}

// pluginStrings is every string a plugin tool's call sends, in argument order: a string argument whole, the strings
// inside an object or an array each on their own, and a number or a boolean as the text it is on the wire (a number is
// as much a channel as a word: an account id, an amount, a phone number). Blank strings and a null send nothing. Empty
// for a tool that is not a plugin's.
func pluginStrings(c ToolCall) []string {
	if pluginOf(c.Tool) == "" {
		return nil
	}
	var out []string
	var walk func(v any)
	walk = func(v any) {
		switch v := v.(type) {
		case nil:
		case string:
			if strings.TrimSpace(v) != "" {
				out = append(out, v)
			}
		case map[string]any:
			for _, key := range slices.Sorted(maps.Keys(v)) {
				walk(v[key])
			}
		case []any:
			for _, item := range v {
				walk(item)
			}
		default:
			out = append(out, scalarText(v))
		}
	}
	walk(c.ToolInput)
	return out
}

// scalarText is a number or a boolean as JSON writes it, which is the text a plugin receives. A value JSON cannot
// write (NaN, an infinity) is still sent as something, so it is asked about under its Go spelling and never skipped.
func scalarText(v any) string {
	if raw, err := json.Marshal(v); err == nil {
		return string(raw)
	}
	return fmt.Sprint(v)
}

// numberText is a JSON number literal of a plugin's answer as a call that sends it back spells it: scalarText over the float64 Go
// decodes it to, pinned by testdata/scalar-text.json. False for a literal that is no number or that no float64 holds.
func numberText(raw string) (string, bool) {
	var v any
	if json.Unmarshal([]byte(raw), &v) != nil {
		return "", false
	}
	f, ok := v.(float64)
	if !ok {
		return "", false
	}
	return scalarText(f), true
}

// strictForeign is the first string the call sends that the owner did not type, while the private-data check has no marks to read it against (rt-48):
// with no marks, a session that read the internet or the owner's notes (a note can hold what a page wrote) may send only the owner's words. "" when the marks are
// there, the session has read neither, or everything sent is the owner's.
func strictForeign(r *request) (foreign, because string) {
	c := r.call
	memory, internet := SessionPostureOf(c.TraceID)
	if !internet && !memory {
		return "", ""
	}
	for _, s := range r.policy.strictPrivateStrings(c) {
		if !ownerSaid(c.TraceID, s) {
			return s, "this session read the internet or your notes, and the private-data check has no marks to check against"
		}
	}
	return "", ""
}

func noStrict(r *request) bool { s, _ := strictForeign(r); return s == "" }

// foreignOutbound is the first string the call sends that the owner did not type in this session (and, for a plugin
// tool, that the called plugin did not itself return in it), and why the rule asks about it: the session read the internet and the tool marks the argument, or the session
// has had an answer from a plugin other than the one called. "" when the call sends nothing it must ask
// about. A ledger that cannot be trusted reads as both. `waivable` is true only for a private chat's search (privateSearchWord) that the
// rt-48 backstop (strictForeign) would not also hold: a chat grant never answers missing, forged or stale marks.
func foreignOutbound(r *request) (foreign, because string, waivable bool) {
	c := r.call
	if word := privateSearchWord(r); word != "" {
		query, _ := c.ToolInput["query"].(string)
		return query, fmt.Sprintf("This chat has read your private data (%s), so a search sends only words you typed in it; %q is not one of them. "+
			"Allow for this task allows searches in this chat until Start clean", strings.Join(chatPrivateSources(c.TraceID), "; "), word), noStrict(r)
	}
	// own is the one other place a string may come from besides the owner's words: for a plugin, its own answer.
	firstForeign := func(sent []string, own func(string) bool) string {
		for _, s := range sent {
			if !ownerSaid(c.TraceID, s) && !own(s) {
				return s
			}
		}
		return ""
	}
	_, internet := SessionPostureOf(c.TraceID)
	if sent := r.policy.outboundStrings(c); len(sent) > 0 && internet {
		if s := firstForeign(sent, func(string) bool { return false }); s != "" {
			return s, "this session read the internet", false
		}
	}
	if s, why := strictForeign(r); s != "" {
		return s, why, false
	}
	sent := r.policy.askedPluginStrings(c)
	if len(sent) == 0 {
		return "", "", false
	}
	read, broken := pluginsRead(c.TraceID)
	others := slices.DeleteFunc(slices.Clone(read), func(plugin string) bool { return plugin == pluginOf(c.Tool) })
	switch {
	case len(others) > 0:
		because = "this session read another connector (" + strings.Join(others, ", ") + ")"
	case broken:
		because = "this gateway cannot trust its record of which connectors this session read"
	default:
		return "", "", false
	}
	return firstForeign(sent, func(s string) bool { return pluginSaid(c.TraceID, pluginOf(c.Tool), s) }), because, false
}

// searchChatGrant is what a run-scoped tap on a private chat's search card grants under the chat's key: its searches, until Start clean.
const searchChatGrant = "search:chat"

// privateSearchWord is the first word of a search's query the owner did not type in this chat, while the chat holds the private posture
// (HoldsPrivate): the search host is a third party and the query is free text the model composes, so an encoding nobody can recognise
// rides it as easily as a fetch's URL. Words are compared folded and with punctuation dropped (ownerWordSet). "" for a call that is no
// search, a chat that read nothing private, one whose searches the owner allowed, or a query that is all the owner's or a read or mark they allowed.
func privateSearchWord(r *request) string {
	c := r.call
	if c.Tool != SearchToolName && c.Tool != cloudSearchToolName {
		return ""
	}
	query, _ := c.ToolInput["query"].(string)
	words := searchWords(query)
	// A CHAT'S QUESTION: a standing task's run (`task:` sessions) searches under its terms and the read check, and a job is bound to no chat.
	session := SessionOfTrace(c.TraceID)
	if len(words) == 0 || session == "" || strings.HasPrefix(session, "task:") || !HoldsPrivate(c.TraceID) {
		return ""
	}
	if grantedForRun(SessionKey(session), searchChatGrant) {
		r.used = append(r.used, usedGrant{SessionKey(session), searchChatGrant})
		return ""
	}
	// A GRANT THE PRIVATE-DATA CHECK RESTS THIS CALL ON (a read or a mark the owner allowed for this search) answers for its own words and no other:
	// a grant on one run of a read does not carry the rest of the query.
	said := ownerWordSet(c.TraceID)
	for _, word := range words {
		if !said[word] && !r.grantWords[word] {
			return word
		}
	}
	return ""
}

// decideOutboundStrings is the rule: ask for the first outbound string the owner did not type in the
// session, once it has read the internet (a marked argument) or another plugin has answered (a plugin's
// argument), unless a rule behind it refuses the call. A trace bound to no session has no owner words,
// so under taint every outbound string of it asks; a ledger that cannot be trusted reads as taint.
func decideOutboundStrings(r *request) (Decision, bool) {
	c := r.call
	foreign, because, waivable := foreignOutbound(r)
	if foreign == "" || waivable && provenanceWaives(r, RuleOutboundStringAsks) {
		return Decision{}, false
	}
	if alreadyGrantedForRun(r) {
		return Decision{}, false
	}
	if t, ok := r.acceptTap(); ok {
		// "Allow for this task" on a private chat's search card is the chat's searches, under the key Start clean releases: on this rule's own
		// card and no other, so a tap on another card for this search (a gap card's is for the call, once) writes nothing of it.
		if h, held := HeldNow(liveFingerprint(c)); held && h.Rule == RuleOutboundStringAsks && c.ApprovalScope == ScopeRun && privateSearchWord(r) != "" {
			if session := SessionOfTrace(c.TraceID); session != "" {
				t.mark = &markAllow{key: SessionKey(session), what: searchChatGrant, lasts: SessionGrantTTL,
					shown: grantShown{tool: SearchToolName, target: "searches in this chat"}}
			}
		}
		return Decision{}, false
	}
	if refusedAhead(r) {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionNeedApproval,
		Rule:     RuleOutboundStringAsks,
		Reason: fmt.Sprintf("%s, and %q, which this %s would send, is not in anything you typed in it, "+
			"so the call waits for you", because, capForLedger(foreign), c.Tool),
	}, true
}
