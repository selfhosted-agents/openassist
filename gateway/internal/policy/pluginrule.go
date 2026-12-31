package policy

import (
	"fmt"
	"slices"
	"strings"

	"openassist/gateway/internal/effects"
)

// A PLUGIN TOOL IS ALLOW, ASK OR OFF, AND THE OWNER'S LEVERS STILL APPLY (`docs/specs/plugins.md`).
//
//   - Off refuses, whatever the agent was offered, whatever tap is presented, whatever the machine's pause: no rule behind
//     it is asked, and the reason says whether the owner turned it off or its plugin could not be read.
//   - Allow sets aside the direction rule and the irreversible half of the hold for that tool alone (postureYields,
//     ruleHold). It does not set aside the E2 card for another plugin's strings, the egress allowlist, a destination in the
//     arguments, what the gateway cannot read of a call, doctrine rule 8 or the session ledger.
//   - Ask is the card the hold raises, and the owner's Ask outranks the machine's pause: with `pause_irreversible` off the tool
//     still cards, and the direction rule steps aside for the card as it does for an Allow. Only a run with nobody to ask refuses it.
//     A call that lacks an argument its spec says the card must show (`card_requires`) is refused here, before any card; a card
//     that is raised shows those arguments, after the rows that frame every card (a row that says it runs past its box, a cut notice,
//     a call's own `tool(keys)` line: digest.continuesNotice, cutNotice, needsOwnOpener) and, for a send, in its fixed order (Decision.CardLead).
//
// The class levers (ask.go) answer here, ahead of those rules, by the direction the spec gives the tool, and a deny on a lever the tool
// answers to refuses it whatever its position: an Allow does not buy past it, and the refusal says which. The table is in
// pluginLevers, pinned by gateway/testdata/plugin-levers.json; the console holds the same table in code for its `refused_by`, pinned to that file.

// decidePluginPosture is rulePluginPosture.
func decidePluginPosture(r *request) (Decision, bool) {
	v := r.plugin
	if v == nil {
		return Decision{}, false
	}
	if v.posture == postureOff {
		return Decision{
			Decision: DecisionDeny,
			Rule:     RulePluginOff,
			Reason: fmt.Sprintf("%s is off: %s. A tool that is off is refused whatever the agent was offered and "+
				"whatever is tapped, until it is switched on again.", r.call.Tool, v.why),
		}, true
	}
	for _, lever := range pluginLevers(r.policy.Declared[r.call.Tool]) {
		if r.policy.refuses(lever) {
			return Decision{
				Decision: DecisionDeny,
				Rule:     RuleAskFirst,
				Reason: fmt.Sprintf("refused: your %s lever is set to deny (Settings), and %s %s. The tool's own position, %s, does "+
					"not buy past it.", lever, r.call.Tool, leverWords[lever], v.posture),
			}, true
		}
	}
	if v.posture == postureAsk {
		if missing := missingArguments(v.requires, r.call.ToolInput); len(missing) > 0 {
			return Decision{
				Decision: DecisionDeny,
				Rule:     RulePluginArgumentMissing,
				Reason: fmt.Sprintf("%s is set to Ask, and its card must show %s, which this call leaves out. It was refused before "+
					"any card was raised and nothing was run: call it again with %s given.", r.call.Tool, quoted(missing), quoted(missing)),
			}, true
		}
	}
	return Decision{}, false
}

// missingArguments is the arguments in `required` the call does not give, in the order the spec names them. Absent, null, blank, an
// empty list or object, and a list of blanks all count as not given: a card cannot show them.
func missingArguments(required []string, input map[string]any) []string {
	var missing []string
	for _, name := range required {
		if blank(input[name]) {
			missing = append(missing, name)
		}
	}
	return missing
}

func blank(value any) bool {
	switch v := value.(type) {
	case nil:
		return true
	case string:
		return strings.TrimSpace(v) == ""
	case []any:
		return !slices.ContainsFunc(v, func(item any) bool { return !blank(item) })
	case map[string]any:
		return len(v) == 0
	}
	return false
}

// quoted is names as they are read in a sentence: "a", "b".
func quoted(names []string) string {
	out := make([]string, len(names))
	for i, name := range names {
		out[i] = fmt.Sprintf("%q", name)
	}
	return strings.Join(out, ", ")
}

// cardLead is the arguments the card for this call opens with: an Ask tool's `card_requires`. An Allow is the owner's yes and shows no
// card of this kind, and Off never gets as far as one.
func (r *request) cardLead() []string {
	if r.plugin == nil || r.plugin.posture != postureAsk {
		return nil
	}
	return slices.Clone(r.plugin.requires)
}

// leverWords say what it is about a tool that puts it under a lever.
var leverWords = map[string]string{
	AskSend:  "can carry content out through its connector's host",
	AskWrite: "changes something",
}

// pluginLevers is THE TABLE of class levers a plugin tool answers to, in the order they are asked and the first denied one named. A
// tool answers to the lever of its direction: a write to `write`, a send to `send`, a read to none. A tool whose plugin has a host and
// is not a read also answers to `send`, since any argument can leave through the host whatever the tool is for (that is
// `Effect.Sends`, which Direct clears for a read). So a hosted write answers to both, a hostless write to `write` alone and a
// hostless send to `send` alone. gateway/testdata/plugin-levers.json pins the table, and so it does the console's copy of it (`refused_by`).
func pluginLevers(d effects.Declaration) []string {
	var out []string
	switch d.Direction {
	case effects.DirectionWrite:
		out = append(out, AskWrite)
	case effects.DirectionSend:
		out = append(out, AskSend)
	}
	if d.Effect.Sends && !slices.Contains(out, AskSend) {
		out = append(out, AskSend)
	}
	return out
}

// heldAtAsk reports whether this call's tool is one its connector's spec holds at Ask for good: every tool that sends to people, and the ones the checked list holds.
// Its card is Allow once and Deny. No tap on it writes a grant (acceptTap), and no earlier grant covers it (alreadyGrantedForRun), a run's or a chat's, so each call asks.
func (r *request) heldAtAsk() bool {
	return r.plugin != nil && r.plugin.askOnly
}

// postureYields reports whether the position the owner gave this plugin tool sets the direction rule aside: Allow is the owner's
// yes to the tool, and Ask is a card the owner will see, whatever the pause. Off never gets this far.
func (r *request) postureYields() bool {
	return r.plugin != nil && r.plugin.posture != postureOff
}
