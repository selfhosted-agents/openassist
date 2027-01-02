"""The critical set (`tools/repo_sets.py`): the security paths that get a second review pass (`.github/CODEOWNERS`)."""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import repo_sets  # noqa: E402  (a script directory, not a package)


def test_the_set_still_names_what_it_named():
    for path in ("config/policy.json", "gateway/internal/policy/chain.go", "hostd/routes/connectors.py", "docker-compose.yml",
                 "deploy/gateway.Dockerfile", "core/rooms/app/broker.py"):
        assert repo_sets.is_critical(path), path
    # controls: the predicate says no to paths outside the set
    for path in ("config/connectors/gmail.json", "docs/specs/email.md", "tests/deploy/test_compose.py", "uv.lock"):
        assert not repo_sets.is_critical(path), path


def test_the_plugin_store_the_plugin_api_the_checked_list_and_the_risk_profile_are_critical():
    """Plugins (`docs/specs/plugins.md`): what a room is given comes from these."""
    for path in ("core/plugins/domain/block.py", "core/plugins/adapters/policystore.py", "core/api/v1/plugins.py",
                 "core/api/v1/plugins_install.py", "config/plugins/checked/filesystem.json", "config/plugins/known-hosts.json",
                 "config/risk-profile.json"):
        assert repo_sets.is_critical(path), path
    for path in ("core/api/v1/providers.py", "config/routing.json", "tests/plugins/test_block.py",
                 "docs/specs/plug-and-play.md", "frontend/src/pages/plugins.tsx"):
        assert not repo_sets.is_critical(path), path


def test_the_spaces_that_hold_the_fixed_tier_and_the_taps_rebuild_are_critical():
    """A space is data the owner approves on a card whose tier is fixed and whose cannot lines are a template: both live here."""
    for path in ("core/spaces/app/route.py", "core/spaces/domain/manifest.py", "core/api/v1/spaces.py"):
        assert repo_sets.is_critical(path), path
    assert not repo_sets.is_critical("tests/spaces/test_route.py")


def test_the_bridge_that_parses_what_a_rooms_server_sends_is_critical():
    for path in ("core/rooms/bridge/adapters/child.py", "core/rooms/bridge/domain/frames.py", "core/rooms/bridge/README.md"):
        assert repo_sets.is_critical(path), path
    assert not repo_sets.is_critical("tests/bridge/test_session.py")


def test_the_room_s_door_to_the_console_is_critical():
    """The room's calls to the console (a task, a report, a change to a note) are the one way a compromised room writes anything the console holds."""
    for path in ("core/api/v1/roomdoor.py", "core/api/v1/roomdoor_memory.py", "core/memory/adapters/remote.py"):
        assert repo_sets.is_critical(path), path
    assert not repo_sets.is_critical("core/memory/adapters/door.py")


def test_the_approval_routes_and_the_restore_path_are_critical():
    """A tap decides a card and a restore writes over what the owner keeps: the routes, the archive rule, and the scripts that run a restore with the stack down."""
    for path in ("core/api/v1/approvals.py", "core/api/v1/approval_grants.py", "core/api/v1/approvals_always.py", "core/api/v1/backup.py",
                 "core/db/backup/archive.py", "core/db/backup/restore.py", "deploy/backup.sh", "deploy/restore.sh", "deploy/archive_members.py"):
        assert repo_sets.is_critical(path), path
    for path in ("core/api/v1/providers.py", "deploy/reset.sh", "deploy/journey/restore.py", "tests/deploy/test_restore.py"):
        assert not repo_sets.is_critical(path), path


def test_every_critical_directory_exists():
    """A directory that left the tree (the old `edge/`) protects nothing and tells the PR author to look for it."""
    assert [d for d in repo_sets.CRITICAL_DIRS if not (REPO / d).is_dir()] == []
