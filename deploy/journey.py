#!/usr/bin/env python3
"""`make journey`: bring the stack up, assert the walls, tear it down.

Not a second test runner: `make check` asks whether the code is right, this asks whether the stack that comes up is the
architecture. It drives the containers from the host (the image carries no tests), under its own project name, and refuses
any other: it ends in `down -v`, and the owner's `secrets` volume holds the only copy of `.vault-key`. It mints its own
bearers under a throwaway `OPENASSIST_HOME`. The walls live in `deploy/journey/`, one module per leg; `WALLS` is their order.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from journey import (approvals, bearers, consent, door, gate, hops, lane, network, plugins,  # noqa: E402
                     preflight, restore, rooms, trust, uids)
from journey import kit as J  # noqa: E402

#: Every leg, in the order its walls first run. `tests/deploy/test_journey_legs.py` holds it to the wall labels.
LEGS = (preflight, bearers, uids, hops, network, rooms, gate, plugins, lane, consent, door, restore, approvals, trust)

#: The bearers a wall takes, by the name it is given here: the door's, the sentinel's, and the vault's adapter token.
BEARERS = {"door": ("console", "OPENASSIST_API_TOKEN"), "gateway": ("sentinel", "OPENASSIST_GATEWAY_TOKEN"),
           "hostd": ("console", "OPENASSIST_HOST_ADAPTER_TOKEN")}

#: The isolation walls, then the customer's lane. `CARD` marks the lane's first wall: it files the card the next taps,
#: and the walls up to `END_OF_LANE` run only if it did, since each leaves the stack changed for the next.
CARD, END_OF_LANE = "card", "end of lane"
WALLS = (
    (lane.assert_the_idle_flush_is_held_off,),
    (bearers.assert_the_room_holds_no_deciding_bearer, "gateway", "hostd"),
    (uids.assert_every_trusted_container_runs_as_its_own_uid,),
    (uids.assert_every_volume_belongs_to_the_table_and_a_second_init_changes_nothing,),
    (hops.assert_a_peer_at_the_wrong_uid_is_refused,),
    (hops.assert_only_the_rooms_broker_holds_the_engine_socket,),
    (hops.assert_the_bridge_has_no_route_no_socket_and_answers_the_broker_alone,),
    (hops.assert_the_agent_cannot_start_a_room_of_its_own,),
    (hops.assert_the_room_cannot_plant_a_callees_socket_name,),
    (uids.assert_a_file_one_service_creates_on_a_shared_volume_is_writable_by_the_other,),
    (network.assert_the_room_cannot_reach_what_it_must_not,),
    (bearers.assert_the_room_cannot_forge_a_decision,),
    (bearers.assert_a_keyless_container_fails_closed,),
    (bearers.assert_a_placeholder_bearer_is_refused,),
    (network.assert_the_room_has_no_route_out,),
    (network.assert_the_vault_reaches_the_internet_only_through_its_smokescreen,),
    (network.assert_the_vaults_smokescreen_survives_a_restart,),
    (network.assert_the_channels_service_holds_no_secret_and_reaches_only_the_chat_hosts,),
    (network.assert_the_edges_smokescreen_refuses_a_private_address,),
    (rooms.assert_a_room_reaches_only_its_specs_hosts,),
    (rooms.assert_no_secret_value_in_inspect_env_or_answers,),
    (rooms.assert_the_proxy_variables_reach_the_server,),
    (gate.assert_a_shell_less_image_starts_behind_the_gate,),
    (gate.assert_a_room_with_a_shell_gets_no_gate_volume,),
    (gate.assert_a_debian_images_relative_shell_link_is_followed,),
    (rooms.assert_a_rooms_secrets_leave_the_vault_for_the_broker_alone,),
    (network.assert_the_agent_has_no_tcp_route_to_the_console_or_the_vault,),
    (network.assert_the_room_reaches_exactly_its_three,),
    (network.assert_the_agent_is_refused_a_route_the_policy_does_not_grant_it, "gateway"),
    (network.assert_the_agent_is_refused_a_vault_route_the_policy_does_not_grant_it, "hostd"),
    (network.assert_the_rooms_door_is_shut_to_everyone_but_the_door,),
    (plugins.assert_the_filesystem_plugin_lists_the_chosen_directory_with_no_network,),
    (plugins.assert_a_plugin_room_holds_its_token_as_a_file_and_nowhere_else,),
    (plugins.assert_the_google_room_is_let_through_to_its_two_hosts,),
    (plugins.assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it,),
    (plugins.assert_the_github_plugin_starts_behind_the_gate_from_a_typed_token,),
    (plugins.assert_the_github_plugin_is_let_through_to_api_github_com,),
    (plugins.assert_the_browser_fills_its_saved_password_and_nothing_carries_it,),
    (lane.assert_enrolling_a_provider_files_a_card_and_reaches_nothing, "door", CARD),
    (lane.assert_the_tap_grants_the_endpoint_and_fills_the_picker, "door", CARD),
    (lane.assert_a_provider_turn_runs_the_loop_and_the_ledger_says_it_was_free, "door"),
    (lane.assert_a_message_sent_while_a_turn_runs_is_taken_by_that_run, "door"),
    # After a turn has folded the ledger, so the door's own copy has a real head to find.
    (lane.assert_the_agent_cannot_write_the_ledger_anchor,),
    (lane.assert_a_tool_row_on_the_record_carries_the_arguments_it_ran_with, "door"),
    (approvals.assert_approving_a_hold_resumes_the_turn_and_runs_it, "door"),
    (approvals.assert_a_forged_decision_is_refused_by_the_guard, "door", "gateway"),
    (trust.assert_the_trust_boundary_holds_against_the_three_probes, "door"),
    (trust.assert_the_runner_holds_nothing_worth_taking, "door"),
    (END_OF_LANE,),
    (consent.assert_the_consent_flow_completes_through_the_consoles_callback, "door"),
    (consent.assert_a_scheduled_job_reaches_hostd_under_a_capability, "door"),
    # The account is made, so it is one of the things the archive has to carry.
    (door.assert_the_owner_can_sign_in_and_the_room_cannot, "door"),
    # Before the reset: it needs a key and an approved endpoint, and it brings the containers down and up.
    (restore.assert_a_backup_can_be_restored, "door"),
    (restore.assert_the_health_page_has_no_fail_row_and_knows_the_backup, "door"),
    (restore.assert_reset_refuses_to_guess_which_stack,),
    # Last: it destroys the transcripts and the ledger every wall above reads.
    (restore.assert_a_reset_keeps_what_matters, "door"),
)


def assert_the_walls(envs: dict[str, dict[str, str]]) -> None:
    """Every wall of `WALLS` in order, each handed the bearers it names; the lane is skipped when no card was filed."""
    card, skipping = None, False
    for wall, *names in WALLS:
        if wall == END_OF_LANE:
            skipping = False
            continue
        if skipping:
            continue
        args = [envs[BEARERS[n][0]].get(BEARERS[n][1], "") for n in names if n != CARD]
        if CARD in names and card is not None:
            args.append(card)
        result = wall(*args)
        if CARD in names and card is None:
            card, skipping = result, result is None


def teardown_command() -> list[str]:
    """`down -v` on THIS project. The `-p` is on the line that destroys, so `tests/deploy/test_compose.py` can read it there."""
    return ["docker", "compose", "-p", J.PROJECT, "-f", str(J.REPO / "docker-compose.yml"),
            "-f", str(J.REPO / "deploy" / "journey.override.yml"), "down", "-v", "--remove-orphans"]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        print(f"journey: unknown argument {args[0]!r}; it takes none", flush=True)
        return 2
    J.exit_on_sigterm()
    started = time.time()
    print(f"journey: HEAD={J._head()}", flush=True)
    print(f"journey: project {J.PROJECT}, door on 127.0.0.1:{J.PORT}\n", flush=True)
    with tempfile.TemporaryDirectory(prefix="oa-journey-home-") as home_dir:
        J.JOURNEY_HOME = Path(home_dir)
        return _run(started)


def _run(started: float) -> int:
    J.mint_journey_env(J.JOURNEY_HOME)
    J.JOURNEY_POLICY = J.write_journey_policy(J.JOURNEY_HOME)
    envs = {name: J.env_file(f"{name}.env") for name in ("console", "agent", "vault", "sentinel")}  # raises if one is missing
    # This run's own exec key, before anything is brought up: compose interpolates it into the runner.
    seed = envs["sentinel"].get("OPENASSIST_EXEC_SIGNING_KEY", "")
    if seed:
        J.JOURNEY_EXEC_PUBLIC_KEY = J._derive_exec_public_key(seed)
    preflight.assert_the_project_is_not_the_real_one()
    door_bearer = envs["console"].get("OPENASSIST_API_TOKEN", "")
    try:
        print("journey: bringing the stack up (this builds on a cold cache)\n", flush=True)
        J.compose("up", "--remove-orphans", "--wait", "--build", timeout=1800, capture=False)
        preflight.assert_one_published_port()
        preflight.assert_the_door_answers(door_bearer)
        # Before the first mutating call: everything below writes to whatever is on the port.
        preflight.assert_the_door_on_this_port_is_ours(door_bearer)
        assert_the_walls(envs)
    finally:
        # Best effort: a teardown failure must not mask a wall that did not hold. Same environment as every compose call.
        print("\njourney: tearing down", flush=True)
        J.remove_the_rooms_this_run_started()
        env = {**os.environ, "OPENASSIST_JOURNEY_PORT": str(J.PORT), **J._policy_env()}
        if J.JOURNEY_HOME is not None:
            env["OPENASSIST_HOME"] = str(J.JOURNEY_HOME)
        subprocess.run(teardown_command(), cwd=J.REPO, check=False, timeout=300, capture_output=True, text=True, env=env)

    print(f"\njourney: {J.CHECKS - len(J.FAILURES)}/{J.CHECKS} walls held in {time.time() - started:.0f}s", flush=True)
    print(f"journey: HEAD={J._head()}", flush=True)
    if J.FAILURES:
        print("\njourney: WALLS THAT DID NOT HOLD", flush=True)
        for failure in J.FAILURES:
            print(f"  - {failure}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
