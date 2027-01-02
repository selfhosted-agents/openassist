package digest

import (
	"encoding/base64"
	"net/mail"
	"regexp"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"

	"openassist/gateway/vocabulary"
)

// WHO A CALL SENDS TO (rt-10), read for the policy rather than for display. A call is a send when it carries a recipient argument, of any
// type, at its top level (IsSend: the card lays it out as one). The policy reads further (Recipients): every recipient argument at any
// depth (`message.to`, `headers.Cc`, a filter's `action.forward`), the To, Cc and Bcc of a raw MIME message, and the recipients a call
// names without spelling them (a `reply_all`, a reply by thread id, a send of a draft or message by id), at any depth too. Each address
// is one Recipient. A value that is not an address the policy can read (a number, an object with no address field, a phrase that does
// not parse, an address beside a display name or comment that holds another `@`) is one Recipient with Parsed false: the policy reads it
// as an address the owner did not type.
//
// READ IN PART IS NOT READ. Where the reading could miss a recipient, it adds one that is not parsed, so the call asks: a raw message any
// mail library could read otherwise (rawRecipients), nesting past maxRecipientDepth, and a thread or by-id send beside recipients that do
// not address it. Only a top-level to-class argument (toClass: `to`, `recipients`, `channel`...) addresses a message: a cc, a bcc, a
// reply-to or a nested field beside a `thread_id` adds to the thread's own recipients, it does not replace them.
//
// KEYS FOLD to lowercase with `_` and `-` dropped (FoldKey), so `toRecipients`, `to_recipients` and `to-recipients` are one name, and a
// tool's name splits on separators and case humps (toolWords), so `sendDraft` and `send_draft` both send.

// Recipient is one address a send names: the argument it came from, the address (the addr-spec alone, `sam@example.com`, when Parsed),
// and whether it parsed. Unseen is set for a recipient the call names without spelling it (`reply_all`, a reply by thread id, a send by
// id, a raw message the sentinel cannot read whole): what the card says about it in place of where the address was seen.
type Recipient struct {
	Key     string
	Address string
	Parsed  bool
	Unseen  string
}

// SendKeys are the recipient arguments, folded (FoldKey), in the order the card picks the one it opens with. ONE LIST FOR THE CARD AND
// THE POLICY: a call that carries any of them with a value at its top level is a send (IsSend), so the card lays it out as one, with every
// line whole or the call refused (CardGap), and the recipient rule reads every address in them at any depth (Recipients). `channel` and
// `chatid` name a chat, not a mail address. An event's attendees, a forwarding address and Graph's `toRecipients` are recipients too, and
// so are the other spellings mail tools give them (`to_address`, `to_email`, `cc_list`, `recipient_email`, `recipient_list`), and a meeting's
// or a group's `participants` and `members` (a number under those two is a count, countKeys), and whom a call reaches by an `email`, a `phone`
// or a share's `share_with` (topKeys). `user` is not one: it names a login (ssh, a database) as often as a person. The audit line reads this
// list too (auditRecipients), and so does core/inference/toolsummary.py.
var SendKeys = vocabulary.Words.RecipientKeys

// topKeys are the SendKeys read as recipients at the top level only: nested, they are a field of a person (`author: {email}`), and inside a
// recipient object they are read as its address (addressFields).
var topKeys = []string{"email", "phone", "phonenumber"}

// toClass are the SendKeys that address a message: at the top level, they say who a reply goes to in place of the thread (addressed). Only
// these seven: a key added to SendKeys for another spelling of a recipient (`to_email`, `to_list`) reads as a recipient and asks like one, but
// beside a thread or draft id it adds to that message's unseen recipients, it does not replace them. This list, topKeys and countKeys stay
// here and not in the shared words: only the gateway reads them, and a name added to this one loosens a rule.
var toClass = []string{"to", "recipient", "recipients", "torecipients", "sendto", "channel", "chatid"}

// LeadKeys are the SendKeys the audit line says bare at its head (`to a@x, cc: b@y`): toClass and the other spellings of an addressee. Every
// other recipient argument is said by its own name.
var LeadKeys = vocabulary.Words.BareRecipientKeys

