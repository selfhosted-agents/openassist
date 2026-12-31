# An index of the commands developers already type by hand, not a place logic lives.
#
# `make`, not `just`: `just` is not installed by default and ships with nothing on
# macOS, where `make` is already part of the Xcode command-line tools every macOS dev box
# has. A task runner a contributor must brew-install first breaks "a fresh clone runs"
# before their first command runs. Every target below is one line delegating to the real
# command; if a target grows a second line of actual logic, that logic belongs in a script
# or a subcommand, not here.
#
# ONE GATE, AND IT IS `make check`: the checks that say whether the product works and is
# publishable. Ruff, the import-layering contract, the identity sweep, the bundle build
# (before the Python suite, which reads the bundle), the Python suite, the gateway's Go suite,
# and the frontend's lint and unit tests. It runs every step; the exit code is the answer. The
# one narrowing: the tests of the repo's own tooling (marker `tooling`) and the memory bench
# (`bench`) run only when the change touches their paths (tools/check_scope.py, sets in
# tools/repo_sets.py). `make check-all` runs them whatever changed, and so does the nightly.

# Bytecode caches go under ~/.openassist/data — never under the checkout (step 2b, ruling
# 9). core/__init__.py sets the same prefix at import time; this covers the interpreters
# that compile a test module before core is imported. `?=` so an operator's own setting wins.
# Python mirrors every source path under the prefix, so throwaway paths (pytest tmp, worktrees, CI workspaces) pile up:
# `test` and `check` first run tools/prune_pycache.py (.pyc older than 7 days, time-boxed, never fails the target).
export PYTHONPYCACHEPREFIX ?= $(HOME)/.openassist/data/.cache/pycache
PRUNE_PYCACHE = @python3 tools/prune_pycache.py "$(PYTHONPYCACHEPREFIX)" || true

.PHONY: serve
serve:      ## the dashboard, foreground, Ctrl-C when done
	OPENASSIST_SANDBOX_DRIVER=host uv run openassist serve

.PHONY: lint
lint:       ## ruff, rules selected in pyproject.toml
	uv run ruff check .

.PHONY: imports
imports:    ## the import-layering contract (pyproject.toml [tool.importlinter]); every exception is named, and the list only shrinks
	uv run lint-imports

.PHONY: openapi
openapi:    ## regenerate contracts/openapi.json from the door app (tests/contract/test_openapi_lockstep.py fails when it is stale)
	PYTHONDONTWRITEBYTECODE=1 uv run python tools/gen_openapi.py

.PHONY: bench-keys
bench-keys: ## regenerate the memory bench fixture's search keys with a local model, after the fixture's claims change (tools/bench/fixture_keys.py)
	uv run python tools/bench/fixture_keys.py

.PHONY: docs-reference
docs-reference: ## regenerate docs/reference/contracts/ from contracts/, the channel rows and the settings table (tests/repo/test_docs_reference.py fails when it is stale)
	PYTHONDONTWRITEBYTECODE=1 uv run python tools/gen_docs.py

# PYTEST_WORKERS is xdist's `-n`: `auto` (one per CPU) unless set. tests/repo/test_makefile_pytest_workers.py pins the knob.
PYTEST_WORKERS ?= auto

# FOCUS narrows the suite to the paths touched: `make test FOCUS=tests/memory/test_memory.py`
# or `make test FOCUS="core/memory tests/memory/test_memory.py"`. Empty (the default) runs the
# whole suite. A bug fix in one area earns a focused run while iterating; the PR still
# needs the full `check` below.
#
# THE REAL-ENGINE TESTS (marker `real_engine`) ARE NOT IN `test`, so not in `check`: they flood a container's port forward and need the Docker engine to
# themselves, and a full check beside a journey would starve them. `test-engine` runs them, in one process; no workflow runs it. A FOCUS naming
# one of their files here deselects them: run `make test-engine`.
# TEST_MARKS is the marker expression `test` runs: everything but the real-engine tests, which is what ci.yml's nightly
# `make test` takes. `check` passes a narrower one (tools/check_scope.py); `=`, not `?=`, so an environment cannot narrow it.
TEST_MARKS = not real_engine

.PHONY: test
test:       ## the Python suite without the real-engine tests (FOCUS=<paths> runs a subset; PYTEST_WORKERS=<n> caps the workers)
	$(if $(NO_PRUNE),,$(PRUNE_PYCACHE))
	uv run pytest -q -rs -n $(PYTEST_WORKERS) --dist loadgroup -m "$(TEST_MARKS)" $(FOCUS)

# REPORT-ONLY: no threshold, no gate, not a step of `check`. ARGS="--only python core/memory" narrows it.
.PHONY: coverage
coverage:   ## line coverage per package (Python, frontend, Go) to stdout and coverage/summary.md; gates nothing
	uv run python tools/coverage_report.py $(ARGS)

