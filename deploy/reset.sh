#!/usr/bin/env bash
#
# START CLEAN, KEEP WHAT MATTERS.
#
# What a person wants from "reset" is a stack with no history in it — no old conversations,
# no decided approvals, no spend, no stale index — and everything they would be upset to
# lose still there. Those are different volumes, which is the only reason this can be a
# short script rather than an argument.
#
# DROPS     state  the database — conversations, approvals, the spend ledger, the search
#                  index, the cached model listings, the queues — AND two things on the
#                  same volume that are not history at all, each named because the list
#                  above reads like it is complete and is not:
#                    * the registry's rows of installed skill bundles (`core/skills/registry.py`); the bundles themselves are on `skills`, dropped with it below
#                    * the rows of proposals waiting for a decision (`core/proposals/proposals.py`); the documents they name, and the research reports
#                      (`core/proposals/reports.py`), are on `documents`, dropped with it below
#           audit  the guard's ledger and its cursor — the other half of the same story,
#                  and keeping one without the other leaves the door replaying decisions
#                  about runs that no longer exist
#          skills  the installed skill bundles (`/skills`, the console's): the rows that name them were on `state`, and a bundle left behind is a
#                  folder the next install of that plugin finds taken
#       documents  the proposal documents and research reports (`/documents`, the console's): the rows that name the documents were on `state`, and a document left behind
#                  would be one a fresh row never points at
#          anchor  the gateway ledger's external anchor, on `console` alone — dropped with
#                  the ledger it anchors: kept across a reset, `verify_chain` would read
#                  its stale head against the fresh ledger as a tamper that never happened
#
# KEEPS     secrets   the vault, its key and its salt. THE ONLY COPY of every credential.
#           memory    the memory folder: the owner's notes, as files
#           memwrite  a note's own undo history
#           policy    the rails a person decided — approved endpoints, the overlay, MCP — and the tasks they
#                     authored, each with its terms and its switch: one that is on runs, and spends, after a reset
#           fileindex the index of the owner's folders and the patterns they added to what is never
#                     indexed: derived from files that a reset does not touch, and not history
#
# IT REFUSES WITHOUT `OPENASSIST_PROJECT`, AND THIS IS WHY — the canonical statement, which
# every other copy of this rule points at rather than restating.
#
# `docker-compose.yml` line 36 is `name: openassist`, and a top-level `name:` outranks the
# directory. So with nothing set, compose here does not resolve to some harmless stack named
# after wherever this was run: it resolves DETERMINISTICALLY to `openassist`, which is the
# owner's live stack, and this script would take it down and drop its database and its audit
# ledger. Naming the project is one word and it is the word that decides whose history goes.
#
# `docker volume rm` AND NOT `down -v`. Down with volumes takes ALL EIGHT, the vault's among
# them, and there is no export command for the master key it holds. The removal below names
# five volumes and all are built from `$PROJECT`; `tests/deploy/test_compose.py` reads this script
# and refuses any other suffix, and refuses a hardcoded project name too — a literal
# `openassist_state` here would be the live stack written into a script whose whole point is
# that it does not choose one.
set -euo pipefail

if [ -z "${OPENASSIST_PROJECT:-}" ]; then
  echo "reset: refusing. Name the project:" >&2
  echo "  OPENASSIST_PROJECT=<project> bash deploy/reset.sh   (in a checkout: make reset)" >&2
  echo "  (\`docker compose ls\` lists the ones on this machine)" >&2
  echo "With nothing set, compose resolves \`name: openassist\` from docker-compose.yml —" >&2
  echo "your live stack — and this drops its conversations, approvals and spend." >&2
  exit 2
fi

PROJECT="$OPENASSIST_PROJECT"
# `COMPOSE_FILE` is docker's own variable and is honoured by not overriding it: the journey
# sets it to its two files, and an operator who has not set it gets the one in this
# directory. Passing `-f` here would silently ignore whatever they chose.
echo "reset: project $PROJECT"
echo "reset: this drops ${PROJECT}_state, ${PROJECT}_audit, ${PROJECT}_anchor, ${PROJECT}_skills and ${PROJECT}_documents — conversations, approvals,"
echo "reset: the spend ledger, the search index, the cached model lists, installed"
echo "reset: skills, research reports and the documents of proposals waiting for a decision."
echo "reset: it keeps your notes, the vault, and the endpoints and rules you approved."
echo "reset: it keeps your tasks too, and one that is switched on stays switched on and runs at its next time."
echo "reset: to remove a task, open it in Tasks and press Delete task."
echo "reset: a note you deleted before now can still be undone: its undo history is kept."

bash "$(dirname "${BASH_SOURCE[0]}")/keep-logs.sh" "$PROJECT"
docker compose -p "$PROJECT" down --remove-orphans
# `-f` because a plain `docker volume rm` exits 1 on a volume that is not there, and under
# `set -e` that lands between the `down` above and the `up` below: the stack off, nothing
# reset, and a docker error as the only account of it. Reachable by a mistyped project, a
# stack never brought up, or a second run after a partial failure.
docker volume rm -f "${PROJECT}_state" "${PROJECT}_audit" "${PROJECT}_anchor" "${PROJECT}_skills" "${PROJECT}_documents"
docker compose -p "$PROJECT" up -d --remove-orphans --wait

# The model lists live on `state` and have just gone with it. `serve` refills them on the
# way up (`core/api.refill_the_model_lists_now`, on a daemon thread), so a picker that was
# full before a reset is full again a moment after one — without which the first thing a
# person sees after "start clean" is an empty model picker and no way to know why.
echo "reset: up. The model lists refill themselves as the door starts."

# AND THE INDEX IS REBUILT, because it is derived and nothing else rebuilds it.
#
# FOUND BY THE WALL THAT CHECKS THE NOTES SURVIVED. They do — the files are on `memory`,
# which this does not touch — but the search index is a table on `state`, and a note that
# is on disk and not in the index is a note search cannot find. "Your notes are safe" is not a property of the files; it is a property of
# what a person can still reach. Invariant 7 says the index is derived and rebuildable,
# which is exactly the licence to destroy it and exactly the obligation to rebuild it.
echo "reset: rebuilding the keyword index over the notes that survived."
docker compose -p "$PROJECT" exec -T console openassist memory reindex