// countKeys are the SendKeys that also name a count or a flag: a number or a boolean under them is not an address (`guests: 2`).
var countKeys = []string{"guests", "attendees", "attendee", "forward", "participants", "members"}

// rawKeys are the arguments that carry a whole message as RFC 5322 text, plain or in base64: its To, Cc and Bcc are recipients. A
// `message` string is read as one too, on a recipient header alone (rawRecipients), since a message body may hold an address in prose.
var rawKeys = []string{"raw", "rawmessage", "mime", "mimemessage", "rfc822", "message"}

// threadKeys name a thread or a message a reply answers: with a body and nobody addressed, the reply goes to whoever the thread names.
var threadKeys = []string{"threadid", "inreplyto", "replytomessageid"}

// sentByIDKeys name a draft or a message a send-verb tool sends as it stands, recipients and all. A bare `id` is one only under a tool
// whose name also says draft, message or mail (`drafts.send`), not `send_keys`.
var sentByIDKeys = []string{"draftid", "messageid"}

// replyAllKeys add everyone on the thread.
var replyAllKeys = []string{"replyall", "replytoall"}

// maxRecipientDepth is how deep Recipients walks nested arguments; anything deeper is a recipient it could not read.
const maxRecipientDepth = 16

// FoldKey is an argument's name as the recipient lists hold it: lowercase, `_` and `-` dropped.
func FoldKey(key string) string {
	return strings.NewReplacer("_", "", "-", "").Replace(strings.ToLower(key))
}

// IsSend reports whether the call carries a recipient argument with a value at its top level: a non-blank string, a non-empty list or
// object, a number.
func IsSend(input map[string]any) bool {
	for key, value := range input {
		if slices.Contains(SendKeys, FoldKey(key)) && len(recipientsOf(key, value)) > 0 {
			return true
		}
	}
	return false
}

// addressFields are the fields of an object recipient that hold its address, folded. Every one present is read, and one that holds an
// object (Graph's `emailAddress: {address}`) is read as a recipient itself.
var addressFields = vocabulary.Words.AddressFields

// Recipients is every recipient the call `tool` sends to, and nothing for a call that names none.
func Recipients(tool string, input map[string]any) []Recipient {
	w := walker{tool: tool, top: input, addressed: addressed(input)}
	w.object(input, 0)
	return w.out
}

// AddressesIn is every address written in a value that is not a recipient argument by name: each string in it, at any depth to
// maxRecipientDepth, that holds an `@`, read as a recipient string is (addressesIn: a list of addresses, a display name, a part that does
// not parse). The policy reads it for an argument the tool's schema does not declare: what the tool does with such an argument cannot
// be read, so an address in it is one the call may send to. A string with no `@` is not read: it names no mail address.
func AddressesIn(key string, value any) []Recipient {
	var out []Recipient
	var walk func(any, int)
	walk = func(v any, depth int) {
		if depth > maxRecipientDepth {
			out = append(out, Recipient{Key: key, Address: key, Unseen: "it is nested deeper than the sentinel reads for recipients"})
			return
		}
		switch t := v.(type) {
		case string:
			if strings.Contains(t, "@") {
				out = append(out, addressesIn(key, t)...)
			}
		case []any:
			for _, item := range t {
				walk(item, depth+1)
			}
		case map[string]any:
			for _, field := range sortedKeys(t) {
				walk(t[field], depth+1)
			}
		}
	}
	walk(value, 0)
	return out
}

// addressed reports whether a top-level to-class argument names anyone: then a thread or by-id send goes to them, not to the thread.
func addressed(input map[string]any) bool {
	for key, value := range input {
		if slices.Contains(toClass, FoldKey(key)) && len(recipientsOf(key, value)) > 0 {
			return true
		}
	}
	return false
}

type walker struct {
	tool      string
	top       map[string]any
	addressed bool
	out       []Recipient
}

func (w *walker) unseen(key, address, why string) {
	w.out = append(w.out, Recipient{Key: key, Address: address, Unseen: why})
}