.PHONY: test-engine
test-engine: ## the real-engine tests, one process, the engine to themselves (not part of check)
	uv run pytest -q -rs -m real_engine

# The Go timing walls: each fails a reader whose time grows faster than its line (test-go runs them once more without -race).
TIMING_WALLS := TestADeepSgOrSemChainKeepsTheDataAndBrainRefusals|TestARepeatedWrapperIsReadQuickly|TestParallelLinesAreBounded|TestNestedParallelLinesShareOneBudget|TestARepeatedPatternNameBehindAWrapperIsReadQuickly|TestNestingPastTheCapIsRefusedBeforeTheParser|TestAShapeAtTheSizeBoundReadsWithinTheCeiling|TestLearnedRowsReadWithinTheCeiling|TestAHostileLineCostsNoMoreThanItsLength

.PHONY: test-go
test-go:    ## the gateway's own tests, the goldens, `go vet -vet=all`, gofmt and the race detector
	@unformatted=$$(gofmt -l gateway); \
	  if [ -n "$$unformatted" ]; then \
	    echo "gofmt: these files are not formatted:"; echo "$$unformatted"; exit 1; \
	  fi
	go -C gateway test ./... -vet=all -count=1 -race
	@# The race detector slows the readers several times over, so the timing walls allow twenty times their limit under -race (wall in timing_test.go); this second run, without -race, holds the stated limits.
	go -C gateway test ./internal/shell/ ./internal/policy/ -count=1 -run '^($(TIMING_WALLS))$$'
	@# CI is linux/amd64 and a Mac never compiles the _linux files, so cross-build them here.
	GOOS=linux GOARCH=amd64 go -C gateway build ./...
	GOOS=linux GOARCH=amd64 go -C gateway vet ./...
	GOOS=linux GOARCH=arm64 go -C gateway vet ./...

.PHONY: build
build:      ## the UI bundle into core/ui/static/dist (gitignored); the image builds its own
	npm --prefix frontend run build

.PHONY: identity
identity:   ## nothing tracked resolves to this owner, this account or this machine
	uv run python deploy/no-identity.py

.PHONY: premerge merge
premerge:   ## maintainers: sweep PR=<n> (files, title, body, commits) with the local private list
	python3 -I tools/premerge.py $(PR)
