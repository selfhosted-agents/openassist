package policy

import (
	"fmt"
	"sort"
	"strings"

	"openassist/gateway/internal/effects"
	"openassist/gateway/internal/shell"
)

// Scope is a named set of what a capability may do, one entry of policy.json's `scopes` block. A
// scoped capability's call is refused unless its tool is listed. Tools are matched by exact name, never by pattern.
type Scope struct {
	Tools []string `json:"tools"`
	// PluginReads also admits a plugin's tool (`mcp__<plugin>__<tool>`) that the plugin store declares as a read, as it stands at the call.
	// A plugin's tools cannot be listed in a static scope, so this is the read-only term a job whose plugin the policy cannot know (space-watch) is
	// held to: a write, a send, a tool nobody declared and a plugin the store does not hold are refused.
	PluginReads bool `json:"plugin_reads,omitempty"`
	// NeverAsks turns every pause of a call made under this scope into a refusal (`helper-never-asks`, authorize.go): a Heavy helper is one
	// of several, and a card it raised would be one approval asked N times. The run's parent, which holds the one approval path, asks instead.
	NeverAsks bool `json:"never_asks,omitempty"`
}

// validateScopes refuses a scope naming a tool this policy does not know, or one that
// lists nothing, naming the key. Run by LoadPolicy, so startup and /reload hold a file to the same
// bar. An absent block is no scopes.
func (p *Policy) validateScopes() error {
	names := make([]string, 0, len(p.Scopes))
	for name := range p.Scopes {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		scope := p.Scopes[name]
		key := fmt.Sprintf("scopes.%s", name)
		if strings.TrimSpace(name) == "" {
			return fmt.Errorf("scopes holds an entry with an empty name")
		}
		if len(scope.Tools) == 0 && !scope.PluginReads {
			return fmt.Errorf("%s.tools is required: a scope that lists no tool and admits no connector reads allows nothing", key)
		}
		for _, tool := range scope.Tools {
			if !p.knowsTool(tool) {
				return fmt.Errorf("%s.tools names %q, which is neither in allow nor a declared "+
					"connector tool", key, tool)
			}
		}
	}
	return nil
}

// RoomStartTool is the /authorize tool name of a room start. The server decides it before the rule chain, so no allow list names it;
// a scope may list it (the plugin-install job's does), which is how a capability that may start a room and do nothing else is minted.
const RoomStartTool = "room_start"

func (p *Policy) knowsTool(tool string) bool {
	if tool == RoomStartTool || contains(p.Allow, tool) || p.isJobEgressTool(tool) || p.isJobReadTool(tool) {
		return true
	}
	_, declared := p.Declared[tool]
	return declared
}

// ScopeRefusal answers whether the named scope admits this call: "" when it does or when scope is
// empty (unscoped), else the sentence for the refusal. A scope this policy does not define admits
// nothing: a capability minted under a scope a reload has since removed or renamed fails closed.
func (p *Policy) ScopeRefusal(scope, tool string) string {
	if scope == "" {
		return ""
	}
	def, ok := p.Scopes[scope]
	if !ok {
		return fmt.Sprintf("this capability was minted under scope %q, which the policy in force "+
			"does not define, so it may do nothing", scope)
	}
	if !p.scopeAdmitsTool(def, tool) {
		if def.PluginReads && isPluginTool(tool) {
			return fmt.Sprintf("scope %q admits a connector's declared reads, and %q is not one of them", scope, tool)
		}
		return fmt.Sprintf("scope %q does not include the tool %q", scope, tool)
	}
	return ""
}

// scopeAdmitsTool is what a scope lets through: a tool it lists, or, when it admits plugin reads, a plugin's tool the store declares as a read.
func (p *Policy) scopeAdmitsTool(def Scope, tool string) bool {
	if p.scopeListsTool(def, tool) {
		return true
	}
	return def.PluginReads && isPluginTool(tool) && p.Declared[tool].Direction == effects.DirectionRead
}

// scopeListsTool is exact for every tool but a shell: all spellings of one (Bash, bash, sh,
// run_command: internal/shell owns the list) are the same tool here, as they are to a bare deny, so
// a scope that lists any spelling admits them all and /authorize agrees with /execute.
func (p *Policy) scopeListsTool(def Scope, tool string) bool {
	if !shell.IsTool(tool) {
		return contains(def.Tools, tool)
	}
	for _, listed := range def.Tools {
		if shell.IsTool(listed) {
			return true
		}
	}
	return false
}

// scopeNeverAsks says whether a capability minted under `scope` may never raise a card. A scope the policy does not define never reaches a
// rule (ScopeRefusal refuses it first), so it reads as asking.
func (p *Policy) scopeNeverAsks(scope string) bool {
	return scope != "" && p.Scopes[scope].NeverAsks
}

// ScopeWithin answers whether every call scope child admits is also admitted by scope parent: the
// test a narrowing is held to. Both must be defined; a scope the policy does not define admits
// nothing and so is never a parent of anything, and an equal name is within itself. The child's
// tools must each be admitted by the parent (shell spellings count as one tool, as ScopeRefusal
// reads them), and a child that admits plugin reads needs a parent that does.
func (p *Policy) ScopeWithin(child, parent string) bool {
	c, cok := p.Scopes[child]
	d, dok := p.Scopes[parent]
	if !cok || !dok {
		return false
	}
	if child == parent {
		return true
	}
	if c.PluginReads && !d.PluginReads {
		return false
	}
	// A parent that never asks has children that never ask: a child that could raise the card its parent may not is wider.
	if d.NeverAsks && !c.NeverAsks {
		return false
	}
	for _, tool := range c.Tools {
		if !p.scopeAdmitsTool(d, tool) {
			return false
		}
	}
	return true
}
