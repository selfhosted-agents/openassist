
from __future__ import annotations

import argparse

from core.cli.account import _cmd_account  # noqa: F401
from core.cli.connect import _cmd_connect  # noqa: F401
from core.cli.vault import _cmd_vault  # noqa: F401
from core.cli.providers import _cmd_providers  # noqa: F401
from core.cli.memory import _cmd_memory  # noqa: F401
from core.cli.plugins import _cmd_plugins  # noqa: F401
from core.cli.ops import (  # noqa: F401
    _cmd_bridge, _cmd_cell, _cmd_channels, _cmd_doctor, _cmd_env, _cmd_hostd, _cmd_migrate, _cmd_prompt_size, _cmd_rooms, _cmd_runner
)
from core.cli.owner import _cmd_schedule  # noqa: F401
from core.cli.update import _cmd_update  # noqa: F401
from core.cli.runs import (  # noqa: F401
    _cmd_approve, _cmd_resume, _cmd_run, _cmd_serve
)



# --------------------------------------------------------------------------- parser


def _at_least_one(text: str) -> int:
    """An integer of 1 or more, or a usage error: a count of rows to print that asks for none is a mistake, not a request."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="openassist", description="OpenAssist — a self-hosted assistant")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("migrate", help="apply pending schema migrations").set_defaults(func=_cmd_migrate)

    run = sub.add_parser("run", help="route and execute one task")
    run.add_argument("task", help="the task prompt, sent to the model as you type it")
    # Defaults to None so the router can tell "the owner insisted" from "nobody said".
    run.add_argument("--tier", default=None, choices=["cheap", "mid", "hard"])
    run.add_argument("--max-tokens", type=int, default=200_000)
    run.add_argument("--max-tool-calls", type=int, default=50)
    run.add_argument("--max-wall-clock", type=float, default=600.0)
    run.add_argument("--explain", action="store_true", help="print the rules fired")
    run.add_argument("--dry-run", action="store_true", help="route, execute nothing")
    run.add_argument("-v", "--verbose", action="store_true", help="print each event")
    run.add_argument("--no-memory", action="store_true", help="skip retrieval for this run")
    run.add_argument("--memory-k", type=int, default=5, help="how many notes to retrieve")
    run.set_defaults(func=_cmd_run)

    p_connect = sub.add_parser(
        "connect", help="connect an outside account, after reading what it may do")
    p_connect.add_argument("slug", nargs="?", default=None,
                           help="which account; omit to list them")
    p_connect.add_argument("--setup", action="store_true",
                           help="what Google needs from you first, once")
    p_connect.add_argument("--disconnect", action="store_true",
                           help="revoke with the vendor and delete the local credential")
    p_connect.add_argument("--json", action="store_true",
                           help="print the manifest itself rather than connecting")
    p_connect.add_argument("--yes", action="store_true",
                           help="skip the prompt. The card still prints — it is the thing "
                                "being agreed to, not a confirmation step")
    p_connect.set_defaults(func=_cmd_connect)

    p_vault = sub.add_parser(
        "vault", help="what credentials this machine holds, and what has touched them")
    # A positional with `choices` rather than subparsers, following `openassist memory` — and the
    # reason is one command, one handler: four subparsers all dispatching to one
    # function is exactly the shape a bad split leaves behind, so the CLI does not offer it
    # even when it is what was meant. One command, one handler, the verb read inside it.
    p_vault.add_argument("action", nargs="?", default="status",
                         choices=("status", "audit", "revoke"),
                         help="status (the default) · audit · revoke")
    p_vault.add_argument("target", nargs="*",
                         help="for revoke: the mount and the name, as `openassist vault` prints them")
    p_vault.add_argument("--limit", type=_at_least_one, default=50,
                         help="audit: how many lines, at least 1 (default 50)")
    p_vault.add_argument("--yes", action="store_true",
                         help="revoke: skip the pause. The card still prints — it names what "
                              "stops working, which is the thing being decided")
    p_vault.set_defaults(func=_cmd_vault)

    p_providers = sub.add_parser(
        "providers", help="the model providers you can bring a key to, and one real call")
    # A positional with `choices`, like `memory` and `vault` — four subparsers dispatching to
    # one handler is the shape the one-command-one-handler rule exists to refuse.
    p_providers.add_argument("action", nargs="?", default="list",
                             choices=("list", "test", "enrol", "models", "forget", "chain"),
                             help="list (the default) · test · enrol · models · forget · "
                                  "chain")
    p_providers.add_argument("slug", nargs="?", default=None, help="which provider")
    p_providers.add_argument("--model", default=None,
                             help="test: which model to bill. Required — a real call is not "
                                  "a thing to guess the model for")
    p_providers.add_argument("--base-url", dest="base_url", default=None,
                             help="enrol: where this provider answers. Off-box endpoints "
                                  "file an approval card showing the host, and nothing "
                                  "reaches it until you tap. `test` always calls the "
                                  "enrolled endpoint and takes no other")
    p_providers.add_argument("--budget", type=float, default=None,
                             help="test: dollars of headroom. Omitted means 'not "
                                  "established', which a metered provider REFUSES")
    p_providers.add_argument("--local-only", dest="local_only", action="store_true",
                             help="test: refuse unless the provider answers on this machine")
    p_providers.add_argument("--free", action="store_true",
                             help="enrol: declare that this endpoint costs you nothing. The "
                                  "card says so and you approve it; calls to it are then not "
                                  "counted against the budget and are made even when this "
                                  "install has no price for the model")
    p_providers.set_defaults(func=_cmd_providers)

    doctor = sub.add_parser("doctor", help="what is up and what is not: the Health page's rows, each with its fix")
    doctor.add_argument("--json", action="store_true", help="the rows as JSON, for ./install.sh doctor")
    doctor.set_defaults(func=_cmd_doctor)

    prompt_size = sub.add_parser("prompt-size", help="a new chat's fixed prompt by section, in tokens: the receipt's What was sent before any message")
    prompt_size.add_argument("--json", action="store_true", help="the sections as JSON")
    prompt_size.set_defaults(func=_cmd_prompt_size)

    sub.add_parser("env", help="which instance is this — paths, ports, what it may do"
                   ).set_defaults(func=_cmd_env)

    # A positional with `choices`, like `providers`, `memory` and `vault`.
    p_account = sub.add_parser(
        "account", help="the username and password OpenAssist signs you in with")
    p_account.add_argument("action", nargs="?", default="status",
                           choices=("status", "create", "password"),
                           help="status (the default) · create · password")
    p_account.add_argument("--username", default=None,
                           help="create: the name you will sign in with")
    p_account.set_defaults(func=_cmd_account)

    serve = sub.add_parser("serve", help="run OpenAssist + both API faces")
    # `None`, not the literal loopback address: `resolve_bind` reads `host or
    # OPENASSIST_BIND_ADDR or 127.0.0.1`, so a default here WINS over the variable and made
    # OPENASSIST_BIND_ADDR dead on this path — the one path the compose file uses.
    serve.add_argument("--host", default=None,
                       help="default OPENASSIST_BIND_ADDR, else loopback")
    # The port comes from the profile (`OPENASSIST_PORT`), not from a flag every launcher has
    # to remember. An explicit --port still wins.
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--db", default=None,
                       help="override the event DB for this process (default: the profile's)")
    serve.set_defaults(func=_cmd_serve)

    hostd = sub.add_parser("hostd", help="run the host-side credential boundary")
    hostd.add_argument("--host", default=None, help="loopback only unless you override it")
    hostd.add_argument("--port", type=int, default=None)
    hostd.set_defaults(func=_cmd_hostd)

    cell = sub.add_parser("cell", help="run the room: the loop and the tools")
    cell.add_argument("--host", default=None, help="default OPENASSIST_BIND_ADDR, else loopback")
    cell.add_argument("--port", type=int, default=None)
    cell.set_defaults(func=_cmd_cell)

    runner = sub.add_parser(
        "runner", help="run the agent's shell: a socket that holds no bearer, no mount and "
                       "no network")
    runner.add_argument("--socket", default=None,
                        help="default OPENASSIST_RUNNER_SOCKET")
    runner.set_defaults(func=_cmd_runner)

    rooms = sub.add_parser(
        "rooms", help="run the rooms broker: the one process that holds the Docker socket")
    rooms.set_defaults(func=_cmd_rooms)

    bridge = sub.add_parser(
        "bridge", help="run the bridge: the process that speaks MCP to a room's server, with no network and no socket but its own")
    bridge.set_defaults(func=_cmd_bridge)

    channels = sub.add_parser("channels", help="run the channels service: the chat platforms' clients, with the tokens hostd lends it")
    channels.set_defaults(func=_cmd_channels)

    approve = sub.add_parser("approve", help="list or decide pending irreversible actions")
    approve.add_argument("id", nargs="?", type=int, default=None)
    approve.add_argument("--deny", action="store_true")
    approve.add_argument("-y", "--yes", action="store_true", help="required to approve")
    approve.add_argument("--shown", default=None, metavar="SHA256",
                         help="the fingerprint the listing printed for this card; required "
                              "to approve, because the tap binds the action you were shown")
    approve.add_argument("--no-resume", action="store_true", help="record the decision only")
    approve.add_argument("--no-critic", action="store_true", help="skip the second opinion")
    approve.add_argument("-v", "--verbose", action="store_true")
    approve.set_defaults(func=_cmd_approve)

    resume = sub.add_parser("resume", help="continue a run that paused, was capped, or crashed")
    resume.add_argument("trace_id")
    resume.add_argument("-v", "--verbose", action="store_true")
    resume.set_defaults(func=_cmd_resume)

    memory = sub.add_parser("memory", help="the memory folder: search, reindex, curate, agreement, revert, snapshot, restore, list, import")
    memory.add_argument("action",
                        choices=["reindex", "search", "curate", "agreement", "revert", "snapshot",
                                "restore", "list", "import"])
    memory.add_argument("query", nargs="?", default="",
                        help="search: the words · curate: a YYYY-MM-DD day (default "
                             "yesterday) · revert: an audit or trace id · restore: a snapshot id · import: a "
                             "folder, or - for a tar stream on stdin")
    memory.add_argument("-k", type=int, default=5)
    memory.add_argument(
        "--force", action="store_true",
        help="reindex: re-read every note even if its content hash is unchanged, and remove "
             "rows whose file is gone even past the removal tripwire. Not the default.")
    memory.add_argument("--days", type=int, default=None,
                        help="agreement: the window in days (default memory.quality.agreement_days)")
    memory.add_argument("--yes", action="store_true",
                        help="restore: do it (without this it only lists what it would change)")
    memory.add_argument("--prod", action="store_true",
                        help="import: allow it in the live assistant (a stack that names no "
                             "OPENASSIST_INSTANCE); without this it refuses before reading the folder")
    memory.add_argument("--dry-run", action="store_true",
                        help="import: print what would change and write nothing, snapshot included")
    memory.set_defaults(func=_cmd_memory)

    plugins = sub.add_parser("plugins", help="plugins (called connectors in the console): validate, pack and pin a package you wrote; install one, or seed a checked one (run in the console)")
    plugins.add_argument("action", metavar="{validate,pack,pin,install,seed}",
                         help="validate <dir|tgz>: the checks an install makes, offline; pack <dir>: the tarball, the same bytes on any machine; "
                              "pin <https url>: download, validate and print the source line; install <source>: through the console's card; "
                              "seed NAME: install a checked connector")
    plugins.add_argument("target", nargs="?", default=None,
                         help="validate: a package folder or .tgz; pack: a folder; pin: an https URL; install: checked:, registry: or package: source; "
                              "seed: the checked connector's name")
    plugins.add_argument("--json", action="store_true", help="validate: print the result as one JSON object, for CI")
    plugins.add_argument("--out", default=None, help="pack: the folder the .tgz is written to (the current one by default; never under "
                                                         "io.openassist/ or skills/)")
    plugins.add_argument("--allow-file", action="append", default=None, metavar="PATH",
                         help="validate, pack: ship this one file although its name or text looks like a credential; repeat per file, "
                              "and pack says so loudly. Never a link or an archive")
    plugins.add_argument("--folder", default=None, help="seed, install: the host directory the connector is given (absolute)")
    plugins.add_argument("--mode", choices=["ro", "rw"], default=None,
                         help="seed, install: with --folder, the folder's mode; never wider than the connector declared")
    plugins.add_argument("--yes", action="store_true", help="seed only: answer the checked connector's card yes; the card is printed whole first. "
                              "install never takes it: a package or registry server is answered by you, at the card")
    plugins.set_defaults(func=_cmd_plugins)

    sched = sub.add_parser("schedule", help="what runs on its own, and what it did")
    sched.add_argument("action", nargs="?", default="list",
                       choices=["list", "status", "run", "daemon"])
    sched.add_argument("job", nargs="?", default=None, help="for `run`")
    sched.add_argument("--tick", type=float, default=20.0, help="daemon poll seconds")
    sched.add_argument("--max-ticks", type=int, default=None, help="stop after N ticks")
    sched.add_argument("--limit", type=int, default=20)
    sched.set_defaults(func=_cmd_schedule)

    upd = sub.add_parser("update", help="the database steps of ./install.sh update: is anything running, copy the database, put the copy back")
    upd.add_argument("action", choices=["busy", "copy", "restore"])
    upd.add_argument("--sha256", default="", help="restore: the digest copy printed; a copy that differs is refused")
    upd.set_defaults(func=_cmd_update)

    return p
