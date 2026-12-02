import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.team.upstream import review_public_research
from app.team.upstream_mcp import app
from app.team.upstream_store import database


ASYNC_CLIENT = httpx.AsyncClient
ROOM = "!research:matrix"
MANAGER = "@manager:matrix"
INPUT = {"session_id": "42", "turn_id": "7", "symbol": "600519", "evidence": {
    "spec": {"symbol": "600519", "mode": "chart"},
    "metadata": {"symbol": "600519", "source": "test", "snapshot_id": "original-snapshot"},
    "bars": [{"date": "2024-01-02", "close": 10, "private_note": "SECRET"}],
    "private_note": "SECRET"}}


class UpstreamTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {"MAKEMONEY_AGENTTEAMS_ENABLED": "1",
                                "MAKEMONEY_AGENTTEAMS_MATRIX_URL": "http://127.0.0.1:18080",
                                "MAKEMONEY_AGENTTEAMS_ROOM": ROOM, "MAKEMONEY_AGENTTEAMS_MANAGER": MANAGER,
                                "MAKEMONEY_AGENTTEAMS_TOKEN": "human-token",
                                "MAKEMONEY_AGENTTEAMS_MCP_TOKEN": "worker-token",
                                "MAKEMONEY_AGENTTEAMS_STATE": str(Path(tmp.name) / "matrix.db")}).start()
        self.sends = []
        self.cursors = []
        self.extra_member = False
        self.disconnect = False
        self.lost_put = False
        self.limited = False
        self.recover_history = False
        self.mcp = TestClient(app)
        patch("app.team.upstream.httpx.AsyncClient",
              side_effect=lambda **kwargs: ASYNC_CLIENT(transport=httpx.MockTransport(self.matrix),
                                                        **kwargs)).start()

    def rpc(self, method, params=None, token="worker-token"):
        return self.mcp.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method,
                                           "params": params or {}},
                             headers={"Authorization": "Bearer " + token})

    def matrix(self, request):
        self.assertEqual(request.headers["authorization"], "Bearer human-token")
        path = request.url.path
        if path.endswith("/whoami"):
            data = {"user_id": "@research:matrix"}
        elif path.endswith("/joined_members"):
            data = {"joined": {MANAGER: {}, "@research:matrix": {}}}
            if self.extra_member:
                data["joined"]["@other:matrix"] = {}
        elif path.endswith("/m.room.encryption"):
            return httpx.Response(404, json={"errcode": "M_NOT_FOUND"})
        elif "/send/m.room.message/" in path:
            txn = path.split("/")[-1]
            self.sends.append(txn)
            body = json.loads(request.content)
            self.assertEqual(body["m.mentions"], {"user_ids": [MANAGER]})
            self.assertEqual(body["msgtype"], "m.text")
            self.assertNotIn("SECRET", body["body"])
            if self.lost_put:
                raise httpx.ReadTimeout("lost response")
            data = {"event_id": "$sent"}
        elif path.endswith("/messages"):
            self.assertEqual(request.url.params["dir"], "f")
            self.assertEqual(request.url.params["to"], "s2")
            if self.recover_history and request.url.params["from"] == "backfill":
                data = {"chunk": [{"room_id": ROOM, "sender": MANAGER, "event_id": "$history",
                                   "type": "m.room.message", "content": {
                                       "msgtype": "m.text", "body": f"[{self.sends[-1]}] 补读成功"}}]}
            else:
                data = {"chunk": [], "end": "backfill"}
        elif path.endswith("/sync"):
            cursor = request.url.params.get("since")
            self.cursors.append(cursor)
            data = {"next_batch": "s2" if cursor else "s1"}
            if cursor:
                if self.disconnect:
                    raise httpx.ReadTimeout("offline")
                with database() as conn:
                    state = conn.execute("SELECT * FROM review").fetchone()
                params = {"name": "read_public_chart", "arguments": {
                    "transaction_id": state["txn"], "evidence_id": state["snapshot"]}}
                if not self.limited:
                    result = self.rpc("tools/call", params).json()["result"]
                    self.assertNotIn("SECRET", str(result))
                    chart = json.loads(result["content"][0]["text"])
                    self.assertEqual(chart["bars"][0]["close"], 10)
                    self.assertEqual(chart["metadata"]["snapshot_id"], "original-snapshot")
                content = {"msgtype": "m.text", "body": "> quoted input\n\n收盘 10 元",
                           "m.relates_to": {"m.in_reply_to": {"event_id": "$sent"}}}
                right = {"type": "m.room.message", "sender": MANAGER, "event_id": "$result",
                         "content": content}
                wrong = {**right, "sender": "@other:matrix"}
                unrelated = {**right, "content": {"msgtype": "m.text", "body": "别的会话"}}
                events = [wrong, unrelated] if self.limited else [wrong, unrelated, right, right]
                data["rooms"] = {"join": {ROOM: {"timeline": {"limited": self.limited, "events": events}},
                                           "!other:matrix": {"timeline": {"events": [right]}}}}
        else:
            self.fail(f"Unexpected Matrix endpoint {path}")
        return httpx.Response(200, json=data)

    async def test_public_snapshot_and_response_correlate_and_replay_once(self):
        result = await review_public_research(**INPUT)
        self.assertEqual((result["status"], result["text"], result["evidence_reads"]),
                         ("received", "收盘 10 元", 1))
        self.assertEqual((result["request_event_id"], result["response_event_id"]), ("$sent", "$result"))
        self.assertEqual(await review_public_research(**INPUT), result)
        self.assertEqual(self.sends, [result["transaction_id"]])
        self.assertEqual(self.cursors, [None, "s1"])

    async def test_cursor_recovery_does_not_resend(self):
        self.disconnect = True
        partial = await review_public_research(**INPUT)
        self.assertEqual(partial["status"], "pending")
        self.disconnect = False
        self.assertEqual((await review_public_research(**INPUT))["status"], "received")
        self.assertEqual(self.sends, [partial["transaction_id"]])
        self.assertEqual(self.cursors, [None, "s1", "s1"])

    async def test_ambiguous_send_reuses_identical_matrix_transaction(self):
        self.lost_put = True
        partial = await review_public_research(**INPUT)
        self.assertEqual(partial["status"], "unconfirmed")
        self.lost_put = False
        self.assertEqual((await review_public_research(**INPUT))["status"], "received")
        self.assertEqual(self.sends, [partial["transaction_id"]] * 2)
        self.assertEqual(self.cursors, [None, "s1"])

    async def test_history_gap_is_visible_and_keeps_cursor(self):
        self.limited = True
        self.assertEqual((await review_public_research(**INPUT))["status"], "history_gap")
        self.limited = False
        self.assertEqual((await review_public_research(**INPUT))["status"], "received")
        self.assertEqual(self.cursors, [None, "s1", "s1"])

    async def test_filtered_empty_history_page_does_not_hide_later_reply(self):
        self.recover_history = self.limited = True
        result = await review_public_research(**INPUT)
        self.assertEqual((result["response_event_id"], result["text"]), ("$history", "补读成功"))
        self.assertEqual(result["evidence_reads"], 0)

    async def test_disabled_invalid_input_and_group_room(self):
        with patch.dict(os.environ, {"MAKEMONEY_AGENTTEAMS_ENABLED": "0"}):
            self.assertIsNone(await review_public_research(**INPUT))
        self.assertEqual((await review_public_research(**{**INPUT, "symbol": "账户"}))["status"], "unavailable")
        self.assertEqual(self.cursors, [])
        self.extra_member = True
        self.assertEqual((await review_public_research(**INPUT))["status"], "unavailable")
        self.assertEqual(self.sends, [])

    def test_worker_token_and_only_one_public_tool(self):
        self.assertEqual(self.rpc("tools/list", token="human-token").status_code, 401)
        self.assertEqual(self.rpc("initialize").json()["result"]["protocolVersion"], "2025-06-18")
        tools = self.rpc("tools/list").json()["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["read_public_chart"])
        unknown = self.rpc("tools/call", {"name": "place_order", "arguments": {}}).json()
        self.assertEqual(unknown["error"]["code"], -32602)
        unavailable = self.rpc("tools/call", {"name": "read_public_chart", "arguments": {
            "transaction_id": "mm-" + "0" * 32, "evidence_id": "0" * 64}}).json()
        self.assertTrue(unavailable["result"]["isError"])
