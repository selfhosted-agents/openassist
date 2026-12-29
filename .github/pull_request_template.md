## What changes

<!-- One or two sentences: what behaves differently after this, from a user's or a reviewer's seat. -->

Closes # <!-- `Part of #N` when part of the issue stays open (`Closes` shuts the whole issue), or "small fix" with no issue -->

## Checklist

- [ ] One change: `Closes #N` with the issue claimed before I started, or "small fix" if it needs no issue.
- [ ] Tests added that fail without this change (I broke the fix and watched them go red).
- [ ] I ran `make check` after my last commit, on a clean tree; its tail and exit code are below.
- [ ] Nothing one-off: every new file is used by the product, its build or its tests, and the diff holds only this change.
- [ ] Every review thread (Copilot's included) answered with a fix's sha or the reason it is declined, then resolved.
- [ ] No personal data: names, addresses, notes, logs, databases or keys (`make identity` passes).

AI-assisted: <!-- no, or yes and which tool; if yes, you ran the code and the tests yourself -->

## How it was tested

<!-- The exact commands, the tail of their output and the exit code. Say what was not run, and why. -->

## Security path

<!-- Does this touch a path in .github/CODEOWNERS (the sentinel, the vault, rooms, approvals, security/ and the
     rest)? "no", or "yes" and:
     - Rollback note: how to undo this change, and what a user loses if it is undone.
     - The rules from docs/security.md, "The ten rules", that this upholds or moves. -->
