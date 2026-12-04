from __future__ import annotations

import hmac
import os
import secrets
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from app.core.config import DATA_DIR


_token_lock = Lock()


def get_mcp_token() -> str:
    configured = os.environ.get("MAKEMONEY_MCP_TOKEN", "").strip()
    if configured:
        return configured

    path = DATA_DIR / "mcp_token.secret"
    with _token_lock:
        try:
            token = path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            token = ""
        if token:
            return token

        path.parent.mkdir(parents=True, exist_ok=True)
        token = secrets.token_urlsafe(32)
        temp_path = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
                temp_path = Path(file.name)
                file.write(token)
            os.replace(temp_path, path)
            with suppress(OSError):
                path.chmod(0o600)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        return token


def verify_mcp_bearer(authorization_header: str | None) -> bool:
    if not authorization_header or not authorization_header.startswith("Bearer "):
        return False
    return hmac.compare_digest(authorization_header[7:].encode(), get_mcp_token().encode())
