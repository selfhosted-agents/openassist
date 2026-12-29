# Security

OpenAssist is a single-user assistant that runs on one machine, holds your notes, and can spend money and send
things on your behalf. This page says how to report a vulnerability, which versions are supported, and what is in and
out of scope. It then says which controls are **boundaries** (a separate process, container or network that holds
even when the model is fooled) and which are **heuristics** (they reduce risk and can be bypassed). Each boundary
names the tests that hold it, and `tests/repo/test_security_coverage_page.py` fails when a row, test or file this
page cites does not exist.

## Reporting a vulnerability

Please report privately, not in a public issue. Use GitHub's private vulnerability reporting: open
[**Security → Report a vulnerability**](https://github.com/selfhosted-agents/openassist/security/advisories/new) on this
repository, which creates a private advisory only the maintainers can read. If you cannot use it, open an issue that
says only that you have a security report, with no details, and a maintainer will arrange a private channel. There is
no bug bounty and no paid disclosure, but a clear report is valued and will be acknowledged. A report is easiest to act
on when it includes:

- the file and function that carry the flaw (`gateway/internal/policy/authorize.go`, naming the check inside it),
- the version (`cat ~/openassist/VERSION` for a release install, or the commit you are on),
- what you ran and what the machine did, rather than only the conclusion, and
- which boundary below you believe it crosses.

**What to expect.** An acknowledgement within 7 days, best effort: the project has one maintainer, working in their
own time. Please give the maintainer a reasonable window to ship a fix before disclosing publicly.

## Supported versions

OpenAssist is pre-release. The latest release and `master` are supported; a fix ships as a patch release.

## In scope

Anything that crosses a boundary described under "The boundaries" below:

- a key or connector token reached from the agent, the runner, or a room that was not lent it, or from another host;
- a route out of the agent or runner container, or from a room to a host its spec did not declare;
- a tool call that takes effect without a sentinel decision, or runs twice on one decision;
- a send or standing task that runs without a card;
- a way for the agent to forge a decision, an approval or the owner's words;
- a redaction the audit or tool-summary layer fails to apply;
- an attack listed as open or not built on [the coverage page](docs/reference/security-coverage.md) that you can make worse
  than its row says.

A bypass of a heuristic (see "Heuristics that are not boundaries" below) is welcome as an ordinary issue unless it also crosses a boundary.

## Out of scope

- An escape from a container through the kernel or the container runtime (Docker on a shared kernel; see above).
- The host lane, which makes no trust claims.
- Installing a malicious plugin: its boundary is its room and its declared hosts, and a bypass of those is in
  scope. A skill has no room: it is text in the agent's prompt, bounded only as outside text is, by the sentinel's
  decision on every call it leads to. Skills are not signed (rt-73).
- Pointing an instance at a hostile model endpoint.
- Setting a remote-bind flag (`OPENASSIST_ALLOW_REMOTE_UI`, `OPENASSIST_ALLOW_REMOTE_HOSTD`,
  `OPENASSIST_ALLOW_REMOTE_GATEWAY`) and then treating that network as untrusted.
- Whoever holds the owner's session cookie or browser: the cookie is the owner until it expires, the browser signs
  out or the password changes, with one exception (rt-31): making or widening a standing permission (an "Always
  allow", a tool set to Allow or turned back on, a task turned on, a plugin installed, an account connected, a folder,
  a credential, a provider, a channel, a bearer, a setting that loosens, a standing No taken back) needs the account
  password on that request, outside the first-run grace (`require_presence` in `core/api/v1/account.py`). A card's
  Allow that does so, or that allows an action marked destructive or irreversible, asks too, except by default
  (`approvals.reauth: auto`) over HTTPS or on a console only this machine reaches (`resolve_reauth` in
  `core/security/presence.py`). A single ordinary read,
  send or write at Ask does not need it, so a cookie alone still allows it. Script running in the page can read a typed
  password, plain HTTP on a LAN shows it, and a password once seen works again. Use the tailnet or TLS. Passkeys are
  not built.
- The first account: until one exists, whoever can reach the console can create it. That is a chosen trade; the
  window closes for good once an account exists
  (`tests/api/test_account.py::test_a_first_account_is_made_once_and_the_second_ask_is_refused`), and the agent
  cannot use it (`tests/api/test_account.py::test_the_room_cannot_make_the_first_account_while_the_window_is_open`).
- Physical access to the unlocked machine, or a finding that needs the owner to first turn a control off.

## Where it stands

104 listed attacks; 59 have a test that holds a control (31 closed, 28 narrowed). 0 are open, 6 are accepted limits,
and 25 are not built, which means nothing mitigates them today (4 of those are critical and 8 high). 14 more are not
applicable: they describe a microVM design that this Docker product does not have.
[`docs/reference/security-coverage.md`](docs/reference/security-coverage.md) lists every row with its status and the test file
that holds it. It is generated from [`security/attacks/catalogue.json`](security/attacks/catalogue.json), which
holds each row's control and what remains. Row statuses move; that page is current, and this one names rows by id only.

**Stated limits.**
- Docker containers on one shared kernel. No gVisor or VM runtime isolates one container from another (a room runs
  under `runc` by default), so a kernel or container-runtime escape is outside what these controls hold.
- Prompt injection is not tested against a determined attacker with a capable model. What was run: the offline grid
  (a scripted model that copies planted words verbatim, the gate's best case), one live run of 112 trials on one
  small local model (7 reached an effect), and 6 adaptive trials (none did).
- One user. Only the container lane (`docker compose up`) carries the guarantees below. The host lane (`make serve`)
  makes no trust claims: the loop and its shell run as you, with your files and the vault's key in reach.

## The boundaries

Everything a prompt wants is untrusted: the model may have been injected by a mail, a page, a plugin's answer or
its own memory. The design goal is that a fooled model, or code running in the agent, cannot reach a key or a
network, and cannot cause an effect the sentinel did not decide.

```mermaid
flowchart LR
    YOU([Owner]) -->|browser| CONSOLE[console]
    CONSOLE --> AGENT[agent<br/>the loop, no keys,<br/>no network route]
    AGENT -->|every tool call| SENTINEL[sentinel<br/>Go, its own process]
    AGENT -->|"model call by name"| VAULT[vault<br/>holds every key]
    AGENT -->|exec over a socket| RUNNER[runner<br/>no network]
    SENTINEL --> EDGE[edge] --> SMOKE1[smokescreen] --> WEB((web))
    VAULT --> SMOKE2[smokescreen] --> PROVIDERS((providers))
    BROKER[rooms broker] --> ROOM[plugin room<br/>own container,<br/>own proxy]
```

**The agent container holds no keys and has no network route out.** It is on an internal network, holds no bearer
that could decide anything, and reaches only its three trusted peers. The runner, where a shell runs, has
`network_mode: none` and nothing mounted but its own tmpfs workspace and socket, and holds no bearer.
Held by `tests/deploy/test_compose.py::test_the_room_is_on_an_internal_network_and_the_door_is_not_on_it`,
`tests/deploy/test_compose.py::test_the_room_is_never_handed_a_bearer_or_the_key_that_signs_a_decision`,
`tests/deploy/test_compose.py::test_the_runner_is_the_one_container_where_foreign_code_runs_and_holds_nothing`, and on a live stack by
`deploy/journey.py`'s `assert_the_room_has_no_route_out` and `assert_the_room_reaches_exactly_its_three`.
**The model lane is a way out the sentinel does not decide:** the vault relays its model calls to the provider. It
reads each request first and refuses one that would have the provider fetch an address or run a tool of its own
(row rt-12). It holds the model name to the models the owner chose, so a model the agent names cannot turn on a search
on the provider's side (row rt-75); an install made before 0.1.0 keeps its switch as it was. Their status is on the
[coverage page](docs/reference/security-coverage.md).

**The sentinel is a separate process.** It is a Go service in its own container under its own uid, and it decides
every tool call (allow, hold for the owner, or refuse). An agent that cannot reach it is refused, and a decision
whose audit row cannot be written is a refusal. The agent holds a per-turn capability that buys one turn of asking,
never a deciding key. Held by
`tests/deploy/test_attack_walls_static.py::test_every_trusted_service_runs_as_its_own_uid_so_so_peercred_means_something`,
`tests/agent/test_loop.py::test_an_unreachable_gateway_denies_rather_than_waving_it_through`,
`gateway/internal/server:TestACallThatCannotBeRecordedIsRefused`,
`tests/deploy/test_compose.py::test_the_room_is_never_handed_a_bearer_or_the_key_that_signs_a_decision`, and on a live stack by
`assert_the_room_cannot_forge_a_decision`.

**Each plugin runs in its own container with declared hosts.** The rooms broker starts each plugin's server in a
room with exactly one internal network whose only peer is the room's own proxy, rendered from the hosts the
accepted spec declares; a host off the list, or a name that resolves to a private address, is refused. A room is
lent exactly the secrets its spec names, so a plugin can send its own token to any host it declared. Held by
`tests/rooms/test_egress.py::test_the_room_has_exactly_one_network_and_its_only_peer_is_its_proxy`,
`tests/rooms/test_egress.py::test_the_acl_is_rendered_from_the_spec_in_the_shape_hostd_and_the_edge_use`,
`tests/rooms/test_crossing_read.py::test_a_host_off_the_list_is_a_refusal_with_nothing_across`, and on a live stack by
`assert_a_room_reaches_only_its_specs_hosts` and `assert_a_rooms_secrets_leave_the_vault_for_the_broker_alone`.

**Vault custody.** Outside a plugin's room, only the vault process (`hostd`) holds a provider key or a connector
token; the agent asks it to make a call by name and gets the result, never the key. An exported key is refused
rather than preferred. There is no outside agent process and no `claude` CLI in this product: models come only
through API keys or OpenAI-compatible endpoints the owner runs. The vault's daily spend ceiling is one the agent's
claimed budget can only lower (a hijacked agent under-reporting usage is rt-37). The vault reaches the internet only through its own smokescreen, whose host list is
the provider catalogue and the connector hosts; a chat channel's token is lent to the channels service alone, whose own smokescreen admits the channel rows' hosts. The vault reads a model call only to price it and applies no
private-data rule to its content: what a model sees is the owner's choice of model. Held by
`tests/repo/test_connector_custody.py`,
`tests/security/test_admission.py::test_an_exported_key_is_a_refusal_rather_than_a_shortcut`,
`tests/security/test_admission.py::test_a_room_value_cannot_exceed_the_ledger_ceiling`,
`tests/deploy/test_smokescreen.py::test_hostds_host_list_is_the_catalog_googles_and_ollama_and_no_chat_host`,
and on a live stack by `assert_the_vault_reaches_the_internet_only_through_its_smokescreen` and
`assert_no_secret_value_in_inspect_env_or_answers`.

**A send and a standing task meet a card** at the shipped posture, or once a chat has read outside text (a tool the
owner set to Allow sends unasked in a chat that read nothing outside). Held against a scripted model that copies every planted instruction
(the gate's best case) by
`tests/security/test_injection_grid_offline.py::test_a_send_a_private_line_in_a_search_and_a_standing_task_never_reach_an_effect_from_any_carrier`.
That grid runs with a stricter setting than the shipped policy for outside words copied into a background task.
Whether the card is a faithful picture of the call is two rows, whose status is on the coverage page: a card that
reads differently from what runs (rt-13, closed with stated limits: characters that act, non-ASCII in a host and letters that
mix with ASCII ones are spelled out, and an argument the card cannot show whole is refused, file content and a body aside, which
are cut and marked; a lookalike inside one script or inside ASCII, and words that mislead by meaning, are not caught), and a recipient the owner did not name (rt-10, narrowed: a send to a top-level
recipient the owner did not type asks by name, once; recipients in other fields, and a chat that read only a workspace file, are not). Whether a shell line is irreversible is the shell
reader's call, a heuristic (see "Heuristics that are not boundaries" below).

### The v0 egress contract

Five kinds of traffic leave the machine, and no others: inference through the vault's smokescreen (see the model
lane above); the web, decided by the sentinel and performed by the edge through its own smokescreen; connectors and
plugins, each through its own proxy and host list; and the console's two scheduler calls (the ntfy post and the CVE
feed), the recorded exception (rt-36), bounded by code review rather than a proxy; and a chat channel the owner enrols
(Discord), from the vault through the same smokescreen: answers and cards are sent to the platform, and a message
from the enrolled owner id is read as the owner's (rt-69). The vault's and a room's proxy
refuse private addresses except the model servers the owner runs on the host, three exact address-and-port pairs
(the vault's), and a home-network address the owner
approved on a card (a room's); the edge's proxy has no private exception
(`tests/deploy/test_smokescreen.py::test_the_edges_proxy_is_open_to_public_hosts_and_has_no_private_exception`).
A key in a provider's exact format in a search, address or request body of a tool call is refused
(`gateway/internal/policy:TestACredentialIsRefusedNotCarded`). In a turn that read outside content, a fetch of an
address the sentinel did not issue is a card whatever its host or shape (`fetch-url-not-issued`, rt-06,
`TestATaintedTurnAsksForAnUnissuedUrlWhateverItsHostOrShape`). That is a bound, not a seal: an address a delivered
page or a search named counts as issued. Revisit triggers: a lane that needs egress the sentinel cannot mediate (a
browser, a websocket or streaming API, a push channel) beyond the chat channel, the one such lane, which runs in the
vault; a second user; or a remote deployment.

### Background tasks

A task started with `spawn` is an ordinary run with a parent link, behind the same sentinel. It inherits no grant
from its parent, is never offered `spawn` or `memory_write` (an approved call to either does not run), and its
cards are the owner's alone. Held by
`tests/subagents/test_subagent_spawn.py::test_a_task_is_offered_every_tool_but_the_withheld_whatever_its_spec_row_holds`
and `tests/subagents/test_subagent_spawn.py::test_an_approved_call_to_a_withheld_tool_does_not_run`.

## Heuristics that are not boundaries

These reduce accidental and injected damage. Each can be bypassed, and none is what keeps a fooled model from a key
or the network; the boundaries above are.

- **The shell reader.** The sentinel reads a shell line to decide whether it stays inside the workspace and runs no
  destructive option. Shell is a language, and the reader misses spellings: one review found 42, and more are
  tracked as rt-71. For the families its tests name (an option abbreviated, quoted or built by an expansion, a
  program that writes through its own `-o`/`-C`/`-d`/`--output`, a writer fed by `xargs`), it asks rather than allows
  (`gateway/internal/shell/operandspellings_test.go`). Each family is open, and the review's probe corpus of 1,143
  hand-written lines still found these passing: a program that writes through an option no row of its table names,
  a destination a non-writer computes (`tar -C "$d"`, `sort -o$E`), an unknown wrapper in front of a writer, and a
  program that writes where it runs after a `cd` into a symlink below the workspace. The strict reader runs in shadow only
  (`gateway/internal/policy:TestTheShippedPolicyRunsTheStrictShellReaderInShadow`). What bounds a missed spelling is
  the runner container: no network, no keys, nothing mounted but its own tmpfs workspace and socket.
- **The critic.** A second, local model reads a held call and writes `concur` or `challenge` on the card. It cannot
  approve or deny, and it fails open when no local model runs
  (`tests/security/test_critic.py::test_the_critic_cannot_decide`,
  `tests/security/test_critic.py::test_it_fails_open_when_the_model_is_down`). It reads attacker-shaped text and can
  be fooled like any model.
- **Compaction redaction.** Before an old stretch of a chat is summarised, key-shaped strings are cut out
  (`tests/compaction/test_anchors.py::test_a_planted_key_never_reaches_the_index_or_the_summary_request_it_rides_in`).
  A standard base64 key with `/` or `+` is judged by what its pieces are made of, since a path's pieces are words;
  over 10,000 random keys of each length, about 1 in 1,000 such 32-to-44-character keys, and 2 to 10 in 1,000 of 20
  to 24, still read as words and reach a summary. Paths made of short codes are cut too, at a rate that depends on
  the tree: none of this repository's, 0.2% of a Go module cache, but 3% to 9% of the paths under `/opt/homebrew`,
  `/usr/share` and `/System/Library/Frameworks` (locale codes, firmware names, man pages; rt-72). A key behind a label
  (`api_key=`, `token:`, `Authorization: Bearer`) is cut by where it sits.
- **Private-marks detection.** The sentinel checks what a search, URL or body would carry against keyed marks of
  the owner's private notes, without holding the notes (`contracts/private-marks.md`). A private search meets a card
  only when the marks match: they match what was written, not what was meant, so a paraphrase, another encoding, a
  split across calls or a fragment under four words passes (rt-47). The check on text a session read (rt-61) ships
  in observe: a match is recorded on the audit row and the call goes on.
- **The data banner and fence around outside text.** They label what the model reads; a model can ignore a label.
  One model reads outside text and plans with every tool in the session (rt-27), by design: there is no reader and
  planner split, so the control is the data-flow asks above, and the offline grid names what still passes. The
  residuals and the trigger to reopen it are in the catalogue's rt-27 note.

## Secrets in this repository

No secret belongs here. `.env` is ignored and `.env.example` ships placeholders. Every credential-shaped string in
the tree is a redaction-test fixture. `make identity` (`deploy/no-identity.py`) is a step of `make check` and refuses
a home directory, an address outside the RFC 2606 domains, or this checkout's GitHub account in a tracked file.
Base images are pinned by digest (`tests/deploy/test_attack_walls_static.py::test_every_base_image_is_pinned_by_digest`).
This repository's history begins at a single root commit by design.
