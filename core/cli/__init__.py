"""The command line, one module per domain.

`main` and `build_parser` are re-exported here because `pyproject.toml` names
`core.cli:main` as the console script, and because many tests reach a handler through
`core.cli`. Patching one of those names patches THIS module's copy, not the definition —
patch `core.cli.<domain>.<name>` instead. Does not run a command's own logic; each
`_cmd_*` here is a thin re-export of its domain module's handler.
"""
from __future__ import annotations

from core.cli._base import (  # noqa: F401
    _stamp, await_sync, load_dotenv
)
from core.cli.parser import (  # noqa: F401
    build_parser
)
from core.cli.entry import (  # noqa: F401
    main
)
from core.cli.account import _cmd_account  # noqa: F401
from core.cli.connect import _cmd_connect  # noqa: F401
from core.cli.providers import _cmd_providers  # noqa: F401
from core.cli.vault import _cmd_vault  # noqa: F401
from core.cli.memory import _cmd_memory  # noqa: F401
from core.cli.plugins import _cmd_plugins  # noqa: F401
from core.cli.ops import (  # noqa: F401
    _cmd_bridge, _cmd_cell, _cmd_channels, _cmd_doctor, _cmd_env, _cmd_hostd, _cmd_migrate, _cmd_prompt_size, _cmd_rooms, _cmd_runner
)
from core.cli.owner import _cmd_schedule  # noqa: F401
from core.cli.update import _cmd_update  # noqa: F401
from core.cli.runs import (  # noqa: F401
    _cmd_approve, _cmd_resume, _cmd_run, _cmd_serve, _decide_over_http, _print_event,
    _resume, _row_get, _run, _start_children, _sweep_on_start,
    _warn_if_this_is_a_brand_new_database
)

__all__ = [
    "_stamp", "await_sync", "load_dotenv", "build_parser", "main",
    "_cmd_account", "_cmd_connect", "_cmd_providers", "_cmd_vault", "_cmd_runner", "_cmd_memory", "_cmd_plugins", "_cmd_cell", "_cmd_doctor", "_cmd_prompt_size", "_cmd_env", "_cmd_hostd", "_cmd_migrate", "_cmd_rooms", "_cmd_bridge", "_cmd_channels",
    "_cmd_schedule", "_cmd_update", "_cmd_approve", "_cmd_resume", "_cmd_run", "_cmd_serve",
    "_decide_over_http", "_print_event", "_resume", "_row_get", "_run",
    "_start_children", "_sweep_on_start", "_warn_if_this_is_a_brand_new_database",
]
