package main

import (
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"sort"
	"strings"
	"testing"
)

// THE PACKAGE BOUNDARIES, AS A TEST RATHER THAN AS A LINTER CONFIG.
//
// `config/vendors.json` carries golangci-lint as declined, for a reason worth keeping: the
// one feature it was wanted for — depguard, enforcing the boundaries between cmd/ and
// internal/ — is the sweep below, and everything else it bundles (gofmt, go vet) already
// runs in the gate's `test-go` step. Installing it would also write a binary and a module
// cache outside this repository, which AGENTS.md's invariants do not allow.
//
// What the shape is protecting: the leaves answer questions about STRINGS — what a command
// would do, whether a path is inside a root, which host a URL names, what a human should be
// shown. None of them may know what a policy is. If they could, the decision engine's rules
// would start living in whichever leaf was convenient, and the one file somebody reads to
// learn what this program permits would stop being complete.
var allowedImports = map[string][]string{
	// The wire contract is the deepest leaf: types, no logic, nothing to depend on. Every
	// layer may speak it, and it may speak to none of them — a contract that imported a
	// rule would be a contract the rule could move.
	"api/v1": {},

	// The environment a child will be given: names, no logic, and nothing to depend on.
	"internal/childenv": {},
	// hops is the hop table and the listener that checks a peer's uid against it: names, uids
	// and a socket, and nothing to depend on.
	"internal/hops": {},
	// The MCP closure name alphabet is one list, so it is a leaf (standard library only).
	"internal/mcpname": {},
	// vocabulary is words.json, the lists the console reads too: words, never an answer, and nothing to depend on.
	"vocabulary":      {},
	"internal/shell":  {"internal/childenv"},
	"internal/paths":  {},
	"internal/egress": {},
	// digest is a leaf too: what a human is shown, and the fingerprint of what they
	// approved.
	"internal/digest": {"vocabulary"},
	// effects turns a call into what it will DO. It sits between the contract and the
	// engine and may not know what a policy is: it answers "what does this touch", never
	// "may it". Putting the two together is how the tool table would start carrying
	// exceptions.
	"internal/effects": {"api/v1", "internal/shell", "internal/digest"},
	// ticket is the one-shot permission for a call this gateway decides and does not
	// perform. A leaf: it is neither a rule nor an execution, which is why it is neither in
	// the engine nor in the broker.
	"internal/ticket": {},
	// capability is the bearer minted for one turn rather than for the process that runs
	// it. A leaf for the same reason ticket is: it is neither a rule nor an execution, and
	// server is the only layer that needs to mint, end or check one.
	"internal/capability": {},
	// exectoken is ticket's sibling: the runner's own signed permission, and the nonce
	// ledger /exec/outcome checks a report against. A leaf for the same reason — minting and
	// tracking a ticket is neither a rule nor an execution.
	"internal/exectoken": {},
	// provenance mints and verifies the receipt of a span of text (a keyed MAC over its place and its digest): crypto and a key, and nothing to depend
	// on. policy reads it to learn whose words a thread row holds; server never names it, it asks policy.
	"internal/provenance": {},
	// attacks is the Go reader for security/attacks/catalogue.json, called only from test
	// files (`Check(t, id, holds)`) — a leaf nothing in the running server imports.
	"internal/attacks": {},
	// plugintest writes a plugin store the way the console does, for the tests of what reads it (policy, server). Test
	// files only, like attacks: a leaf, because a fixture that knew a rule would be a second reader of the format.
	"internal/plugintest": {},
	// labels declares the taint lattice (Label, Join, Leq) and Store, the per-trace label
	// state. A leaf: the lattice needs nothing from the rest of this tree. policy reads the
	// taint ledger as a Label through it (policy.LabelOf).
	"internal/labels": {},
	// outbound declares Fetch and Search, the seam between a caller and the two calls this
	// gateway makes to the open web. It may import broker, whose Fetch and Search its one
	// production implementation (InProcess) calls unchanged. Nothing imports it yet.
	// It also owns both ends of the wire to the edge, so it needs the ticket store. It does not
	// import broker: the sentinel's production client is Edge, which dials a socket.
	"internal/outbound": {"internal/ticket"},
	// outboundtest is outbound's test-only fake and in-process adapter, gated the same way
	// internal/attacks is. The adapter runs the broker, so this is the one non-edge place that
	// names it, and only test files may reach this package.
	"internal/outbound/outboundtest": {"internal/outbound", "internal/broker"},
	// ledgerfile is the disk handling the append-only records share: the fragment a failed append
	// leaves at the end of a file, and a replacement that is synced before and after its rename. A
	// leaf (standard library only): it knows nothing of what a row means, so each record keeps its
	// own rule for a fragment and none copies the file handling.
	"internal/ledgerfile": {},
	// execledger is the execution ledger: which dispatched call has run, so a repeat is never run
	// twice. A leaf apart from ledgerfile, and not the broker's: it records, it does not touch the
	// network.
	"internal/execledger": {"internal/ledgerfile"},
	// broker is the one arm this gateway still performs itself: a GET on a public URL, no
	// credential, nothing of the owner's filesystem reachable. It asks `egress` whether the
	// host is allowed and nothing else — no shell, no sandbox, because there is no command
	// left here to run one around.
	"internal/broker": {"api/v1", "internal/egress"},
	"internal/policy": {"api/v1", "internal/effects", "internal/shell", "internal/paths",
		"internal/egress", "internal/digest", "internal/labels", "internal/mcpname",
		"internal/ledgerfile", "internal/provenance", "vocabulary"},
	// audit no longer reaches for paths or egress: the DECISION carries what it was about,
	// because a record that re-derives its own subject is a second reader of the same call
	// and the two disagreed. `shell` is the one exception, and the narrowest one: whether a
	// tool name IS a shell, the same single list `internal/effects` and `internal/policy`
	// already read, never a second guess at what the call touches.
	"internal/audit": {"internal/policy", "internal/digest", "internal/shell", "internal/ledgerfile"},
	// server is the routes and the transport: it decides nothing itself and performs
	// nothing itself, it wires the two together and answers the wire contract. It is the one
	// layer that may name every other, because joining them is its whole job.
	"internal/server": {"api/v1", "internal/policy", "internal/audit", "internal/execledger",
		"internal/ticket", "internal/digest", "internal/capability", "internal/exectoken",
		"internal/shell", "internal/hops", "internal/outbound", "internal/mcpname"},
	// cmd/gateway is FLAGS, SETTINGS AND WIRING and nothing else, which is what the short
	// list says. It builds the server's Options out of what the operator asked for and hands
	// them over; it opens the audit log and the execution ledger because it owns their
	// lifetimes; it checks egress reachability directly for its own startup diagnostics. It
	// does not decide, perform, route or contain — the packages that do are next door, and a
	// main package that could reach them all is a main package that grows a second copy of
	// one of them.
	// cmd/edge is the one process that dials: the broker's pipeline behind a hop socket, asking the
	// sentinel (through outbound) before it dials and again for each redirect.
	"cmd/edge": {"internal/broker", "internal/egress", "internal/hops", "internal/outbound"},
	// The vault proxy's launcher: stdlib only, it re-checks the owner's list and runs smokescreen.
	"cmd/proxylist": {},
	"cmd/gateway": {"internal/server", "internal/policy", "internal/audit",
		"internal/execledger", "internal/outbound", "internal/paths", "internal/exectoken", "internal/hops",
		// digest: main hands it the one bound it must not default, `max_action_len`.
		"internal/digest"},
}

