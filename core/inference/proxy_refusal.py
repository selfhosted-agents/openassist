"""The vault's proxy refused a model endpoint: its words for the chat, Models page and doctor.

hostd tells this apart from a down server (`ProxyRefused`, sent as `HEADER`); only the owner's screens say
it, since the agent's line is quoted to the model. A target is named only through `configured`, because the
room writes it. Stdlib only: the doctor loads it by path.
"""

from __future__ import annotations

import re
import urllib.parse

__all__ = ["CODE", "HEADER", "FIX", "DOWN_HEADER", "DOWN", "DOWN_FIX", "parse", "target", "configured", "sentence", "says", "down_says"]

CODE = "proxy_refused"
HEADER = "X-OA-Unreached"
#: Set (to `1`) by hostd on a 502 when the vault's proxy itself did not take the connection: the proxy is down or unreachable, which says nothing of the model's own server.
DOWN_HEADER = "X-OA-Proxy-Down"
#: What the owner reads when the proxy, and not the model, is the part that failed: a connection that never opened sent nothing. The agent's own line may say this too (it names no host).
DOWN = "The vault's proxy is not answering, so no connection could be made and nothing was sent."
DOWN_FIX = "Run ./install.sh doctor on the computer OpenAssist runs on: it names the part that is down and how to start it."
#: A host name, or an IPv6 address without its brackets (as httpcore hands it to the CONNECT).
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?|[0-9A-Fa-f.]*:[0-9A-Fa-f:.]+")
#: The fix: the proxy carries a host saved on the Models page AND approved on its card (`hostd/proxylist.py`),
#: so saving the address again restores the missing one.
FIX = ("To let calls through, open Settings → Models and press Allow on the provider that uses it (or Edit, then Save its address); your password is "
       "asked, and the vault's proxy carries that one host once its card is approved. It never carries a loopback, link-local or IPv6 address, or a "
       "wildcard.")


def target(host: object, port: object) -> dict | None:
    """`{host, port}` when both look like a host name and a port, else None: the facts are read back from a row the room wrote."""
    if not (isinstance(host, str) and _HOST.fullmatch(host) and isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536):
        return None
    return {"host": host, "port": port}


def parse(header: str | None) -> dict | None:
    """hostd's `proxy_refused <host>:<port>` as `{host, port}`, or None for any other value."""
    code, _, where = str(header or "").partition(" ")
    host, _, port = where.rpartition(":")
    return target(host, int(port)) if code == CODE and port.isdigit() else None


def configured(where: dict | None, urls) -> dict | None:
    """`where` only when it is the host and port of one of `urls`, the endpoints the owner configured (`admission.configured_urls`); else None."""
    def host_port(url: str) -> tuple[str, int] | None:
        parts = urllib.parse.urlsplit(url)
        return ((parts.hostname or "").lower(), parts.port or (443 if parts.scheme == "https" else 80)) if parts.hostname else None

    return where if where and (where["host"].lower(), where["port"]) in {host_port(u) for u in urls if u} else None


def sentence(host: str, port: int) -> str:
    return f"The vault's proxy refused {f'[{host}]' if ':' in host else host}:{port}: it is not on its list of model hosts."


def says(host: str, port: int) -> str:
    return f"{sentence(host, port)} {FIX}"


def down_says() -> str:
    return f"{DOWN} {DOWN_FIX}"
