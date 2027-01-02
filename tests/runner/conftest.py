"""Shared fixtures for `core.sandbox.runner`'s own suite: a throwaway Ed25519 key pair so a test can mint a
ticket `core.sandbox.runner.ticket.verify` actually accepts, standing in for
`gateway/internal/exectoken.Mint` without a real gateway anywhere nearby.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core.sandbox.runner import ticket as ticket_mod
from core.sandbox.runner.protocol import WORKSPACE_ENV

_PRIVATE_KEY = Ed25519PrivateKey.generate()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@pytest.fixture(autouse=True)
def _exec_public_key(monkeypatch):
    """Every test in this package gets the public key that matches this file's own signing key, and a clean replay guard."""
    public_raw = _PRIVATE_KEY.public_key().public_bytes_raw()
    monkeypatch.setenv(ticket_mod.PUBLIC_KEY_ENV, base64.b64encode(public_raw).decode())
    ticket_mod._seen_nonces.clear()
    yield
    ticket_mod._seen_nonces.clear()


@pytest.fixture
def mint_ticket():
    """A factory: `mint_ticket(command=..., cwd=..., trace_id=...)` returns a ticket this package's own configured public key verifies."""

    def _mint(*, command: str, cwd: str, trace_id: str, span_id: str = "s1",
             nonce: str | None = None, expires_in_s: float = 60.0,
             runner_boot: str | None = None, approved: bool | None = None, contained: list | None = None) -> str:
        now_ms = time.time() * 1000
        claims = {
            "v": 3, "kind": "shell", "trace_id": trace_id, "span_id": span_id, "cwd": cwd,
            "command_sha256": hashlib.sha256(command.strip().encode()).hexdigest(),
            "issued_ms": now_ms, "expires_ms": now_ms + expires_in_s * 1000,
            "nonce": nonce or uuid.uuid4().hex,
            "runner_boot": ticket_mod.BOOT_ID if runner_boot is None else runner_boot,
        }
        if approved is not None:
            claims["approved"] = approved
        if contained is not None:
            claims["contained"] = contained
        body = json.dumps(claims).encode()
        sig = _PRIVATE_KEY.sign(body)
        return f"{_b64url(body)}.{_b64url(sig)}"

    return _mint


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """The folder the runner works in."""
    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setenv(WORKSPACE_ENV, str(root))
    return root
