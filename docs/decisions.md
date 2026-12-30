# Decisions

Why OpenAssist is built this way, what each choice costs, and what would change it. [How it works](how-it-works.md)
shows the parts; the [security model](security.md) has the rules.

## The problem this page solves

Each decision names its reason and its price, so a change argues with the reason. It is reopened only by its written
trigger, never by quietly working around it.

## The design's decisions

The numbers are stable: code and docs cite them.

| # | Decision | Why | What it costs | When to reopen |
|---|---|---|---|---|
| 1 | **Separate processes, and a sentinel written in Go.** The console, agent, sentinel, vault, runner and edge stay separate; the sentinel stays its own program. | A trust boundary is a process. A check in the model's own process can be patched by code the model influences. | Two languages, more containers, socket calls on every tool call. | Never for the split. |
| 2 | **Adopt before build.** Official provider SDKs, the `mcp` client, `httpx`, smokescreen, the Docker SDK, Playwright. No hand-written HTTP client a library provides; no port of working code to another language. | Maintained libraries carry fixes we would miss; a port is a second copy of every bug. | We inherit their weight and must trust their supply chain. | A library stops being maintained, or cannot do what a wall needs. |
| 3 | **The model call goes through the vault.** The agent's SDK points at the vault with a one-turn credential; the vault reserves the cost, swaps in the real key and streams the reply back. A daily ceiling fails closed. | The agent never holds a key, and spend is checked before money leaves. | Cost is settled from the usage the agent reports, so the ceiling is close, not exact, and a hijacked agent could under-report (rt-37). The provider's console stays the hard cap. | A provider whose SDK cannot be pointed at another address. |
| 4 | **Secrets by class.** API keys and sign-in refresh tokens stay in the vault. A connector's room gets a short-lived access token at each start. A website password is typed into the page inside the browser's room and struck from every answer. | The raw secret is never in the model's reach, and each class gets the narrowest form that still works. | More moving parts per secret type. Short-lived SSH certificates and single-use payment cards are **not built**. | A new class of secret. |
| 5 | **Rent the mechanism, own the policy.** The loop's rules, compaction, memory, scheduler, routing and cost accounting are ours. A named seam lets an agent framework be trialled against the loop. | Control flow you do not own cannot be evaluated or instrumented where safety needs it. | We maintain a loop that frameworks give for free. The framework trial is **not run**. | A framework beats ours on cached tokens with the same walls. |
| 6 | **Helpers read what is untrusted.** A web page is read by a reader model with no tools, memory or persona, and the main model gets only its short answer. Connector output can go to a reader helper the same way, or is fenced as data. Search results arrive as snippets marked as data. Not everything has a reader and planner. | Raw outside text reaching the planner is the main injection path; a full split doubles every turn's cost. | A model call per page read. The planner still sees outside text in snippets and answers: the control is the [data-flow asks](how-it-works.md#how-a-call-is-decided). | A live test with a capable model reaches a send, a spend or a private-data search with no card: then split the page reader for that carrier. |
| 7 | **One workload spec.** Every connector and its room are described by one schema: identity and digest, trust, isolation, tools, hosts, files, secret names, what is irreversible. It is derived from the connector's manifest and shown to you as a card. A child may only narrow it. | One shape means one checker and one card, and nothing can widen what you approved. | A connector cannot express a need the schema lacks. | A real connector needs a field the schema lacks. |
| 8 | **Every MCP server runs in a room**, reached through the `mcp` client. | A connector is somebody else's code. | A container per connector: memory and start-up time. | Never. |
| 9 | **Memory is Markdown files; the index is derived.** The agent reaches memory through one interface: a bounded digest at the start of a turn, or a search on demand. | Files are what a person can read, edit and back up; one door is one place to refuse a secret or a tainted claim. | Searches are slower than a database-first design, and the index must be rebuilt after hand edits. | Never for the medium. |
| 10 | **Memory use is measured and reported, not designed around.** No feature is cut or merged just to save RAM. | Guessing at RAM gives the wrong cuts. | The install is heavy (about 4 GiB of Docker memory). | A target host class cannot run it. |
| 11 | **Order of work.** Retired. | | | |
| 12 | **Models come as API keys or as OpenAI-compatible endpoints you run.** A local Ollama, LM Studio, a router over free tiers or a bridge over your own subscription is a catalog row or a custom endpoint: you give its address and key and approve its host on a card. No borrowed agent binary runs here, and every tool call still answers to the sentinel. | You pick the model; the loop, the tools and the approvals stay ours whatever answers. | A bridge over a consumer subscription is your risk: the providers' terms limit it. We do not ship, start, recommend or turn one on. A free endpoint's own usage cap is not tracked. | A provider offers a supported path for subscription credentials. |
| 13 | **Four permission modes: Manual, Accept edits, Plan, Auto.** No bypass mode and no model that decides whether to ask. New chats start in Accept edits. You can widen a chat's mode; a turn can only narrow it. Manual asks before any shell line that does more than read. | You choose how often you are asked, and the rules that guard what leaves the machine never depend on the mode. | A mode changes asks only inside the workspace: Auto still asks for what leaves it or the machine, so it is not hands-free. | Never for "no bypass". |

