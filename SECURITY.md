# Security policy

OpenAssist is a single-user assistant that runs on your own machine, holds your notes and can spend money and send
things for you. What it defends and how: [the security model](docs/security.md). Every listed attack and its status:
[the coverage page](docs/reference/security-coverage.md).

## Reporting a vulnerability

Report privately, never in a public issue: open
[**Security → Report a vulnerability**](https://github.com/selfhosted-agents/openassist/security/advisories/new), which
makes a private advisory only the maintainers can read. If you cannot use it, open an issue that says only that you have
a security report, and a maintainer will arrange a private channel.

- **Expect a reply within 7 days**, best effort: two maintainers, in their own time. Please allow a reasonable window
  for a fix before you disclose.
- **Include:** the file and function with the flaw, the version (`cat ~/openassist/VERSION`, or the commit), what you
  ran and what the machine did, and which boundary you believe it crosses.
- There is no bug bounty; a clear report is acknowledged.

## Supported versions

The latest 0.1.x release and `master`. A security fix ships at once, as a patch release.

## In scope

Anything that crosses a boundary of [the security model](docs/security.md#the-boundaries):

- a key or token reached from the agent, the runner, a room it was not lent to, or another host;
- a route out of the agent or runner, or from a room to a host its spec did not declare;
- a tool call that takes effect without a sentinel decision, or runs twice on one decision;
- a send or standing task that runs without a card;
- the agent forging a decision, an approval or the owner's words;
- a redaction the audit or tool-summary layer fails to apply;
- an open or not-built attack on [the coverage page](docs/reference/security-coverage.md) made worse than its row says.

A bypass of a [heuristic](docs/security.md#heuristics-not-boundaries) alone is welcome as an ordinary issue.

## Out of scope

- An escape through the kernel or the container runtime: the containers share one kernel.
- The host lane (`make serve`), which makes no trust claims.
- Installing a malicious connector or skill (a connector's room and declared hosts are in scope).
- Pointing an instance at a hostile model endpoint.
- Setting a remote-bind flag (`OPENASSIST_ALLOW_REMOTE_*`) and then treating that network as untrusted.
- Whoever holds the owner's session cookie or browser, within the limits [the model states](docs/security.md#one-owner).
- The first account made by whoever reaches the console before you do, physical access to the unlocked machine, or a
  finding that needs the owner to turn a control off first.

## No secret belongs in this repository

`.env` is ignored and `.env.example` ships placeholders; every credential-shaped string in the tree is a test fixture.
`make identity` (`deploy/no-identity.py`), a step of `make check`, refuses a home directory, an address outside the
RFC 2606 domains, or this checkout's GitHub account in a tracked file. Base images are pinned by digest. The history
begins at a single root commit by design.
