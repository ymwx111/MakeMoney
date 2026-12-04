from __future__ import annotations

import errno
import ipaddress
import os
import re
import secrets
from pathlib import Path
from typing import BinaryIO

from fastapi import HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import DATA_DIR, settings
from app.core.settings_store import session_token_is_required

if os.name == "nt":
    import msvcrt
else:
    import fcntl


LOOPBACK_ORIGINS = ["http://localhost", "http://127.0.0.1", "http://[::1]"]
LOOPBACK_ORIGIN_PATTERN = r"http://(?:localhost|127\.0\.0\.1|\[::1\])(?::(?P<port>[0-9]{1,5}))?"
_LOOPBACK_ORIGIN = re.compile(LOOPBACK_ORIGIN_PATTERN)
_SESSION_TOKEN = secrets.token_urlsafe(32)
_TOKEN_HEADER = "X-MakeMoney-Token"
_SENSITIVE_PATHS = (
    "/api/trades",
    "/api/monitor/rules",
    "/api/real-holdings",
    "/api/strategies/deployed",
    "/api/settings",
    "/api/guardian",
    "/api/agentteams",
)


class InstanceAlreadyRunningError(RuntimeError):
    pass


class SingleInstanceLock:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path if path is not None else DATA_DIR / "makemoney.lock"
        self._file: BinaryIO | None = None

    @property
    def locked(self) -> bool:
        return self._file is not None

    def acquire(self) -> None:
        if self.locked:
            raise InstanceAlreadyRunningError(f"MakeMoney lock is already held: {self.path}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        file = self.path.open("a+b")
        try:
            if os.name == "nt":
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            file.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                raise InstanceAlreadyRunningError(f"Another MakeMoney instance is running: {self.path}") from exc
            raise
        self._file = file

    def release(self) -> None:
        file = self._file
        if file is None:
            return
        try:
            if os.name == "nt":
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(file.fileno(), fcntl.LOCK_UN)
        finally:
            self._file = None
            file.close()

    def __enter__(self) -> SingleInstanceLock:
        self.acquire()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()


def get_local_session_token() -> str:
    return _SESSION_TOKEN


def _is_loopback_origin(origin: str) -> bool:
    match = _LOOPBACK_ORIGIN.fullmatch(origin)
    return match is not None and (match["port"] is None or int(match["port"]) <= 65535)


def _has_loopback_host(request: Request) -> bool:
    hosts = request.headers.getlist("host")
    return len(hosts) == 1 and _is_loopback_origin(f"http://{hosts[0].lower()}")


def _has_loopback_peer(request: Request) -> bool:
    if request.client is None:
        return False
    try:
        return ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        return False


def _route_path(request: Request) -> str:
    path = request.scope["path"]
    root_path = request.scope.get("root_path", "")
    if root_path and path.startswith(f"{root_path}/"):
        path = path[len(root_path):]
    return path


def _is_sensitive_write(request: Request) -> bool:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return False
    path = _route_path(request)
    if re.fullmatch(r"/api/team/sessions/\d+/research/\d+/confirm", path):
        return True
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in _SENSITIVE_PATHS)


def require_loopback_origin_and_token(
    app: ASGIApp, *, allow_origins: list[str], allow_origin_regex: str
) -> ASGIApp:
    async def token_guard(scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope)
        if _is_sensitive_write(request):
            tokens = request.headers.getlist(_TOKEN_HEADER)
            if (session_token_is_required() or tokens) and not (
                len(tokens) == 1 and tokens[0].isascii() and secrets.compare_digest(tokens[0], get_local_session_token())
            ):
                await JSONResponse({"detail": "Invalid or missing local session token"}, status_code=403)(
                    scope, receive, send
                )
                return
        await app(scope, receive, send)

    # Reject foreign origins before CORS handles preflights and apply CORS to token errors.
    cors = CORSMiddleware(
        token_guard,
        allow_origins=allow_origins,
        allow_origin_regex=allow_origin_regex,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return

        request = Request(scope)
        origins = request.headers.getlist("origin")
        if _route_path(request) == "/mcp":
            if origins:
                await JSONResponse({"detail": "MCP endpoint does not allow browser Origin"}, status_code=403)(
                    scope, receive, send
                )
            else:
                await app(scope, receive, send)
            return

        detail = None
        if origins and (len(origins) != 1 or not _is_loopback_origin(origins[0])):
            detail = "Origin must be loopback"
        elif session_token_is_required() and not _has_loopback_host(request):
            detail = "Host must be loopback"

        if detail is not None:
            await JSONResponse({"detail": detail}, status_code=403)(scope, receive, send)
            return
        await cors(scope, receive, send)

    return middleware


def runtime_bootstrap(request: Request, response: Response) -> dict[str, str | bool]:
    if not (_has_loopback_peer(request) and _has_loopback_host(request)):
        raise HTTPException(status_code=403, detail="Runtime bootstrap requires a loopback connection")
    response.headers["Cache-Control"] = "no-store"
    return {
        "session_token": get_local_session_token(),
        "mode": settings.app_env,
        "instance_locked": getattr(request.app.state, "instance_locked", False),
    }
