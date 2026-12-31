# Status — what is proven

OpenAssist is a self-hosted assistant: an agent loop that reads your files, searches the web, uses connectors
(MCP servers), keeps notes it can search, and pauses for you before anything irreversible. How it runs:
[`docs/how-it-works.md`](docs/how-it-works.md).

Each feature has one proof level, as of the first public release (December 2026): **live** (used on a running instance
by the maintainer), **tests** (automated tests only) or **no** (not working yet).

| Feature | Proof | Limit |
|---|---|---|
| Chat with Claude through an OpenAI-compatible adapter, streamed | live | Some answers come back doubled, from the adapter |
| Read a file and summarise it | live | |
| Web search, with the source | live | |
| Multi-step plan | live | Slow to start |
| Remember a fact, recall it in a new chat | live | An unmarked yes/no question can be saved as a fact |
| Follow-up, recovery from a tool error, long answer | live | |
| Approval card, with the password for standing permissions | live | Not re-walked since the modes became Manual, Accept edits, Plan and Auto |
| First-run wizard, with a model on this machine | live | The FreeLLMAPI and custom-endpoint rows are finished on Models, not in the wizard |
| First install on a clean Linux VM | live | From source |
| Install from a release on macOS (Apple silicon, Docker Desktop) | live | Windows through WSL2 is community-tested, not walked by the maintainer ([steps](docs/get-started/install.md#on-windows-community-tested)) |
| Phone layout | live | |
| Backup | live | A restore has not been tried live |
| "What did I do last week" | tests | Failed live; the fix is not re-walked |
| Second check on a file create | tests | Flagged correct creates live; the fix is not re-walked |
| Connectors from a package URL or the MCP Registry | tests | No outside author has tried it |
| Connectors from a pasted `npx`, `uvx` or `docker run` line, or an `mcpServers` block | tests | Never tried live; its room starts with no host or folder, every tool on Ask |
| Discord channel | tests | Never connected live; approvals are given in the browser only |
| Telegram channel | tests | Never connected live (no real token); DMs only; approvals are given in the browser only |
| Mail and calendar, through the Google Workspace connector | tests | Never signed in live; this build ships no Google client, so you register your own ([setup](docs/manual/connectors.md)) |
| Reach the console from a phone or another machine (Tailscale, SSH tunnel, TLS proxy) | tests | The host check and cookie flags are tested; never walked on a real tailnet |
| The agent holds no key and has no route out; shell commands have no network | tests | rt-12 (critical) is narrowed, not closed; the boundary is Docker on a shared kernel. `tests/deploy/test_compose.py` |
| Every tool call passes the sentinel, which fails closed | tests | rt-27 is interim by design (data-flow asks are the control; reopen trigger in its catalogue note): see the [coverage page](docs/reference/security-coverage.md). `tests/agent/test_loop.py` |
| Connector rooms reach only their declared hosts | tests | rt-57 is narrowed, not closed. `tests/rooms/test_egress.py` |
| A send or write asks after outside text is read | tests | A scripted model only; never seen live |
| Write into a read-only folder | no | The "Allow changes" button shows, but nobody has finished it end to end |
| A free or local model as the chat model | live | Too slow for daily use |

## Not yet

- A light install: twelve long-running containers, from published images.
- Password prompts are frequent on a first day.

Open security rows: the generated [coverage page](docs/reference/security-coverage.md). What is next: [GitHub issues](https://github.com/selfhosted-agents/openassist/issues).
