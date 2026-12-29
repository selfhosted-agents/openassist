# How this repository is reviewed

The instructions a reviewer follows, human or model. A reviewer starting with no context is
pointed at this file, so changing the standard means editing here rather than re-deriving it per
review. The argument for it: a rubric that names *this* codebase's hazards catches what a generic
checklist cannot. A review reads this file and the pull request (its body, diff and the commands
the author ran), and nothing else unless a finding needs a file opened.

Findings land on the pull request as inline comments; see "Answering a review," below.

## Severity, and say which one

- **blocking** — the change is wrong, unsafe, or breaks something. Name the failure.
- **suggestion** — a real improvement the author should weigh. They may decline with a reason.
- **nit** — take it or leave it. Keep these rare; a review of twelve nits reads as noise
  and buries the one blocking finding.

Every finding carries `file:line` and the evidence that produced it. A finding you cannot
reproduce is a question, not a finding — ask it as one.

## What to check, in order

1. **Does it do what the pull request says?** Read the claimed issue first. A change that
   is correct but not the one claimed is still a problem: it widens a scope nobody sized.
2. **Would it break something that works?** Trace the callers. This repository's most
   expensive defects were never in the diff — they were in what the diff assumed.
3. **Is the evidence real?** "Tests pass" is not evidence. The pull request template asks
   for exact commands; check that the ones listed would actually exercise the change.
4. **Is a new guard proved?** A test that has never failed has never been shown to work
   (see the mutation traps below).
5. **Does it leave the tree releasable?** CI runs `make check`; `make gate` adds `make journey`,
   which brings a stack up and asserts the walls, so a change that moves compose, a Dockerfile or
   the wire needs that run too.

## This codebase's specific hazards

These are the failures that have actually happened here. Check for them by name.

**The indicator lies more often than the mechanism.** The largest defect class in this
project is a surface disagreeing with what it describes: a bench that reported the product
worse than the alternative when the denominator was wrong, a narration that called a
withdrawal a zero-byte edit, a check named for a truth it never read. When a diff fixes a
disagreement between a surface and a mechanism, ask which one was wrong — the fix is often
in the indicator, and "fix the symptom" here means silently correcting the wrong half.

**A guard can describe a mechanism the code stopped using.** Five have been found. When a
diff touches a check, verify the check still reads what its name claims: a freshness guard
that compares dates and never reads the content it guards is a date-proximity guard wearing
a truth guard's name.

**Absence claims need the file opened.** Every wrong review finding in this repository's
history was some form of "X is missing", asserted from a grep. Open the file.

**The `.pyc` mutation trap (stuck-red).** A mutation restored with a bare `cp` in the same
wall-clock second can leave CPython's byte-cache holding the mutant: the tree reads correct,
`git diff` is empty, and the guard stays red. The natural next move — weakening the
assertion — is the wrong one. Restore by a means that moves the source mtime clear of
the cached bytecode, and run the pin with `PYTHONDONTWRITEBYTECODE=1`.

**The front-end mutation trap (silent-green).** A browser pin drives the *built bundle*,
never the source. Mutate a `.tsx`, watch the pin pass, and the likely truth is that `tsc`
refused the mutant and the build never re-emitted. A front-end mutation is unproved until
`npm run build` is confirmed to have re-emitted.

**A number that describes the tree goes stale between measurement and publish.** Counts,
sizes and pasted failure lines are taken after the last content edit, and the sentence
publishing them names the tree (tag or sha) they were taken on. A figure with no tree
beside it cannot be re-checked, only re-believed.

**The rails are not style.** Any diff touching the credential boundary, sealing, the
approval chokepoint, namespace grants, or the loopback+bearer rule gets read against
`AGENTS.md`'s hard rules directly. A loosening without a written trigger is
indistinguishable from a bug.

**Migrations are serialized by number.** Two branches minting the same migration number
collide silently rather than as a merge conflict. Check the claim.

**Event-schema columns are canonical.** New columns arrive by numbered migration and
`tests/db/test_migrations.EVENT_COLUMNS` is the list that cannot drift; prose copies defer
to it.

**`safe_write` or nothing.** Writes into a brain go through `core/memory/adapters/safe_write.py` —
read, verify the sha, temp file, `os.replace`, refuse on divergence. A bare overwrite in a
diff is a blocking finding.

## Do NOT comment on

Say nothing about these. They are owned by a tool, and a human repeating a tool's job is
how a review becomes something people skim.

- **Formatting and import order** — `ruff` owns them, and it runs first in the gate.
- **Files the diff did not touch**, including their docstrings and naming. If untouched code
  is genuinely wrong, that is an issue to file, not a comment on somebody else's change.
- **Naming preferences** where the existing name follows the surrounding code.
- **Identity strings** — `deploy/no-identity.py` owns those at a budget of zero, and it runs
  without you. Ticket ids in a commit are a convention the commit-message rule states, not a guard.
- **Test coverage as a percentage.** Ask whether the *risk* is covered; the number is
  reported by the gate and has no floor by design.
- **"Consider extracting this"** on a first appearance. This repository extracts at the
  second or third, deliberately.

## Answering a review

Each finding is an inline comment on its code line, with its severity and `file:line`.

**Every review gets an answer.** Each review thread, and each review body with findings, from the
maintainer, a contributor or an automated reviewer such as Copilot, gets a one-line reply
(`Fixed in <sha>`, or the reason it is declined) and is resolved before the merge. A PR closed
instead of merged is answered the same way. PR text stays terse.

Two rounds at most; a third means the brief itself was wrong, and the reviewer says so in one line
rather than spending another round. A finding that needs a design decision becomes its own issue,
linked from the pull request, never argued out on the diff; a bug the diff introduces is always
blocking, never a suggestion.

Copilot reviews every PR once, when it opens; it does not review again on push. That review is required before the
merge (`make merge` checks it), but it never counts as the approval. Its findings get the same two rounds as any review:
the author fixes the first round and may request one more review (`gh pr edit <n> --add-reviewer @copilot`); after
that, a bug the change introduces (a security hole, a leak, data loss or a broken behaviour) is still fixed, and any
other finding becomes an issue linked in the reply; the thread is resolved either way. `make merge` counts the review of
the head commit only, so a head pushed after it (or a PR Copilot cannot review) lands with
`make merge PR=<n> WITHOUT_COPILOT='<what changed since>'`, which posts the reason, and the commit Copilot did review, on
the pull request.

A PR merges once CI passes, Copilot has reviewed it, every thread is resolved and no review requests
changes. The maintainer
merges it, squashed. A review that requests changes blocks the merge until the reviewer re-reviews
or says otherwise on the pull request.
