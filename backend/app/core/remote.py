"""Optional remote access with a token. Off by default: God's Eye answers only on this PC (127.0.0.1).

When the user turns it on (Settings, or POST /api/core/remote), a random access token is created, stored encrypted (DPAPI) and shown
once. Requests from another host are then accepted only with that token (Authorization: Bearer <token>, or the ge_token cookie set
by /api/core/remote/login). Requests to 127.0.0.1 / localhost never need it. To actually reach the PC from another machine the
backend must also listen on the network (start-godseye.ps1 -Remote) and Windows Firewall must allow port 8700: both are the user's
own decisions, God's Eye does not change them.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

from . import providers as P

KEY = "remote_access_token"
COOKIE = "ge_token"


def settings() -> dict:
    return dict(P.core_settings().get("remote") or {"enabled": False})


def enabled() -> bool:
    return bool(settings().get("enabled"))


def _token() -> str | None:
    from ..aimanager import secretstore
    return secretstore.get(KEY)


def enable() -> str:
    """Turn remote access on with a new token; returns the token (shown to the user once)."""
    from ..aimanager import secretstore
    tok = secrets.token_urlsafe(32)
    secretstore.save(KEY, tok)
    P.save_core({"remote": {"enabled": True}})
    return tok


def disable():
    from ..aimanager import secretstore
    secretstore.delete(KEY)
    P.save_core({"remote": {"enabled": False}})


def token_ok(presented: str | None) -> bool:
    if not presented or not enabled():
        return False
    tok = _token()
    if not tok:
        return False
    return hmac.compare_digest(hashlib.sha256(presented.encode()).digest(), hashlib.sha256(tok.encode()).digest())


def allowed(headers, cookies) -> bool:
    """For a request whose Host is not this PC: is it authenticated for remote access?"""
    if not enabled():
        return False
    auth = headers.get("authorization") or ""
    pres = auth[7:].strip() if auth.lower().startswith("bearer ") else cookies.get(COOKIE)
    return token_ok(pres)