## Written triggers, not built

- **A micro-VM runner** behind the sandbox's seam, when a Linux host with KVM runs hostile workloads.
- **A split page reader** for one kind of content, on the trigger in decision 6.

## Decisions each part holds

Each belongs to one part; see its spec.

| Part | Decision | Why | What it costs |
|---|---|---|---|
| Model lane | **A provider's own SDK is the wire; a price list is only a price list.** A provider move is a catalog row, never a framework migration. | No framework between us and the provider. | We write each provider's dialect, including how to turn thinking off. |
| Model lane | **One cost number:** tokens times what the model that ran them charges. A model on this machine costs 0; subscriptions are not modelled. | One number you can compare. | A flat-rate plan shows as free. |
| Model lane | **The run budget counts spend across the whole run**, including the context re-sent every turn. | A budget that counts only new text lies. | Long chats hit the budget sooner. |
| Tools | **No second pipeline.** A preset is data, never code; nothing may own its own loop and issue its own tool calls. | A second pipeline is a second place a call can escape the gateway. | Integrations that ship their own agent loop cannot be used as they are. |
| Tools, skills | **A skill runs only because somebody enabled it.** Installing is not enabling; the verdict is pinned to the exact bytes; a skill's scripts do not run. | Trust the content, not the publisher. | Skills that need their scripts do not work. |
| Gateway | **Every loosening is written down with the trigger that tightens it again.** | An undocumented loosening cannot be told from a bug. | A longer catalogue to keep. |
| Gateway | **One global rule set for every run.** A notes folder is a folder and a view, never a rule scope. | The model does the filing, so a rule scoped by folder is a rule the model picks. | No per-project permissions. |
| Gateway | **What stays on the machine flows with a record; what leaves stops.** A decision whose audit row cannot be written is refused. | Your attention is spent where harm can leave. | Local writes rely on the record, not on a card. |
| Gateway | **A background task gets no consent it was not given.** An approval belongs to the run it was tapped in. | A task's brief was written by a model and may carry page text. | Tasks ask again for what their chat already allowed. |
| Loop | **The loop is ours, and there is exactly one pipeline.** The web API, the OpenAI-compatible endpoint and the CLI all call the same path. | No face can skip the router, the caps or the gateway. | Every new face fits that path. |
| Loop | **Context is curated, not dumped.** The loop gets a bounded digest of memory, never the folder. | Token cost and injection surface both grow with what is pasted in. | The model can miss a note the digest left out until it searches. |
| Memory | **One way in for every write**, so the secret-shape refusal and the source check cannot be routed around. | A new caller cannot forget the check. | Every writer goes through one narrow door. |
| Connectors | **A room gets exactly what its spec names**, and the broker trusts nothing the console or agent computed: it re-reads and re-checks at every start. | The worst a bad connector can do is misuse its own grant. | Slower room starts. |
| Connectors | **Every room start and every call is ticketed** for its exact spec or exact arguments. | A fooled agent cannot start a room with another connector's secret or replay an approved call with new arguments. | A signature check per call. |
| Connectors | **The MCP parser is its own process**, apart from the one holding the Docker socket. | A parser bug should not be one step from the host. | One more container. |
| Connectors | **Install and update are always your tap**, never the agent's proposal. Unreviewed code runs once before the card, in a room with no host, secret or folder, because the card needs the real tool list. | You decide what code arrives. | That first run is the one time unreviewed code runs before you see it. |
| Connectors | **No connector of our own where a community server exists.** | Our time goes to the walls, not to rewriting integrations. | We depend on community servers' quality. |
| Interface | **Vite and React, with headless dependencies and one charting library;** no styled component library. | A library's own palette escapes the colour lint, and each dependency is recorded with its reason. | Hand-drawn icons and more front-end code. |
| Interface | **A control's accessible name is a safety property.** | A button that sends something and cannot be named cannot be approved with confidence. | Stricter UI review. |
| Channels | **Only the enrolled owner is obeyed, by id, in enrolled places; enrolment is done only from the signed-in browser.** | Display names are spoofable; the browser is where you proved who you are. | Approvals from a chat app are **not built**: you approve in the browser. |
| Update | **Wait for idle, then go ahead after 10 minutes** (`--now` skips). | A restart should not cost a turn. | Up to ten minutes. |
| Connectors | **One On/Off switch; On restores each tool's posture. A read-only claim counts only where the checked list vouches.** | One control; a stranger's label is no check. | An Allow that needed your password asks again; more cards in tainted chats. |
| Channels | **No Pause that keeps the token** (Remove, paste again). **A Telegram album is one turn** (1.5 s quiet, 5 s cap). | One way to stop an app; photos sent together are one ask. | Paste the token again; an album is up to 5 s late. |

