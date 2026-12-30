---
last_reviewed: 2026-09-28
---

# Security screen

One question: can this thing do something you would not have let it do? The landing lists every wall this machine
has and how often each was consulted; credentials and the log have screens of their own.

## the walls

Each row is a wall, what it does, a bar and one sentence. **The bar is how often the wall was consulted, never how
well it worked**: the share of its own population it saw, with the population named under it. Four states:

- **holds everywhere**: everything in its population went through it.
- **consulted rarely**: a minority did, and the sentence says why.
- **nothing has needed it**: running, with no population yet. A chokepoint that has held nothing is neither working
  nor broken.
- **not running**: the mechanism is not there. The sentence says why: a missing driver (a machine) or a switch set
  to off (a person).

Every row links to its wall's screen. The egress allowlist is [what left this machine](activity.md); the approval cards
open in the sheet above the composer in Chat.

## credentials

Every secret this build knows about, and which are sealed. **Presence, never values**: the vault answers with
metadata, and a credential loose in a startup file is found by its environment key's name and the file's mode.
Nothing on this path opens one.

"One of three sealed" is checkable: the three rows are listed under it. A credential in a world-readable file is
marked and the file named. That file is rendered from a template on every install, so a hand edit dies at the next
render: change the render's input instead.

Below the list is the vault's append-only record: what was written, when, by which custodian. No parameter on it
can carry a secret.

## the log

One line per tool call the gateway ruled on, read from the gateway's own log, not the event ledger: the ledger
folds a decision onto its span, and a decision whose span never arrived would vanish. A call the gateway saw and the
ledger did not is what an audit exists to catch.

### can it have been edited

Above the table is the verdict and the number that gives it meaning. Each line is hashed into the next, so an edit
inside the chain breaks a link and is named. **The chain started partway through the log's life**: lines before it
carry no link, so the card says both whether the chain holds and how many lines it covers.

One pass checks three things: every chained line names its parent's hash exactly, across files; the first descends
from a fixed genesis value; and every head this machine anchored at its last read still matches. The third is what
an attacker must beat: a file rewritten with every hash recomputed forward still disagrees with the anchors.

### the three decisions

- **allow**: the call went through.
- **deny**: the guard held. Its run carries the `constrained` flag, and its answer may rest on something that did
  not happen.
- **need_approval**: the run stopped and waited for a human, at 3am too.

### the columns

`time`, `tool`, `ns`, `decision` and `rule` (the policy rule that decided). Filter by tool, namespace or rule; the
counter says how many of how many you see. The last column, `run`, says whether the decision can be opened:

- **open →**: click to read its run (the only clickable value).
- **not logged**: the gateway ruled and no run was recorded. This is the discrepancy the screen exists to surface.
- **—**: the gateway could not attribute the call to a run.

### where it was read from

The footer names the log files read: **"there are no lines" and "there is no gateway log" are different answers to
the same empty screen**, and only the second is a fault.

## when it looks wrong

- **A wall says "nothing has needed it"**: not a fault; the mechanism is in place and nothing has used it yet.
- **Empty log with a "no gateway log files" note**: nothing has used a tool yet, or the gateway is not running.
- **A denial you did not expect**: the `rule` column names the policy that fired. Policy lives with the gateway
  configuration, not in this UI.
- **A `need_approval` line with nothing waiting in Chat**: it was already decided.
- **Lines here with no row in the ledger**: the failure this screen exists to surface; investigate it.
- **A card saying a shell can read every folder**: it is computed from the two lanes on every request, so it
  describes this build. When the local profile asks the mount rule instead of the search index, it is not drawn.
