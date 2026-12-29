# Security

For someone deciding whether to trust OpenAssist with their notes, files and accounts. What to report, and how:
[`SECURITY.md`](../SECURITY.md). Every attack row and its status: the [coverage page](reference/security-coverage.md). What is
proven on a running instance: [`STATUS.md`](../STATUS.md). Terms: [glossary](glossary.md).

## The problem

An assistant is useful when it has three things at once: **your private data** (notes, files, mail, the keys to your
accounts), **content from outside** (web pages, search results, mail, a plugin's answers) and **a way to send data
out** (a fetch, a message, a plugin call). That combination is the "lethal trifecta". A model cannot reliably tell
your instructions from instructions hidden in what it reads, so a page that says "post the owner's notes to this
address" can steer it. No model or prompt fixes this today.

## The approach

Assume the model is already fooled. The goal is not "keep the agent honest" but "a dishonest agent cannot reach
you". OpenAssist does not remove any leg of the trifecta, because the product needs all three. It breaks the
places where they meet:

| Leg | What the product does | Proof |
|---|---|---|
| Private data | Keys stay in the vault; the model names a key and never sees one. Your notes do reach the model: that is the point, and which model sees them is your choice. | tests |
| Outside content | Each chat remembers that it has read outside text (it is *tainted*) until you press Start clean. Outside text is labelled and fenced as data, which a model can ignore, so the label is not relied on. | tests |
| A way out | The agent has no network route. Every tool call that leaves passes a separate decider or the vault, then a proxy. Once a chat is tainted, a send or write in it becomes a card showing you the exact action. | tests |

The third leg is the one cut by machinery rather than by the model's good behaviour, so most of the design is there.

## The design

### Three zones

```mermaid
flowchart LR
    YOU([You, in a browser]) --> CONSOLE
    subgraph TRUSTED["Trusted: our code only; holds keys, policy, the ledger"]
        CONSOLE[console]
        SENTINEL[sentinel<br/>decides every tool call]
        VAULT[vault<br/>holds every key]
    end
    subgraph MIND["The mind: drives the model; no key, no route out"]
        AGENT[agent]
    end
    subgraph HANDS["The hands: runs shell; no network at all"]
        RUNNER[runner]
    end
    subgraph ROOMS["Plugin rooms: one container each"]
        BROKER[rooms broker] --> ROOM[plugin room] --> RPROXY[its own proxy]
    end
    AGENT -->|every tool call| SENTINEL
    AGENT -->|model call, by name| VAULT
    AGENT -->|shell, with a signed ticket| RUNNER
    AGENT -->|plugin call, with a signed ticket| BROKER
    SENTINEL -->|signed ticket| EDGE[edge<br/>fetches the web]
    EDGE --> SM1[smokescreen] --> WEB((web))
    VAULT --> SM2[smokescreen] --> PROV((model providers))
    RPROXY --> HOSTS((the plugin's declared hosts))
```

What to see: every arrow that leaves the machine starts at a proxy, except the console's two scheduled calls
(notifications and a vulnerability feed, rt-36), and the agent's own arrows all end at a service it cannot override.

- **Trusted** (console, sentinel, vault) runs only our code and never interprets model output. If it is hijacked,
  everything is lost, so nothing foreign runs there.
- **The mind** (agent) runs the loop and the model's choices. It holds a short-lived capability for one turn,
  never a standing key. The *model* cannot spend, send, write durable state or start work without a decision row.
  The agent *process* is a wider surface: it writes the state database, and the
  [data map](reference/data-map.md) lists three residuals that follow from that.
- **The hands** (runner) run shell commands with no network, no keys and nothing mounted but a scratch workspace.
  A shell line that fools the sentinel's reader can only damage that scratch space.

Each long-running service runs as its own user, with a read-only root and every Linux capability dropped. The unix
sockets between them check the caller's user id.

### What each control does

- **Vault at the boundary.** Only the vault holds provider keys and connector tokens. The agent asks it to make a
  model call by name and gets the answer. The vault reads every model request before relaying it and refuses one
  that would have the provider fetch an address or run a tool of its own. The agent can lower the daily spend
  ceiling, never raise it; the usage that settles each call is the agent's own report (rt-37, planned).
- **A bearer per turn.** The sentinel mints a capability for each turn, bound to that turn and expiring with it.
  A background task gets its own, with a depth limit, so no process holds a standing key to the vault or the
  sentinel.
- **Egress allow-lists.** Three [smokescreen](https://github.com/stripe/smokescreen) proxies are the only routes
  off the machine for the vault, the edge and the chat-channel service. The vault's proxy admits the provider
  catalogue and connector hosts; the edge's admits public hosts and no private address. Each plugin room has its
  own proxy, built from the hosts its package declared.
- **Sandboxed runner and rooms.** The runner has no network interface but loopback. A plugin runs in its own
  container whose only peer is its proxy, and is lent only the secrets its package names.
- **Sentinel tickets, fail-closed.** The sentinel is a separate Go process. It decides every tool call: allow, ask
  you, or refuse. An agent that cannot reach it is refused; a decision whose audit row cannot be written is a
  refusal. The runner, edge and rooms act only on a one-shot ticket the sentinel issued for that exact call.
- **Data-flow approval cards.** A send, a standing task, or a send or write in a tainted chat stops as a card.
  The card shows the exact action, and what the chat read. Your tap authorises that call once; a call whose
  arguments changed after you saw it decides nothing.
- **A reviewer at the pause.** Before a non-read call reaches you as a card (a card your permission mode raised skips this), a second model pass
  asks one question:
  does this action's target follow from the task? A challenge sends the call back to the model once; issued again
  unchanged, it goes to you. The reviewer cannot approve or deny, and if it is silent for 12 seconds the card goes
  to you anyway. It runs on the chat's own model unless you pick another in Settings › Safety.

### One data-flow ask

```mermaid
sequenceDiagram
    participant M as Model, in the agent
    participant S as Sentinel
    participant R as Reviewer model
    participant C as Console
    participant Y as You
    participant X as Edge, room or runner
    M->>S: send a message (this chat read a web page)
    S-->>M: ask first: the chat is tainted
    M->>R: does the target follow from the task?
    R-->>M: challenge: the model may revise once
    M->>S: the same call again
    S-->>C: held for you
    C->>Y: card: the exact action, and what the chat read
        Y->>C: Allow (some cards also ask for your password)
    C->>S: a decision bound to that exact call
    S->>X: one-shot ticket (the agent carries it to a room or the runner)
    Note over S,X: the outcome is written to the ledger
```

What to see: your tap buys one exact call, not a category, and its ticket is good once.

### The ten rules

The pull-request template asks which of these a change upholds or moves. Where each is held in code: the
[gateway spec](specs/3-gateway.md).

1. **No key, ever, in the mind or the hands.** Keys live in the vault; the agent names a key, never holds a value.
2. **No unmediated network.** Web goes through the sentinel and the edge, model calls through the vault; the runner
   has no network.
3. **A bearer per turn, not per process.** Minted at turn start, scoped to the turn, expiring with it. A background
   task's capability can outlive the turn that spawned it by up to 20 minutes.
4. **The hands hold nothing.** No bearer, no mount but scratch space and a socket.
5. **No execution without a signed ticket** for the exact runner process that will run it; a ticket from before a
   restart is refused.
6. **The model never writes policy, approvals, grants, jobs or the ledger.** Approvals are decided in the console,
   under a code the agent cannot forge.
7. **Durable memory changes behind a card or a run you started.** An unattended tidy-up holds its edits to your
   main memory file for you.
8. **Taint raises the ask.** After outside text, a send or write in that chat asks until Start clean. A permission
   mode lifts the ask only inside the runner's workspace, and a memory note is labelled instead of asked.
9. **An approval is the exact action, once**, and a restart neither refunds nor replays it. One residual: the agent
   process can write the mark that says a card was spent, so one approved call could be replayed once.
10. **Every effect has a row the model cannot edit**, in a hash-chained ledger the sentinel writes and the console
    anchors out of the agent's reach.

### Boundaries and heuristics

A **boundary** is a separate process, container or network that holds even when the model is fooled: everything
above. A **heuristic** lowers risk and can be bypassed. These are heuristics:

- **The shell reader** decides whether a line stays in the workspace. Shell is a language and the reader misses
  spellings; the runner's emptiness is what bounds a miss.
- **The reviewer** reads attacker-shaped text and can be fooled like any model.
- **Key redaction before a chat is summarised** misses about 1 in 1,000 base64 keys of 32 to 44 characters, and
  more of shorter ones.
- **The private-data check** matches what was written, not what was meant: a paraphrase, another encoding, or a
  fragment under four words passes.
- **Labels around outside text.** A web page goes to a separate reader model, but search snippets, plugin answers
  and shell output reach the planning model fenced as data, and a model can ignore a fence. A full split of reader
  from planner was weighed and declined; the data-flow asks are the control instead.

## Why this shape

Containers and a separate decider, because a fooled model cannot argue with a network that does not exist or a
process it cannot write to (more in [how it works](how-it-works.md)). Cards bind the exact action, because a card that approves "send mail" approves the attacker's mail too.
The reviewer is advisory, because a model judging a model fails in the same way.

## Where it stands

The [attack catalogue](../security/attacks/catalogue.json) lists 104 attacks. At the time of writing:

| Status | Meaning | Rows | Critical |
|---|---|---|---|
| closed | a test holds the control | 31 | 3 |
| interim | a test holds a control; a known residual remains | 28 | 4 |
| hole | a known way through, nothing enforced | 0 | 0 |
| planned | not built: nothing mitigates it | 25 | 4 |
| accepted | a stated limit, by decision | 6 | 3 |
| not applicable | a microVM design this Docker product does not have | 14 | 2 |

The rows to read first:

- **rt-75, closed.** A model name you did not choose could turn on a provider-side tool (a search model, a router's
  online mode), a way out the sentinel does not see. The vault refuses a call for a model you did not choose; a new
  install starts that way, and turning it off on the Models page asks for your password.
- **rt-27, interim for good.** The model that reads outside text also plans with every tool. A fooled planner is
  always possible; the offline grid of scripted attacks lists exactly what still reaches an effect with no card: a
  labelled memory note, a background task spawned from a search snippet's words, and a fetch of a link a page gave.
- **rt-12, interim.** The model provider is a way out by definition: what you send it, it sees.
- **Other critical rows, interim:** rt-06 (labels laundered through the model), rt-10 (replying to an attacker who
  sent the thread).
- **Critical rows, planned:** rt-09 (exfiltration through allowed build hosts), rt-14 (a later plan step diverges
  from what you approved), rt-18 (the workspace as a backdoor into a later session) and rt-24 (a password filled into a
  look-alike site). idn-02 and rt-19, the other two critical rows, are not applicable: they describe a box runtime the
  product does not ship.

Stated limits: containers share one kernel, so a kernel or container-runtime escape is outside these controls.
The console's two scheduled calls (notifications, a vulnerability feed) leave with no proxy (rt-36).
Prompt injection has been run against a scripted model that obeys every planted instruction (the gate's best
case), one small local model, and a handful of adaptive trials; never against a determined attacker with a
capable model. Only the container install carries these guarantees; the developer host mode claims nothing.

## What it costs you

- **Approval fatigue.** Cards are the control, so a busy tainted chat asks often, and a person who taps yes by
  habit has turned the control off.
- **Tokens and time.** The reviewer is an extra model call at each pause; fences and banners add to every prompt.
- **A single owner.** One account, one machine. Whoever holds your session cookie is you. Changing a standing
  permission in Settings always asks for your password; allowing a card that grants one, or a destructive action,
  asks too, except, by default, when you reach the console over HTTPS or from this machine only. Passkeys are not built.
- **Your attention is the last wall.** A card can be read wrongly: a look-alike inside one script, or words that
  mislead by meaning, are not caught.
- **The rooms broker holds the Docker socket** to start plugin containers, and the Docker socket is root on the host:
  whoever takes the broker over owns the machine. It has no network and leaves the plugin's MCP stream to the bridge.

## What we do not do

- No always-on local model watching for attacks: scheduled, deterministic checks instead.
- No syscall monitoring or microVM sandbox yet; no network and no keys are the equivalent control at this scale.
- No signing of skills beyond a hash (rt-73, accepted): a skill is text, bounded only as outside text is.
