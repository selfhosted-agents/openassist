# Getting help

## Where to ask

Questions, setup trouble and "is this a bug?" belong in the repository's
[**Discussions**](https://github.com/selfhosted-agents/openassist/discussions). Bugs go to
[issues](https://github.com/selfhosted-agents/openassist/issues), and security reports go to GitHub's private
vulnerability reporting (see [`SECURITY.md`](SECURITY.md)), never to a public thread.

Paste `cat ~/openassist/VERSION` (a release install) or the commit you are on, and the output of
`docker compose exec console openassist env` (which instance, its paths and ports), with the question.

## What an issue is for

An issue is for something the product did that it should not have, or did not do that it should (the **Bug
report** form), or a change you would like (the **Idea or change** form). A connector or space idea usually belongs
in your own repository: [`docs/extending.md`](docs/extending.md) says how. A security finding never goes
in an issue: see [`SECURITY.md`](SECURITY.md).

## What we cannot help with

- Your model provider's account, keys, billing or limits.
- A community MCP server or connector someone else publishes: ask its author.
- Your Docker, network, operating system or hardware setup beyond what the install steps need.
- A host-lane install (`make serve`) made to run as a shared or public service: OpenAssist is for one user.
- Deadlines. This is maintained by one person in their own time (`GOVERNANCE.md`).
