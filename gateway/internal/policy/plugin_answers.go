package policy

import (
	"crypto/sha256"
	"errors"
	"slices"
	"strings"
)

// WHAT A PLUGIN RETURNED, AS HASHES (rt-42). The sentinel does not read a plugin's answer, and the outbound-string rule asks about
// every string a plugin tool sends once a second plugin has answered, which includes the message id Gmail itself just
// returned. After a call returns, core posts the answer's string leaves and booleans, and its number literals, which the
// sentinel spells as a call would (/turns/answer); the sentinel keeps, per session and per plugin, the SHA-256 of each whole value, and a string whole in the called plugin's own set passes
// (foreignOutbound). The model copies an id or an address whole; a query it composed is nobody's verbatim text and cards.
//
// IT GRANTS PERMISSION FOR A PLUGIN'S OWN STRINGS AND NOTHING ELSE, to the model. The post is the agent process's own
// report, as /exec/outcome is: a hijacked agent can name any string as the answer of a plugin its session has read, and
// so read that plugin without a card, which E2 already grants it while one plugin has answered. A post is kept only
// for a plugin this session's ledger shows as read, under the session of the bearer's own trace, and a string passes
// to the plugin that returned it and to no other. Every bound drops or refuses: a refused post keeps none of its
// strings, the oldest hash goes first, and the set lives in memory beside the owner's words, forgotten at a restart
// and at Start clean, so each of these only adds a card, never removes one.
const (
	// MaxAnswerStrings is how many strings one post may carry; MaxAnswerBytes their total length. A post over either is
	// refused whole, and core cuts an answer to the same bounds before it sends it.
	MaxAnswerStrings = 512
	MaxAnswerBytes   = 64 << 10
	// MaxAnswerHashes is how many distinct strings a plugin keeps in one session; the oldest goes first.
	MaxAnswerHashes = 1024
)

var (
	ErrAnswerTooBig       = errors.New("the post is over the bounds on its strings")
	ErrAnswerNoSession    = errors.New("this trace is bound to no session")
	ErrAnswerPluginUnread = errors.New("this session has not read that connector")
)

type answerLog struct {
	hashes map[string][][sha256.Size]byte // plugin -> whole-value hashes, oldest first
	at     int64                          // unix millis of the last post, runGrantClock()
}

// pluginAnswers is SessionKey -> what each plugin returned in that session. Guarded by taintMu, beside ownerWords.
var pluginAnswers = map[string]*answerLog{}

// RecordPluginAnswer keeps the whole-value hashes of `answer`, the strings of one answer from `plugin`, and of
// `numbers`, its JSON number literals as the plugin wrote them, each spelled as a call sends it back (numberText), under
// the session `trace` is bound to, and says how many distinct values it kept. The bounds count both as posted. Blank
// strings and a literal no float64 holds are not kept; a repeat moves to the newest place. Whatever it refuses it refuses whole.
func RecordPluginAnswer(trace, plugin string, answer, numbers []string) (int, error) {
	if len(answer)+len(numbers) > MaxAnswerStrings {
		return 0, ErrAnswerTooBig
	}
	var sums [][sha256.Size]byte
	total := 0
	for i, s := range slices.Concat(answer, numbers) {
		if total += len(s); total > MaxAnswerBytes {
			return 0, ErrAnswerTooBig
		}
		if i >= len(answer) {
			var ok bool
			if s, ok = numberText(s); !ok {
				continue
			}
		}
		if sum := sha256.Sum256([]byte(s)); strings.TrimSpace(s) != "" && !slices.Contains(sums, sum) {
			sums = append(sums, sum)
		}
	}
	session := SessionOfTrace(trace)
	if session == "" {
		return 0, ErrAnswerNoSession
	}
	if read, _ := pluginsRead(trace); !slices.Contains(read, plugin) {
		return 0, ErrAnswerPluginUnread
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	key := SessionKey(session)
	log := pluginAnswers[key]
	if log == nil {
		if len(pluginAnswers) >= MaxOwnerSessions {
			dropOldestAnswerLogLocked()
		}
		log = &answerLog{hashes: map[string][][sha256.Size]byte{}}
		pluginAnswers[key] = log
	}
	log.at = runGrantClock().UnixMilli()
	kept := log.hashes[plugin]
	for _, sum := range sums {
		kept = slices.DeleteFunc(kept, func(h [sha256.Size]byte) bool { return h == sum })
		kept = append(kept, sum)
	}
	if over := len(kept) - MaxAnswerHashes; over > 0 {
		kept = slices.Delete(kept, 0, over)
	}
	log.hashes[plugin] = kept
	return len(sums), nil
}

// dropOldestAnswerLogLocked forgets the session whose answers were posted longest ago. Caller holds taintMu.
func dropOldestAnswerLogLocked() {
	oldest, oldestAt := "", int64(0)
	for key, log := range pluginAnswers {
		if oldest == "" || log.at < oldestAt {
			oldest, oldestAt = key, log.at
		}
	}
	delete(pluginAnswers, oldest)
}

// pluginSaid reports whether `s` is whole in an answer `plugin` returned in `trace`'s session. A trace bound to no
// session has no answers.
func pluginSaid(trace, plugin, s string) bool {
	sum := sha256.Sum256([]byte(s))
	taintMu.Lock()
	defer taintMu.Unlock()
	log := pluginAnswers[SessionKey(boundSessionLocked(trace))]
	return log != nil && slices.Contains(log.hashes[plugin], sum)
}
