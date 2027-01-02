"""The door: the API, the shell it serves, and the only port anything publishes.

`door.py` is the FastAPI app, its bind policy and its sign-in shell; `v1/` is the versioned HTTP
surface, one module per domain. `__all__` is exactly what an external caller reaches through
`core.api` rather than `core.api.door`; a route's own logic lives in `core.api.v1.<module>`.
"""
from __future__ import annotations

from core.api.door import (  # noqa: F401
    APP_CACHE_HEADERS, NonLoopbackBind, WILDCARD_HOSTS,
    app, create_app, in_container, refill_the_model_lists_now,
    resolve_bind, saved_chrome, serve, sign_in_line, trusted_host_names,
)

__all__ = [
    "APP_CACHE_HEADERS", "NonLoopbackBind", "WILDCARD_HOSTS",
    "app", "create_app", "in_container", "refill_the_model_lists_now",
    "resolve_bind", "saved_chrome", "serve", "sign_in_line", "trusted_host_names",
    "v1",
]