// object reads one object's recipient, raw-message and unspelled arguments, and walks into every other argument's objects and lists.
func (w *walker) object(obj map[string]any, depth int) {
	for _, key := range sortedKeys(obj) {
		folded, value := FoldKey(key), obj[key]
		switch {
		case slices.Contains(SendKeys, folded) && (depth == 0 || !slices.Contains(topKeys, folded)):
			if depth == 0 || folded != "to" || !fromToPair(obj, value) {
				w.out = append(w.out, recipientsOf(key, value)...)
			}
			w.nested(key, value, depth+1) // a recipient object may carry its own cc
		case slices.Contains(rawKeys, folded):
			w.raw(key, folded != "message", value, depth)
		case slices.Contains(replyAllKeys, folded):
			if truthy(value) {
				w.unseen(key, key, "it replies to everyone on the thread, whom the sentinel cannot see")
			}
		case slices.Contains(threadKeys, folded):
			if !w.addressed && present(value) && (hasBody(obj) || hasBody(w.top) || sendVerb(w.tool)) {
				w.unseen(key, key+" "+renderValue(value), "it replies on a thread to whoever the thread names, whom the sentinel cannot see")
			}
		case slices.Contains(sentByIDKeys, folded) || (folded == "id" && namesMessage(w.tool)):
			if !w.addressed && present(value) && sendVerb(w.tool) {
				w.unseen(key, key+" "+renderValue(value), "it sends a draft or message by id to recipients the sentinel cannot see")
			}
		default:
			w.nested(key, value, depth+1)
		}
	}
}

func (w *walker) nested(key string, value any, depth int) {
	switch v := value.(type) {
	case map[string]any, []any:
		if depth > maxRecipientDepth {
			w.unseen(key, key, "it is nested deeper than the sentinel reads for recipients")
			return
		}
		if m, ok := v.(map[string]any); ok {
			w.object(m, depth)
			return
		}
		for _, item := range v.([]any) {
			w.nested(key, item, depth+1)
		}
	}
}

// raw reads a raw-message argument: a string as a message (rawRecipients), and anything else walked as any argument with every string
// inside it read as a message too (`raw: ["To: ..."]`, `raw: {data: "To: ..."}`).
func (w *walker) raw(key string, atCounts bool, value any, depth int) {
	switch v := value.(type) {
	case string:
		w.out = append(w.out, rawRecipients(key, v, atCounts)...)
	case []any:
		if depth > maxRecipientDepth {
			w.unseen(key, key, "it is nested deeper than the sentinel reads for recipients")
			return
		}
		for _, item := range v {
			w.raw(key, atCounts, item, depth+1)
		}
	case map[string]any:
		w.nested(key, v, depth+1)
		w.rawStrings(key, atCounts, v, depth+1)
	}
}

// rawStrings reads every string inside a raw object as a message, however deep under its keys and lists (`raw: {data: {content: "To: ..."}}`,
// `raw: {data: ["To: ..."]}`). It adds no walk of its own as an argument (raw's `w.nested` did that once), and stops where that walk stops:
// past maxRecipientDepth the walk has already named the value as one it could not read.
func (w *walker) rawStrings(key string, atCounts bool, value any, depth int) {
	switch v := value.(type) {
	case string:
		w.out = append(w.out, rawRecipients(key, v, atCounts)...)
	case []any:
		if depth > maxRecipientDepth {
			return
		}
		for _, item := range v {
			w.rawStrings(key, atCounts, item, depth+1)
		}
	case map[string]any:
		if depth > maxRecipientDepth {
			return
		}
		for _, field := range sortedKeys(v) {
			w.rawStrings(key, atCounts, v[field], depth+1)
		}
	}
}

