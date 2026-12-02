"""Standalone, stateless MCP host for the public-market Worker."""
import hmac
import json
import os
import re

from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.team.upstream_store import read_snapshot


app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
VERSION = "2025-06-18"
TOOL = {
    "name": "read_public_chart",
    "description": "Retrieve the frozen A-share OHLCV rows for the assigned public research turn.",
    "inputSchema": {
        "type": "object", "additionalProperties": False,
        "properties": {"transaction_id": {"type": "string", "pattern": "^mm-[0-9a-f]{32}$"},
                       "evidence_id": {"type": "string", "pattern": "^[0-9a-f]{64}$"}},
        "required": ["transaction_id", "evidence_id"],
    },
}


@app.post("/mcp")
async def mcp(request: Request):
    token = os.environ.get("MAKEMONEY_AGENTTEAMS_MCP_TOKEN", "")
    if not token or not hmac.compare_digest(request.headers.get("authorization", "").encode(),
                                            ("Bearer " + token).encode()):
        raise HTTPException(401, headers={"WWW-Authenticate": "Bearer"})
    if "origin" in request.headers:
        raise HTTPException(403, "Only server-to-server access is enabled")
    if request.headers.get("mcp-protocol-version", VERSION) != VERSION:
        raise HTTPException(400, "Unsupported protocol version")
    message_id = None

    def error(code, detail):
        return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": detail}}

    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > 16384:
            raise HTTPException(413)
    try:
        msg = json.loads(data)
    except (ValueError, UnicodeError):
        return error(-32700, "Parse error")
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return error(-32600, "Invalid request")
    message_id = msg.get("id")
    method = msg.get("method")
    if not isinstance(method, str):
        return error(-32600, "Missing method")
    if "id" not in msg:
        return Response(status_code=202)
    if type(message_id) not in (int, str):
        return error(-32600, "Invalid request ID")
    params = msg.get("params", {})
    if not isinstance(params, dict):
        return error(-32602, "Invalid params")
    if method == "initialize":
        result = {"protocolVersion": VERSION, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "makemoney-public-research", "version": "1.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [TOOL]}
    elif method == "tools/call":
        args = params.get("arguments")
        if params.get("name") != TOOL["name"] or not isinstance(args, dict):
            return error(-32602, "Unknown tool or invalid arguments")
        if set(args) != {"transaction_id", "evidence_id"}:
            return error(-32602, "Expected transaction_id and evidence_id")
        txn, snapshot = args["transaction_id"], args["evidence_id"]
        if (not isinstance(txn, str) or not re.fullmatch("mm-[0-9a-f]{32}", txn)
                or not isinstance(snapshot, str) or not re.fullmatch("[0-9a-f]{64}", snapshot)):
            return error(-32602, "Invalid evidence reference")
        evidence = await run_in_threadpool(read_snapshot, txn, snapshot)
        value = {"evidence_id": snapshot, **evidence} if evidence else {"error": "Unknown assignment"}
        result = {"isError": evidence is None,
                  "content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
    else:
        return error(-32601, "Method not found")
    return {"jsonrpc": "2.0", "id": message_id, "result": result}