## Alternatives

For breadth or a different shape, look at:

- [Hermes Agent](https://github.com/NousResearch/hermes-agent) and [OpenClaw](https://github.com/openclaw/openclaw): many chat platforms, plugin catalogs.
- [NanoClaw](https://github.com/nanocoai/nanoclaw): a container per session, keys kept out of the agent.
- [IronClaw](https://github.com/nearai/ironclaw): a WASM sandbox for tools.
- [Claude Code](https://github.com/anthropics/claude-code) and [Codex CLI](https://github.com/openai/codex): built for code.
- [Open WebUI](https://github.com/open-webui/open-webui) and [LibreChat](https://github.com/LibreChat-AI/LibreChat): chat for several people.

## Where the old decision records went

Some code comments cite `ADR-nnn`. This table names the page that covers each record's subject.

| Record | Subject now covered by |
|---|---|
| 001 the brain · 011 hybrid retrieval · 014 cross-brain retrieval · 017 brains are data · 018 the open brain · 032 the memory provider seam | [5 · Memory](specs/5-memory.md) |
| 004 presets are data · 007 connector architecture · 012 voice capture | [2 · Tools](specs/2-tools.md) |
| 010 security backwards · 016 where the agent runs · 019 loopback and self-state · 031 retire the lever, keep the rails | [3 · Gateway](specs/3-gateway.md) |
| 015 budget cap counts spend · 020 the model client stays ours (superseded by the vault's forwarder) · 024 two lanes to the model · 033 one cost number · 034 the user picks the model | [1 · Model lane](specs/1-model-lane.md) |
| 002 no-build UI · 006 React front end · 008 instances and profiles · 009 headless dependencies | [6 · Interface](specs/6-interface.md) |
| 021 vendor registry · 023 third-party instruments · 030 a package not a checkout | [Maintainers](maintainers/README.md), "Rules that bind the repository" |