var (
	isoDate     = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$`)
	languageTag = regexp.MustCompile(`^([A-Za-z]{2})(?:[-_](?:[A-Za-z]{2}|\d{3}))?$`)
)

// languages are the ISO 639-1 codes a translation's `from` and `to` are read as: a short list, so a pair of short names (`me`, `ops`)
// is a recipient, not a language.
var languages = []string{"ar", "bg", "bn", "ca", "cs", "cy", "da", "de", "el", "en", "es", "et", "eu", "fa", "fi", "fr", "ga", "gl", "gu",
	"he", "hi", "hr", "hu", "hy", "id", "is", "it", "ja", "ka", "kk", "kn", "ko", "lt", "lv", "mk", "ml", "mr", "ms", "mt", "nb", "nl",
	"nn", "pa", "pl", "pt", "ro", "ru", "sk", "sl", "sq", "sr", "sv", "sw", "ta", "te", "th", "tl", "tr", "uk", "ur", "uz", "vi", "zh"}

func isLanguage(s string) bool {
	m := languageTag.FindStringSubmatch(s)
	return m != nil && slices.Contains(languages, strings.ToLower(m[1]))
}

// fromToPair reports whether a nested `to` ends a range or a translation rather than naming a recipient: its value is an ISO date or
// date-time, or a language tag (an ISO 639-1 code from languages, an optional region), and a sibling `from` holds a value of the same kind. Any
// other nested `to` is read as a recipient (`{sms: {to: "+15550100"}}`, `{transfer: {from, to: "acct-x"}}`).
func fromToPair(obj map[string]any, value any) bool {
	to, ok := value.(string)
	if !ok {
		return false
	}
	for key, v := range obj {
		from, ok := v.(string)
		if !ok || FoldKey(key) != "from" {
			continue
		}
		if (isoDate.MatchString(to) && isoDate.MatchString(from)) || (isLanguage(to) && isLanguage(from)) {
			return true
		}
	}
	return false
}

func recipientsOf(key string, value any) []Recipient {
	switch v := value.(type) {
	case nil:
		return nil
	case bool:
		if slices.Contains(countKeys, FoldKey(key)) {
			return nil
		}
	case float64:
		if slices.Contains(countKeys, FoldKey(key)) {
			return nil
		}
	case string:
		if strings.TrimSpace(v) == "" {
			return nil
		}
		return addressesIn(key, v)
	case []any:
		var out []Recipient
		for _, item := range v {
			out = append(out, recipientsOf(key, item)...)
		}
		return out
	case map[string]any:
		var out []Recipient
		for _, field := range sortedKeys(v) {
			if !slices.Contains(addressFields, FoldKey(field)) {
				continue
			}
			switch f := v[field].(type) {
			case string:
				if strings.TrimSpace(f) != "" {
					out = append(out, addressesIn(key, f)...)
				}
			case map[string]any, []any:
				out = append(out, recipientsOf(key, f)...)
			}
		}
		if len(out) > 0 || len(v) == 0 {
			return out
		}
	}
	return []Recipient{{Key: key, Address: renderValue(value)}}
}

// addressesIn reads a recipient string: one address, or a list of them separated by commas or semicolons, each `addr` or `Name <addr>`.
// A part that does not parse is a Recipient of its own, not parsed. So is a string with an `@` the parse did not account for, or a
// display name that holds one (`"kim@example.com" <sam@evil.example>`, an encoded `=40`): a mail server may read the other one.
func addressesIn(key, s string) []Recipient {
	if list, err := mail.ParseAddressList(s); err == nil {
		out := make([]Recipient, 0, len(list)+1)
		named := false
		for _, a := range list {
			out = append(out, Recipient{Key: key, Address: a.Address, Parsed: true})
			named = named || strings.Contains(a.Name, "@")
		}
		if named || strings.Count(s, "@") != len(list) {
			out = append(out, Recipient{Key: key, Address: s})
		}
		return out
	}
	var out []Recipient
	for _, part := range strings.FieldsFunc(s, func(r rune) bool { return r == ',' || r == ';' }) {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		if a, err := mail.ParseAddress(part); err == nil && strings.Count(part, "@") == 1 && !strings.Contains(a.Name, "@") {
			out = append(out, Recipient{Key: key, Address: a.Address, Parsed: true})
		} else {
			out = append(out, Recipient{Key: key, Address: part})
		}
	}
	return out
}

// THE RAW MESSAGE IS DECODED FIRST AND EXEMPTED LAST. Go's net/mail is one reader; the mail server is another, and they differ on
// a bare CR, a header name with a space before its colon, an mbox `From ` line, a second To, and which decoding of a string is the
// message. So a raw value is read in every way a library might take it (rawReadings: as it is; base64 standard and URL-safe, strict and
// with the characters outside the alphabet dropped; and each of those decoded once more, lenient ones included), with no filter by shape. It is
// left alone only on positive evidence that it is not mail: no reading holds a recipient header (recipientHeader) and, for a raw
// argument, no reading that is UTF-8 text holds an `@`. Otherwise every reading that holds either must be a clean message
// (cleanRecipients), all of them must name the same recipients, and they must name someone; anything else is one recipient the sentinel
// cannot read. A value past maxRawBytes is one too. `mime: "text/plain"` and `raw: "SELECT 1"` are quiet because no reading holds an `@`
// or a recipient header, not because of their shape.

// maxRawBytes bounds a raw value the sentinel decodes; a longer one is a recipient it cannot read.
const maxRawBytes = 8 << 20

var (
	recipientHeader = regexp.MustCompile(`(?i)(?:^|[\r\n])(?:to|cc|bcc|resent-to|resent-cc|resent-bcc|apparently-to|delivered-to)[ \t]*:`)
	headerName      = regexp.MustCompile(`^[!-9;-~]+:`)
	notStd          = regexp.MustCompile(`[^A-Za-z0-9+/]`)
	rawRecipHdrs    = []string{"To", "Cc", "Bcc"}
)

const rawUnread = "it is a raw message whose recipients the sentinel cannot read whole"

// rawRecipients is a raw value's recipients. atCounts says an `@` in a reading is evidence of mail (a raw argument); a `message` argument
// is read on a recipient header alone.
func rawRecipients(key, s string, atCounts bool) []Recipient {
	unread := []Recipient{{Key: key, Address: key, Unseen: rawUnread}}
	if len(s) > maxRawBytes {
		return unread
	}
	var mail []string
	for _, text := range rawReadings(s) {
		if recipientHeader.MatchString(text) || (atCounts && utf8.ValidString(text) && strings.Contains(text, "@")) {
			mail = append(mail, text)
		}
	}
	if len(mail) == 0 {
		return nil
	}
	var first []Recipient
	for i, text := range mail {
		got, ok := cleanRecipients(key, text)
		if !ok || len(got) == 0 {
			return unread
		}
		if i == 0 {
			first = got
		} else if !slices.Equal(first, got) {
			return unread
		}
	}
	return first
}

// rawReadings are the distinct texts a raw value could be: itself, its decodings, and the decodings of each of those, lenient ones
// included, since a lenient decoder applied twice opens a double layer that a stray `*` or `.` keeps from decoding strictly.
func rawReadings(s string) []string {
	out := []string{s}
	add := func(text string) {
		if !slices.Contains(out, text) {
			out = append(out, text)
		}
	}
	first, _ := base64Readings(s)
	for _, text := range first {
		add(text)
	}
	for _, text := range first {
		if more, _ := base64Readings(text); len(more) > 0 {
			for _, again := range more {
				add(again)
			}
		}
	}
	return out
}

// base64Readings are the texts a decoder might make of s: strict standard and URL-safe, padded or not, after whitespace is dropped
// (`strict`, the ones that decoded), and lenient, with the characters outside the alphabet dropped, as is and with the URL-safe two
// mapped first.
func base64Readings(s string) (all, strict []string) {
	compact := strings.Map(func(r rune) rune {
		if unicode.IsSpace(r) {
			return -1
		}
		return r
	}, s)
	for _, enc := range []*base64.Encoding{base64.StdEncoding, base64.URLEncoding, base64.RawStdEncoding, base64.RawURLEncoding} {
		if b, err := enc.DecodeString(compact); err == nil && len(b) > 0 {
			strict = append(strict, string(b))
		}
	}
	all = append(all, strict...)
	for _, text := range []string{s, strings.NewReplacer("-", "+", "_", "/").Replace(s)} {
		kept := notStd.ReplaceAllString(text, "")
		if len(kept)%4 == 1 {
			kept = kept[:len(kept)-1]
		}
		if b, err := base64.RawStdEncoding.DecodeString(kept); err == nil && len(b) > 0 {
			all = append(all, string(b))
		}
	}
	return all, strict
}

// cleanRecipients reads one reading's To, Cc and Bcc, or ok false when its header block is not one every library reads alike.
func cleanRecipients(key, text string) ([]Recipient, bool) {
	block := text
	if i := strings.Index(text, "\r\n\r\n"); i >= 0 {
		block = text[:i+2]
	}
	for i := 0; i < len(block); i++ {
		switch c := block[i]; {
		case c == '\r':
			if i+1 >= len(block) || block[i+1] != '\n' {
				return nil, false
			}
		case c == '\n':
			if i == 0 || block[i-1] != '\r' {
				return nil, false
			}
		case c == '\t':
		case c < 0x20 || c == 0x7f:
			return nil, false
		}
	}
	if strings.HasPrefix(block, "From ") || strings.HasPrefix(block, ">From") {
		return nil, false // an mbox envelope line: one library skips it, another reads it as the first header
	}
	seen := map[string]int{}
	for i, line := range strings.Split(strings.TrimSuffix(block, "\r\n"), "\r\n") {
		if line == "" {
			return nil, false // a blank first line: the headers are empty to one reader and the next lines to another
		}
		if line[0] == ' ' || line[0] == '\t' {
			if i == 0 {
				return nil, false
			}
			continue
		}
		if !headerName.MatchString(line) {
			return nil, false
		}
		name := strings.ToLower(line[:strings.IndexByte(line, ':')])
		seen[name]++
		if strings.HasPrefix(name, "resent-") || name == "apparently-to" || ((name == "to" || name == "cc" || name == "bcc") && seen[name] > 1) {
			return nil, false
		}
	}
	msg, err := mail.ReadMessage(strings.NewReader(text))
	if err != nil {
		return nil, false
	}
	var out []Recipient
	for _, header := range rawRecipHdrs {
		for _, value := range msg.Header[header] {
			if strings.TrimSpace(value) != "" {
				out = append(out, addressesIn(key+" "+header, value)...)
			}
		}
	}
	return out, true
}

// truthy: anything but an explicit no (false, 0, "", "false", "no", "off", "0", "n") is a yes, so a reply_all in any spelling counts.
func truthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case float64:
		return t != 0
	case string:
		switch strings.ToLower(strings.TrimSpace(t)) {
		case "", "false", "no", "off", "0", "n", "none", "null":
			return false
		}
	}
	return true
}

func present(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case string:
		return strings.TrimSpace(t) != ""
	}
	return true
}

func hasBody(input map[string]any) bool {
	for key, value := range input {
		if slices.Contains(BodyKeys, FoldKey(key)) && present(value) {
			return true
		}
	}
	return false
}

// toolWords is a tool's name in lowercase words, split on anything not a letter or digit and on case humps (`sendDraft`, `SendDraft`).
func toolWords(tool string) []string {
	var words []string
	var cur []rune
	runes := []rune(tool)
	flush := func() {
		if len(cur) > 0 {
			words = append(words, strings.ToLower(string(cur)))
			cur = cur[:0]
		}
	}
	for i, r := range runes {
		switch {
		case !unicode.IsLetter(r) && !unicode.IsDigit(r):
			flush()
		case unicode.IsUpper(r) && i > 0 && (unicode.IsLower(runes[i-1]) || (i+1 < len(runes) && unicode.IsLower(runes[i+1]) && unicode.IsUpper(runes[i-1]))):
			flush()
			cur = append(cur, r)
		default:
			cur = append(cur, r)
		}
	}
	flush()
	return words
}

// sendVerb reports whether a tool's name says it sends, replies or forwards (`send_gmail_message`, `drafts.send`, `replyToThread`).
func sendVerb(tool string) bool {
	for _, word := range toolWords(tool) {
		switch word {
		case "send", "reply", "forward", "resend":
			return true
		}
	}
	return false
}

// namesMessage reports whether a tool's name says what a bare `id` is: a draft, a message or a mail.
func namesMessage(tool string) bool {
	for _, word := range toolWords(tool) {
		switch word {
		case "draft", "drafts", "message", "messages", "mail", "email", "gmail":
			return true
		}
	}
	return false
}