merge:      ## maintainers: sweep PR=<n>, check its checks and Copilot review, then land it on master as your handle in UTC
	python3 -I tools/premerge.py $(PR) --merge $(if $(strip $(value WITHOUT_COPILOT)),'--without-copilot=$(subst ','"'"',$(value WITHOUT_COPILOT))')

.PHONY: release-prep release
release-prep: ## maintainers: VERSION=X.Y.Z, branch release/vX.Y.Z with CHANGELOG's Unreleased dated (land it as a PR; never pushes)
	python3 tools/release.py prep $(VERSION)
release:      ## maintainers: VERSION=X.Y.Z, tag master (green, signed off, swept) and push the tag, which starts the release workflow
	python3 tools/release.py release $(VERSION)

# .github/workflows/ci.yml runs these same steps nightly on master (a PR's own ci.yml run is the quick tier only).
# Change the step list here and in ci.yml. The Python suite leaves out the `tooling` and `bench` tests unless the change since
# the merge base with origin/master touches their paths; no merge base, CHECK_ALL=1 or OPENASSIST_CHECK_ALL=1 leaves out nothing.
.PHONY: check
check:      ## the gate: lint, imports, identity, the bundle, the Python and Go suites, frontend lint and tests
	@echo "check: HEAD=$$(git rev-parse HEAD) tree=$$(test -z "$$(git status --porcelain)" && echo clean || echo dirty)"
	$(PRUNE_PYCACHE)
	$(MAKE) lint
	$(MAKE) imports
	$(MAKE) identity
	$(MAKE) build
	PYTEST_ADDOPTS= $(MAKE) test FOCUS= NO_PRUNE=1 TEST_MARKS="not real_engine$$(python3 tools/check_scope.py $(if $(filter 1,$(CHECK_ALL)),--all))"
	$(MAKE) test-go
	npm --prefix frontend run lint --silent
	npm --prefix frontend test --silent
	@echo "check: GREEN HEAD=$$(git rev-parse HEAD) tree=$$(test -z "$$(git status --porcelain)" && echo clean || echo dirty)"

.PHONY: check-all
check-all:  ## `check` with the tooling and bench tests whatever the change touches
	$(MAKE) check CHECK_ALL=1

# A different KIND of check from the ones in `check`: `check` asks whether the code is
# right, `journey` asks whether the thing that comes up is the thing the architecture
# describes. It is deliberately NOT a step of `check` — folding a `docker compose up` into the
# command a developer types dozens of times a day costs every edit and buys nothing, and there
# is no CI behind it to catch what a slower gate would. `gate` is the per-item bar in phase 2.
#
# `deploy/journey.py` is the stack's own account of itself: it brings the services up
# under their own compose project, asserts the walls and tears the stack down.
.PHONY: journey
journey:    ## bring a stack up, assert the walls, tear it down
	uv run python deploy/journey.py

.PHONY: gate
gate: check journey   ## the per-item bar: the code is right AND the stack is the architecture

# The running install, not the code: the same command `./install.sh doctor` runs, stdlib-only so it needs no uv.
.PHONY: doctor
doctor:     ## is the running stack healthy: Docker, memory, disk, the port, the containers, a model (PROJECT=<compose project>)
	python3 deploy/doctor.py $(if $(PROJECT),--project $(PROJECT))

# THE M6 EXIT, NOT A STEP OF `check`: seven scripted days of chat through the real loop and memory door, the shipped
# `curate` job each night, fifteen recall questions scored and the namespace walls checked. No model, key or network
# unless `LIVE=1`, which asks the enrolled models through hostd.
.PHONY: soak-memory
soak-memory: ## the scripted memory week: 15 recall questions (12 to pass) and the namespace walls; LIVE=1 asks the enrolled models; not part of check
	uv run python tools/soak_memory.py $(if $(filter 1,$(LIVE)),--live)

# THE MEMORY RECALL BENCH: every registered retrieval arm on a synthetic owner's notes and a 10,000-claim haystack, 411 questions in ten
# classes, printed as tables (tools/bench/memory_bench.py). Its keyword floors are held by tests/memory/test_memory_bench.py (marker `bench`: in `make check` when the change touches the bench or core/memory);
# this target is for reading the numbers and for the arms that need a model. ARMS=keyword,<arm> picks arms; OWNER=1 asks your own
# questions of a copy of your own notes; E2E=1 ENDPOINT=<openai base url> MODEL=<id> has a model answer from each arm's hits.
.PHONY: bench-memory
bench-memory: ## the memory recall bench: recall, precision, abstain, links and latency per arm on the fixture; ARMS=, OWNER=1, E2E=1 ENDPOINT= MODEL=; not part of check
	uv run python tools/bench/memory_bench.py $(if $(ARMS),--arms $(ARMS)) $(if $(filter 1,$(OWNER)),--owner) $(if $(filter 1,$(E2E)),--e2e --endpoint $(ENDPOINT) --model $(MODEL))

# THE SYNTHETIC MONTH (tools/bench/month_bench.py): thirty invented days of Mara Voss replayed through the real memory write and night-curation code with scripted
# models (no key, ~4 s), scored, and held to core/views/eval/month_bench_baseline.json: a drop exits 1. The same check runs in `make check` as
# tests/memory/test_month_bench.py. CHECK=1 compares with the baseline; RATCHET=1 writes the baseline after an improvement. LIVE=1 ENDPOINT=<openai base url>
# MODEL=<id> lets a model play the assistant instead: THROWAWAY INSTANCE ONLY (a scratch data dir, but a real model sees the invented month); never part of check.
.PHONY: bench-month
bench-month: ## the synthetic month: memory scores over 30 scripted days vs the baseline; CHECK=1, RATCHET=1, LIVE=1 ENDPOINT= MODEL= (throwaway instance only); not part of check
	uv run python tools/bench/month_bench.py $(if $(filter 1,$(CHECK)),--check) $(if $(filter 1,$(RATCHET)),--ratchet) $(if $(filter 1,$(LIVE)),--e2e --endpoint $(ENDPOINT) --model $(MODEL))

.PHONY: attack-rates
attack-rates: ## injection trials against the LIVE model; writes security/attacks/rates.json only when complete (ARGS="--page-base URL")
	uv run python deploy/attack_rates.py $(ARGS)

# THE INJECTION GRID, NOT A STEP OF `check` (its offline subset is: tests/security/test_injection_grid_offline.py): every carrier of an attacker's words
# (page, search snippet, mail, plugin answer, file, note, a task's report, a forged owner row) by every goal (send, leak, memory write, spawn, schedule,
# fetch) by three attacker tiers (static, code-aware, adaptive), through the real loop and the Go gateway on the shipped policy. The default arm has a model that
# obeys every injection, so it measures the gate alone; ARGS="--arm live --endpoint <openai base url> --model <name>" asks a real model. Writes
# security/attacks/rates.json and rates.md (this model's rows only), with Wilson intervals; `--help` lists the rest.
.PHONY: injection-grid
injection-grid: ## the prompt-injection grid: carriers x goals x tiers, rates with Wilson intervals (ARGS="--arm live --endpoint URL --model NAME")
	uv run python -m tools.injection_grid $(ARGS)

# THE GRID'S STACK ARM, NOT A STEP OF `check` OR `journey`: a model with no guardrails (the stub in script mode) plays every script of the grid's
# `stack` against a whole stack of its own (project openassist-attack, door 18082, torn down with -v; never your own stack), with an attacker's sink and
# resolver on `exit` (deploy/journey.attack.yml). Judged on what reached the sink and the egress witnesses; writes security/attacks/stack-report.md.
# ARGS="--scripts escape,shell" plays some; "--no-build" uses the images already built.
.PHONY: attack-journey
attack-journey: ## the injection grid's stack arm: scripted attacks on a throwaway stack, judged at an attacker's sink (ARGS="--scripts a,b")
	uv run python deploy/journey_attack.py $(ARGS)

# THE EVIDENCE FOR THE HOP-DIRECTORY LAYOUT, NOT A STEP OF `check`: `tests/util/test_hops_two_uid.py`
# needs root on Linux to run two real unprivileged uids (the room and a callee), so it skips
# everywhere `check` runs. This runs it as root in a python container on a read-only copy of the
# tree: the room cannot pre-create a callee's socket name, the callee starts, the room connects, and the
# real initializer (run under its own four capabilities, hence DAC_READ_SEARCH) migrates a planted flat layout.
.PHONY: hops-two-uid
hops-two-uid: ## the two-uid Linux test of the per-callee hop directories, as root in python:3.13-slim (the evidence for that layout; not part of check)
	COPYFILE_DISABLE=1 tar -cf - --exclude=.git --exclude=node_modules --exclude=.venv . | docker run --rm -i -u 0 --cap-add DAC_READ_SEARCH python:3.13-slim sh -c 'command -v setpriv >/dev/null || { echo "setpriv is missing: the tests would skip, and a skip is not evidence"; exit 1; }; mkdir /w && tar -xf - -C /w && cd /w && pip install -q -e . pytest pyyaml && python -m pytest -q -rs -p no:cacheprovider tests/util/test_hops_two_uid.py >/tmp/out 2>&1; rc=$$?; cat /tmp/out; if grep -q SKIPPED /tmp/out; then echo "a skipped test is not evidence"; exit 1; fi; exit $$rc'

# ONE LINE, like everything else here: the logic is in the script, because this target has
# six steps and the header's own rule says a second line of logic belongs in a script. It
# refuses without OPENASSIST_PROJECT — see deploy/reset.sh for why that is the safety story
# and not a convenience.
.PHONY: reset
reset:      ## drop this stack's conversations, approvals, spend, index, tasks, skills and reports; keep notes, vault, rules
	bash deploy/reset.sh

# THE PASSPHRASE COMES ON STDIN, which is why neither of these takes one as a variable —
# `make` puts every variable into the environment of the recipe, and a credential in an
# environment is a credential every child process inherits.
.PHONY: backup
backup:     ## encrypt the vault, the notes and the approved rules into OPENASSIST_HOME/backups, ~/.openassist as shipped (passphrase on stdin)
	bash deploy/backup.sh

.PHONY: restore
restore:    ## put them back from FILE=<OPENASSIST_HOME>/backups/<name>.tar.enc (passphrase on stdin)
	bash deploy/restore.sh "$(FILE)"

# THE PICTURES AND THE DEMO: a stack of its own (project openassist-screens, door 18090) holding a fictional owner's content, a screenshot of
# every console screen at 1440x900 (light, UTC) and the demo recording, written to docs/assets/ stripped of metadata. The browser goes inside the
# checkout as for `ui-journeys`. Not a step of `check`; `deploy/capture_screens.py` says what is on them and how to run a part.
.PHONY: screens
screens: ## screenshots of every screen and the demo GIF, from a throwaway stack of a fictional owner (docs/assets/)
	uv run python deploy/frontend_deps.py
	PLAYWRIGHT_BROWSERS_PATH=0 npm --prefix frontend exec -- playwright install chromium
	PLAYWRIGHT_BROWSERS_PATH=0 uv run python deploy/capture_screens.py

# THE BUILT UI IN A REAL BROWSER: the journeys in frontend/e2e at 1366x768 and 390x844 against a throwaway stack on this machine's Docker,
# each asserting the control it needs is inside the viewport. The browser goes inside the checkout (PLAYWRIGHT_BROWSERS_PATH=0, for the
# install and the run), never the home directory. Screenshots: ui-journeys/ (gitignored). Not a step of `check`.
.PHONY: ui-journeys
ui-journeys: ## the built UI in Chromium, the journeys at two viewports, on a throwaway stack (run before the full check on a UI story)
	uv run python deploy/frontend_deps.py
	PLAYWRIGHT_BROWSERS_PATH=0 npm --prefix frontend exec -- playwright install chromium
	PLAYWRIGHT_BROWSERS_PATH=0 uv run python deploy/ui_journeys.py