const modulePath = "openassist/gateway/"

// allowedThirdParty is every import from outside the standard library and this module, by the layer that makes it. The gateway had none until its shell reader adopted a
// parser (`config/vendors.json`, id `mvdan-sh`), and what a command line is read as is the one thing worth that weight in the process that authorises every tool call.
var allowedThirdParty = map[string][]string{
	"internal/shell": {"mvdan.cc/sh/v3/expand", "mvdan.cc/sh/v3/syntax"},
}

func TestPackagesImportOnlyWhatTheirLayerAllows(t *testing.T) {
	root := filepath.Join("..", "..")
	found := map[string]bool{}
	reached := map[string]bool{}
	usedThirdParty := map[string]bool{}

	err := filepath.WalkDir(root, func(path string, entry os.DirEntry, err error) error {
		if err != nil || entry.IsDir() || !strings.HasSuffix(path, ".go") {
			return err
		}
		rel := filepath.ToSlash(filepath.Dir(strings.TrimPrefix(path, root+string(filepath.Separator))))
		allowed, known := allowedImports[rel]
		if !known {
			t.Errorf("%s is in no layer — add it to allowedImports with the imports it may "+
				"have, or the boundary silently does not apply to it", rel)
			return nil
		}
		found[rel] = true

		file, perr := parser.ParseFile(token.NewFileSet(), path, nil, parser.ImportsOnly)
		if perr != nil {
			t.Errorf("%s does not parse: %v", path, perr)
			return nil
		}
		for _, spec := range file.Imports {
			target := strings.Trim(spec.Path.Value, `"`)
			if !strings.HasPrefix(target, modulePath) {
				// The standard library, which every layer may use, has no dot in its first path element. Anything else is a third-party module, and only the imports named in
				// allowedThirdParty may come in: a dependency arrives with a row in config/vendors.json and a line here, or not at all.
				if first, _, _ := strings.Cut(target, "/"); strings.Contains(first, ".") {
					usedThirdParty[rel+" -> "+target] = true
					if !slices.Contains(allowedThirdParty[rel], target) {
						t.Errorf("%s imports %s, a third-party module. Add it to allowedThirdParty with the row in config/vendors.json that admits it, or do not import it.", path, target)
					}
				}
				continue
			}
			inner := strings.TrimPrefix(target, modulePath)
			if inner == rel && strings.HasSuffix(path, "_test.go") {
				// An external `_test.go` package (`package outbound_test`) importing the
				// very directory it lives in crosses no boundary — it is the same layer
				// testing itself from outside, the one shape Go's own import-cycle rule
				// forces when a fake package (outboundtest) imports the seam back. Go itself
				// refuses a non-test file importing its own directory, so the suffix check
				// costs nothing; it is here so this line says what it means rather than
				// relying on that fact silently.
				continue
			}
			reached[rel+" -> "+inner] = true
			if !importIsAllowed(path, inner, allowed) {
				t.Errorf("%s imports %s, which its layer does not allow.\n"+
					"  %s may import: %v\n"+
					"  If that is deliberate, the edit is to allowedImports and it is a "+
					"design decision, not a fix.", path, inner, rel, allowed)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatalf("walking the gateway tree: %v", err)
	}

	// AND A CEILING NOBODY REACHES IS A CEILING THAT SAYS NOTHING. An allowance for an
	// import that does not exist reads as a boundary somebody drew, and it costs the
	// contract its whole meaning: the sweep below cannot tell a layer that MAY import
	// something from one that DOES, so a stale allowance quietly widens what the next
	// change is permitted to do without anybody deciding it.
	for layer, allowed := range allowedImports {
		for _, target := range allowed {
			if !reached[layer+" -> "+target] {
				t.Errorf("%s is allowed to import %s and does not. An allowance nothing "+
					"uses is a boundary nobody drew — remove it, or the next change gets "+
					"permission it was never given.", layer, target)
			}
		}
	}

	// An allowance for a module nobody imports is a dependency nobody needs: say so, so it leaves go.mod too.
	for layer, allowed := range allowedThirdParty {
		for _, target := range allowed {
			if !usedThirdParty[layer+" -> "+target] {
				t.Errorf("%s is allowed to import %s and does not. Remove the allowance, and the module from gateway/go.mod if nothing else needs it.", layer, target)
			}
		}
	}

	// A contract naming layers that no longer exist passes while guarding nothing — the
	// same hole as a glob that stopped matching. Every declared layer must be real.
	var missing []string
	for layer := range allowedImports {
		if !found[layer] {
			missing = append(missing, layer)
		}
	}
	sort.Strings(missing)
	if len(missing) > 0 {
		t.Errorf("allowedImports names %v, and no .go file lives there — the contract is "+
			"describing a tree that is gone", missing)
	}
}

// testOnlyImports are packages ONLY a `_test.go` file, in any package, may reach — whatever
// its own layer's allowedImports says. Each is a seam's fake, and the whole point of the fake
// is that production never wires it: internal/attacks proves a test's own id against the
// shipped catalogue, and outboundtest answers canned results. A production import of any of
// them is exactly the layering violation this file exists to catch.
var testOnlyImports = map[string]bool{
	"internal/attacks":               true,
	"internal/outbound/outboundtest": true,
	"internal/plugintest":            true,
}

// importIsAllowed is TestPackagesImportOnlyWhatTheirLayerAllows's own per-import decision,
// pulled out so the TestOnlyFromTestFiles tests below can drive it directly rather than
// needing a file on disk.
//
// A TEST-ONLY PACKAGE NEVER FALLS THROUGH TO `allowed`. The earlier shape checked
// `testOnlyImports[inner] && _test.go` and otherwise asked `contains(allowed, inner)` — which
// meant the one edit `allowedImports`' own error message invites ("add it to the list") was
// enough to wire a fake into production: list `outboundtest` under `internal/server` and
// `TestPackagesImportOnlyWhatTheirLayerAllows` would pass with the fake reachable from a
// handler. A name in `testOnlyImports` is answered ONLY by whether the importing file is a
// `_test.go` file — the layer's own list is never consulted for it, so no edit to that list
// can ever widen the answer. TestNoLayerListsATestOnlyImport below is what
// stops the table being edited into that shape in the first place.
func importIsAllowed(path, inner string, allowed []string) bool {
	if testOnlyImports[inner] {
		return strings.HasSuffix(path, "_test.go")
	}
	return contains(allowed, inner)
}

// TestNoLayerListsATestOnlyImport is what makes the carve-out a wall rather than a convention:
// even if someone edits allowedImports to list a testOnlyImports key — exactly the edit
// TestPackagesImportOnlyWhatTheirLayerAllows's own error text proposes for an import it
// refused — importIsAllowed ignores that entry, and this test fails loudly on the edit itself
// rather than leaving the table silently inert.
func TestNoLayerListsATestOnlyImport(t *testing.T) {
	for layer, allowed := range allowedImports {
		for _, target := range allowed {
			if testOnlyImports[target] {
				t.Errorf("allowedImports[%q] lists %q, a test-only import — importIsAllowed "+
					"ignores this entry and answers by _test.go suffix alone, so the entry is "+
					"dead and misleading. Remove it; a fake is reached from a test file, never "+
					"named in a layer's own list.", layer, target)
			}
		}
	}
}

// TestInternalAttacksIsOnlyAllowedFromTestFiles is the negative control
// importIsAllowed's own comment promises: a production file importing internal/attacks is
// refused exactly as before, and only the test-file carve-out opened.
func TestInternalAttacksIsOnlyAllowedFromTestFiles(t *testing.T) {
	if !importIsAllowed("internal/server/handler_test.go", "internal/attacks", nil) {
		t.Error("a _test.go file must be allowed to import internal/attacks, whatever its own layer allows")
	}
	if importIsAllowed("internal/server/handler.go", "internal/attacks", nil) {
		t.Error("production code must still be refused internal/attacks — only tests get the carve-out")
	}
	// A non-nil allowed list naming it — the shape the table must never be edited into — must
	// not change the answer: a test-only import is refused whatever the layer's own list says.
	if importIsAllowed("internal/server/handler.go", "internal/attacks", []string{"internal/attacks"}) {
		t.Error("a layer's own allowed list must not be able to wire a test-only import into production")
	}
	// An unrelated import is unaffected by the carve-out either way.
	if importIsAllowed("internal/server/handler.go", "internal/policy", nil) {
		t.Error("the carve-out must not widen anything but internal/attacks")
	}
}

// TestOutboundtestIsOnlyAllowedFromTestFiles is outbound's own version of the same wall.
func TestOutboundtestIsOnlyAllowedFromTestFiles(t *testing.T) {
	if !importIsAllowed("internal/server/handler_test.go", "internal/outbound/outboundtest", nil) {
		t.Error("a _test.go file must be allowed to import outboundtest")
	}
	if importIsAllowed("internal/server/handler.go", "internal/outbound/outboundtest", nil) {
		t.Error("production code must be refused outboundtest — only tests get the carve-out")
	}
	if importIsAllowed("internal/server/handler.go", "internal/outbound/outboundtest",
		[]string{"internal/outbound/outboundtest"}) {
		t.Error("listing outboundtest in a layer's allowed imports must not wire it into production")
	}
}

// TestNothingImportsTheCommand pins the one direction that would make the layering
// meaningless: a library package reaching back into main gets everything main can reach.
func TestNothingImportsTheCommand(t *testing.T) {
	for layer, allowed := range allowedImports {
		if layer == "cmd/gateway" {
			continue
		}
		if contains(allowed, "cmd/gateway") {
			t.Errorf("%s is allowed to import cmd/gateway; nothing below main may", layer)
		}
	}
}

func contains(haystack []string, needle string) bool {
	for _, item := range haystack {
		if item == needle {
			return true
		}
	}
	return false
}

// NO PRODUCTION CODE IN THIS MODULE READS ABOVE IT.
//
// The binary reads nothing outside `gateway/`; its tests read the shipped `config/` (the policy
// and its connector manifests) so they run against the rails the product ships, not a copy.
// Every package here is at most two directories below the module root, so three `..` in a row
// is an escape whatever follows them. A `_test.go` line that lands in `config/` passes; any
// other escape fails, unless the file is named below.
func TestNothingInThisModuleReadsOutsideIt(t *testing.T) {
	escapes := regexp.MustCompile(`"\.\."\s*,\s*"\.\."\s*,\s*"\.\."|"\.\./\.\./\.\.`)
	intoConfig := regexp.MustCompile(`(?:\.\./|"\.\."\s*,\s*)"?config\b`)
	allowed := map[string]bool{
		// It reads deploy/uids.table to check the services block against the hop table.
		"internal/policy/shipped_test.go": true,
		// It reads contracts/private-marks.vectors.json, which the console's Python side is tested against too.
		"internal/policy/private_marks_test.go": true,
		// It reads contracts/private-sources.vectors.json, which the console's chip test (frontend/tests/private-chip.test.tsx) is held to as well.
		"internal/policy/taint_session_test.go": true,
		// It reads contracts/policy.schema.json and contracts/vectors/policy.json, which the Python side
		// (tests/contract/test_policy_schema.py) is held to as well: one schema, both readers.
		"internal/policy/schema_test.go": true,
		// It reads contracts/proxy-hosts.vectors.json, which hostd's check_row is held to as well.
		"cmd/proxylist/main_test.go": true,
	}

	root := filepath.Join("..", "..")
	files := 0
	err := filepath.WalkDir(root, func(path string, entry os.DirEntry, err error) error {
		if err != nil || entry.IsDir() || !strings.HasSuffix(path, ".go") {
			return err
		}
		rel := filepath.ToSlash(strings.TrimPrefix(path, root+string(filepath.Separator)))
		files++
		body, readErr := os.ReadFile(path)
		if readErr != nil {
			return readErr
		}
		for i, line := range strings.Split(string(body), "\n") {
			if !escapes.MatchString(line) || allowed[rel] {
				continue
			}
			if strings.HasSuffix(rel, "_test.go") && intoConfig.MatchString(line) {
				continue
			}
			// A path INSIDE a test's own fixture data is a traversal ATTACK it is driving
			// through the rails, not this module reading the repository above it. Named by
			// the trees those attacks aim at, because a rule keyed on "is this a test file"
			// would exempt every test from the sweep.
			if strings.Contains(line, "passwd") || strings.Contains(line, "Brains =") ||
				strings.Contains(line, ".ssh") {
				continue
			}
			t.Errorf("%s:%d reaches above this module:\n  %s\n\n"+
				"Production code reads nothing above gateway/. A test may read the shipped "+
				"config/; any other read of the parent repository is named in `allowed`.",
				rel, i+1, strings.TrimSpace(line))
		}
		return nil
	})
	if err != nil {
		t.Fatalf("walking the module: %v", err)
	}
	if files < 30 {
		t.Fatalf("the sweep read %d Go files; this module has had more than forty since "+
			"it became packages, so it is not looking at the tree it thinks it is", files)
	}
}
