from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.mcp.auth import verify_mcp_bearer
from app.mcp.tools import MCP_TOOLS, dispatch_mcp_tool
from app.team.research import json_data


mcp_router = APIRouter(tags=["mcp"])
_LOGGER = logging.getLogger(__name__)
_DEFAULT_VERSION = "2025-06-18"
_SUPPORTED_VERSIONS = ("2024-11-05", "2025-03-26", _DEFAULT_VERSION, "2025-11-25")
_MAX_BODY_BYTES = 131072


def _rpc_error(code: int, message: str, request_id: int | str | None = None) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


@mcp_router.get("/mcp")
def mcp_get() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})


@mcp_router.post("/mcp")
async def mcp_post(request: Request):
    if "origin" in request.headers:
        raise HTTPException(403, "MCP endpoint does not allow browser Origin")
    auth = request.headers.getlist("authorization")
    if len(auth) != 1 or not await run_in_threadpool(verify_mcp_bearer, auth[0]):
        raise HTTPException(401, "Invalid or missing MCP bearer token", headers={"WWW-Authenticate": "Bearer"})
    version = request.headers.get("mcp-protocol-version")
    if version is not None and version not in _SUPPORTED_VERSIONS:
        raise HTTPException(400, "Unsupported MCP protocol version")

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_BODY_BYTES:
            raise HTTPException(413, "MCP request body is too large")
        body.extend(chunk)
    try:
        message = json.loads(body)
    except (ValueError, RecursionError):
        return _rpc_error(-32700, "Parse error")
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _rpc_error(-32600, "Invalid request")
    method = message.get("method")
    request_id = message.get("id")
    if not isinstance(method, str):
        return _rpc_error(-32600, "Invalid request")
    if "id" not in message:
        return Response(status_code=202)
    if type(request_id) not in (str, int):
        return _rpc_error(-32600, "Invalid request ID")
    params = message.get("params", {})
    if not isinstance(params, dict):
        return _rpc_error(-32602, "Invalid params", request_id)

    if method == "initialize":
        requested_version = params.get("protocolVersion")
        result = {
            "protocolVersion": requested_version if requested_version in _SUPPORTED_VERSIONS else _DEFAULT_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "makemoney-finance", "version": "1.0.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": MCP_TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return _rpc_error(-32602, "Expected a tool name and arguments object", request_id)
        is_error = False
        try:
            payload = await run_in_threadpool(dispatch_mcp_tool, name, arguments)
            text = json.dumps(json_data(payload), ensure_ascii=False, allow_nan=False)
        except (ValueError, KeyError) as exc:
            is_error = True
            text = json.dumps({"error": str(exc)}, ensure_ascii=False)
        except Exception:
            _LOGGER.exception("Financial MCP tool call failed")
            return _rpc_error(-32603, "Internal error", request_id)
        result = {"isError": is_error, "content": [{"type": "text", "text": text}]}
    else:
        return _rpc_error(-32601, "Method not found", request_id)
    return {"jsonrpc": "2.0", "id": request_id, "result": result}
