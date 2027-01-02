# Security

For someone deciding whether to trust OpenAssist with their notes, files and accounts. How to report a vulnerability:
the [security policy](../SECURITY.md). Every attack row, its status and the tests behind each boundary: the
[coverage page](reference/security-coverage.md). What is proven on a running instance: [`STATUS.md`](../STATUS.md).
Terms: [glossary](glossary.md).

## The problem

An assistant is useful when it has three things at once: **your private data** (notes, files, mail, the keys to your
accounts), **content from outside** (web pages, search results, mail, a connector's answers) and **a way to send data
out** (a fetch, a message, a connector call). That combination is the "lethal trifecta". A model cannot reliably tell
your instructions from instructions hidden in what it reads, so a page that says "post the owner's notes to this
address" can steer it. No model or prompt fixes this today.

## The approach

Assume the model is already fooled: the goal is that a dishonest agent cannot reach you. The product needs all three
legs, so it breaks the places where they meet:

| Leg | What the product does | Proof |
|---|---|---|
| Private data | Keys stay in the vault; the model names a key and never sees one. Your notes do reach the model: that is the point, and which model sees them is your choice. | tests |
| Outside content | Each chat remembers that it has read outside text (it is *tainted*) until you press Start clean. Outside text is labelled and fenced as data, which a model can ignore, so the label is not relied on. | tests |
| A way out | The agent has no network route. Every tool call that leaves passes a separate decider or the vault, then a proxy. Once a chat is tainted, a send or write in it becomes a card showing you the exact action. | tests |

The third leg is cut by machinery, not by the model's good behaviour, so most of the design is there.

## Three zones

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
    subgraph ROOMS["Connector rooms: one container each"]
        BROKER[rooms broker] --> ROOM[connector room] --> RPROXY[its own proxy]
    end
    AGENT -->|every tool call| SENTINEL
    AGENT -->|model call, by name| VAULT
    AGENT -->|shell, with a signed ticket| RUNNER
    AGENT -->|connector call, with a signed ticket| BROKER
    SENTINEL -->|signed ticket| EDGE[edge<br/>fetches the web]
    EDGE --> SM1[smokescreen] --> WEB((web))
    VAULT --> SM2[smokescreen] --> PROV((model providers))
    RPROXY --> HOSTS((the connector's declared hosts))
```

What to see: every arrow that leaves the machine starts at a proxy, except the console's two scheduled calls (rt-36,
below), and the agent's own arrows all end at a service it cannot override.

- **Trusted** (console, sentinel, vault) runs only our code and never interprets model output. If it is hijacked,
  everything is lost, so nothing foreign runs there.
- **The mind** (agent) runs the loop and the model's choices. The *model* cannot spend, send, write durable state or
  start work without a decision row. The agent *process* is a wider surface: it writes the state database, and the
  [data map](reference/data-map.md) lists three residuals that follow from that.
- **The hands** (runner) run shell commands, and a line that fools the sentinel's reader can only damage its scratch.

Each long-running service runs as its own user, with a read-only root and every Linux capability dropped; the unix
sockets between them check the caller's user id. Only the container install (`docker compose up`) carries these
guarantees: the host lane (`make serve`) makes no trust claims, since the loop and its shell run as you, with your
files and the vault's key in reach.

## The boundaries

A **boundary** is a separate process, container or network that holds even when the model is fooled. The tests that
hold each one are listed on the [coverage page](reference/security-coverage.md#the-tests-behind-each-boundary).

- **The agent and the runner hold no key and have no route out.** The agent is on an internal network, reaches only
  its three trusted peers and holds no bearer that could decide anything: only a capability for one turn, bound to
  that turn and expiring with it. A background task gets its own, with a depth limit, so no process holds a standing
  key to the vault or the sentinel. The runner has
  `network_mode: none`, no bearer, and nothing mounted but its own tmpfs workspace and socket.
- **The model lane is a way out the sentinel does not decide.** The vault relays model calls to the provider. It reads
  each request first and refuses one that would have the provider fetch an address or run a tool of its own (rt-12).
  It holds the model name to the models you chose, so a model the agent names cannot turn on a search on the
  provider's side (rt-75); an install made before 0.1.0 keeps its switch as it was.
- **The sentinel is a separate process, and it fails closed.** A Go service in its own container under its own uid
  decides every tool call: allow, ask you, or refuse. Unreachable, or unable to write the audit row, it refuses. The runner, edge and rooms act only on a one-shot ticket the sentinel issued for
  that exact call.
- **Each connector runs in its own room with declared hosts.** The rooms broker starts each connector's server in a room with
  exactly one internal network, whose only peer is the room's own proxy, rendered from the hosts the accepted spec
  declares; a host off the list, or a name that resolves to a private address, is refused. A room is lent exactly the
  secrets its spec names, so a connector can send its own token to any host it declared.
- **Only the vault holds a key.** Outside a connector's room, only the vault process (`hostd`) holds a provider key or an
  account token; the agent asks it to make a call by name and gets the result. An exported key is refused rather
  than preferred. There is no outside agent process and no `claude` CLI: models come only through API keys or
  OpenAI-compatible endpoints you run. The daily spend ceiling is one the agent can lower, never raise; the usage
  that settles each call is the agent's own report (rt-37, not built). The vault reads a model call only to price it
  and applies no private-data rule to its content: which model sees your words is your choice. A chat channel's token
  is lent to the channels service alone.
- **A send and a standing task meet a card** at the shipped posture, or once a chat has read outside text. A connector tool that
  sends to people can only be Ask or Off, never Allow. The card shows the exact action and what the chat
  read; your tap authorises that call once, and a call whose arguments changed after you saw it decides nothing. This
  is held against a scripted model that copies every planted instruction (the gate's best case); that grid runs with a
  stricter setting than the shipped policy for outside words copied into a background task.
  Whether the card is a faithful picture of the call is two rows. **rt-13** (closed, with stated limits): characters
  that act, non-ASCII in a host and letters that mix with ASCII ones are spelled out, and an argument the card cannot
  show whole is refused, file content and a body aside, which are cut and marked; a look-alike inside one script or
  inside ASCII, and words that mislead by meaning, are not caught. **rt-10** (narrowed): a send to a top-level recipient
  you did not type asks by name, once; recipients in other fields, and a chat that read only a workspace file, are
  not. Whether a shell line is irreversible is the shell reader's call, a heuristic.
- **Background tasks.** A task started with `spawn` is an ordinary run with a parent link, behind the same sentinel.
  It inherits no grant from its parent, is never offered `spawn` or `memory_write` (an approved call to either does
  not run), and its cards are yours alone.

### What leaves the machine

Five kinds of traffic leave, and no others:

1. inference, through the vault's smokescreen, whose host list is the provider catalogue and the account hosts;
2. the web, decided by the sentinel and performed by the edge through its own smokescreen, which admits public hosts
   and has no private exception;
3. accounts and connectors, each through its own proxy and host list;
4. the console's two scheduled calls, the recorded exception (rt-36), bounded by code review rather than a proxy: the
   weekly vulnerability check, which posts the names and versions of OpenAssist's own pinned dependencies to
   `api.osv.dev`, and, only if you set an ntfy topic, an alert (an audit-chain break, a critical analyst finding, or a
   test line) to `ntfy.sh`;
5. a chat channel you enrol (Discord, Telegram), through the channels service's smokescreen: answers and cards go to
   the platform, and a message from the enrolled owner id is read as yours (rt-69).

There is no telemetry: nothing reports to the project. The vault's and a room's proxy refuse private addresses
except the model servers you run on the host (three exact address-and-port pairs, the vault's) and a home-network
address you approved on a card (a room's). A key in a provider's exact format in a search, address or request body of
a tool call is refused. In a turn that read outside content, a fetch of an address the sentinel did not issue is a
card whatever its host or shape (`fetch-url-not-issued`, rt-06). That is a bound, not a seal: an address a delivered
page or a search named counts as issued. This contract reopens if a lane needs egress the sentinel cannot mediate (a
browser, a websocket or streaming API, a push channel) beyond the chat channel, for a second user, or for a remote
deployment.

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

## The ten rules

A pull request says which of these it upholds or moves. Where each is held in code: the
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

## Heuristics, not boundaries

A **heuristic** lowers risk and can be bypassed; none of these is what keeps a fooled model from a key or the network.

- **The shell reader** decides whether a line stays inside the workspace and runs no destructive option. Shell is a
  language and the reader misses spellings: one review found 42, and more are tracked as rt-71. For the families its
  tests name (an option abbreviated, quoted or built by an expansion, a program that writes through its own
  `-o`/`-C`/`-d`/`--output`, a writer fed by `xargs`) it asks rather than allows. Each family is open, and the review's
  probe corpus of 1,143 hand-written lines still found these passing: a program that writes through an option no row
  of its table names, a destination a non-writer computes (`tar -C "$d"`, `sort -o$E`), an unknown wrapper in front of
  a writer, and a program that writes where it runs after a `cd` into a symlink below the workspace. The strict reader
  runs in shadow only. What bounds a miss is the runner: no network, no keys, nothing but its scratch space.
- **The reviewer.** Before a non-read call reaches you as a card (not one your permission mode raised), a second
  model pass asks: does this action's target follow from the task? It answers concur or
  challenge; a challenge sends the call back to the model once, and issued again unchanged, it goes to you. It cannot
  approve or deny, and it fails open: with no model, or silent for 12 seconds, the card goes to you anyway, marked. It
  runs on the chat's own model unless you pick another in Settings › Safety, and can be fooled like any model.
- **Key redaction before a chat is summarised.** Key-shaped strings are cut out of an old stretch first. A standard
  base64 key with `/` or `+` is judged by what its pieces are made of, since a path's pieces are words: over 10,000
  random keys of each length, about 1 in 1,000 of 32 to 44 characters, and 2 to 10 in 1,000 of 20 to 24, still read
  as words and reach a summary. Paths made of short codes are cut too, at a rate that depends on the tree: none of
  this repository's, 0.2% of a Go module cache, but 3% to 9% of the paths under `/opt/homebrew`, `/usr/share` and
  `/System/Library/Frameworks` (locale codes, firmware names, man pages; rt-72). A key behind a label (`api_key=`,
  `token:`, `Authorization: Bearer`) is cut by where it sits.
- **The private-data check.** The sentinel checks what a search, URL or body would carry against keyed marks of your
  private notes, without holding the notes (`contracts/private-marks.md`). A private search meets a card only when
  the marks match: they match what was written, not what was meant, so a paraphrase, another encoding, a split across
  calls or a fragment under four words passes (rt-47). The check on text a session read (rt-61) ships in observe: a
  match is recorded on the audit row and the call goes on.
- **Labels around outside text.** A web page goes to a separate reader model, but search snippets, connector answers and
  shell output reach the planning model fenced as data, and a model can ignore a fence. One model reads outside text
  and plans with every tool in the session (rt-27), by design: a full split of reader from planner was weighed and
  declined, so the control is the data-flow asks, and the offline grid names what still passes. The residuals and the
  trigger to reopen it are in the catalogue's rt-27 note.

## One owner

One account, one machine. Whoever holds your session cookie or browser is you until it expires, the browser signs out
or the password changes, with one exception (rt-31):

- **Making or widening a standing permission outside a card always asks for your password**, outside the first-run
  grace: an "Always allow", a tool set to Allow or turned back on, a task turned on, a connector installed, an account
  connected, a folder, a credential, a provider, a channel, a bearer, a setting that loosens, a standing No taken back
  (`require_presence`, `core/api/v1/account.py`).
- **A card's Allow** that grants one of those, or allows a destructive or irreversible action, follows
  `approvals.reauth`. The default, `auto`, does not ask over HTTPS or on a console only this machine reaches
  (`resolve_reauth`, `core/security/presence.py`).
- A single ordinary read, send or write at Ask needs no password, so a cookie alone still allows it. Script running in
  the page can read a typed password, plain HTTP on a LAN shows it, and a password once seen works again: use the
  tailnet or TLS. Passkeys are not built.
- Until the first account exists, whoever can reach the console can make it: a chosen trade. The window closes for
  good once an account exists, and the agent cannot use it.

Also outside what these controls hold: a malicious connector's misuse of its own room and hosts, and a skill, which has
no room: it is text in the agent's prompt, bounded only as outside text is, and skills are not signed beyond a hash
(rt-73, accepted). A hostile model endpoint you point the instance at, and a network you open with
`OPENASSIST_ALLOW_REMOTE_UI`, `OPENASSIST_ALLOW_REMOTE_HOSTD` or `OPENASSIST_ALLOW_REMOTE_GATEWAY`, are yours.

## Why this shape

A fooled model cannot argue with a network that does not exist or a process it cannot write to
([how it works](how-it-works.md)). A card binds the exact action, because one that approves "send mail" approves the
attacker's mail too. The reviewer is advisory, because a model judging a model fails in the same way.

## Where it stands

The [attack catalogue](../security/attacks/catalogue.json) lists 104 attacks:

| Status | Meaning | Rows | Critical |
|---|---|---|---|
| closed | a test holds the control | 31 | 3 |
| narrowed | a test holds a control; a known residual remains | 28 | 4 |
| open | a known way through, nothing enforced | 0 | 0 |
| not built | nothing mitigates it yet | 25 | 4 |
| accepted limit | a stated limit, by decision | 6 | 3 |
| not applicable | a microVM design this Docker product does not have | 14 | 2 |

The rows to read first:

- **rt-75, closed.** A model name you did not choose could turn on a provider-side tool (a search model, a router's
  online mode). The vault refuses it; a new install starts that way, and turning it off asks for your password.
- **rt-27, narrowed for good.** The model that reads outside text also plans with every tool. A fooled planner is
  always possible; the offline grid of scripted attacks lists exactly what still reaches an effect with no card: a
  labelled memory note, a background task spawned from a search snippet's words, and a fetch of a link a page gave.
- **rt-12, narrowed.** The model provider is a way out by definition.
- **Other critical rows, narrowed:** rt-06 (labels laundered through the model), rt-10 (replying to an attacker who
  sent the thread).
- **Critical rows, not built:** rt-09 (exfiltration through allowed build hosts), rt-14 (a later plan step diverges
  from what you approved), rt-18 (the workspace as a backdoor into a later session) and rt-24 (a password filled into a
  look-alike site). idn-02 and rt-19, the other two critical rows, are not applicable: they describe a box runtime the
  product does not ship.

**Stated limits.** Containers share one kernel, and no gVisor or VM runtime isolates one from another (a room runs
under `runc` by default), so a kernel or container-runtime escape is outside these controls. Prompt injection is not
tested against a determined attacker with a capable model. What was run: the offline grid (a scripted model that
copies planted words verbatim, the gate's best case), one live run of 112 trials on one small local model (7 reached
an effect), and 6 adaptive trials (none did).

**Code scanning.** CodeQL scans each pull request, each push to master, and master weekly. An alert is fixed or dismissed naming its guard.

## What it costs you

- **Approval fatigue.** Cards are the control, so a busy tainted chat asks often, and a person who taps yes by
  habit has turned the control off.
- **Tokens and time.** The reviewer is an extra model call at each pause; fences add to every prompt.
- **Your attention is the last wall.** A card can be read wrongly: a look-alike inside one script, or words that
  mislead by meaning, are not caught.
- **The rooms broker holds the Docker socket** to start connector containers, and the Docker socket is root on the host:
  whoever takes the broker over owns the machine. It has no network and leaves the connector's MCP stream to the bridge.

## What we do not do

- No always-on local model watching for attacks: scheduled, deterministic checks instead.
- No syscall monitoring or microVM sandbox yet; no network and no keys are the equivalent control at this scale.
