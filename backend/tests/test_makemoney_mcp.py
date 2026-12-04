from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import partial

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.api import team_routes
from app.core.config import settings
from app.core.database import Base, create_database_engine, get_db
from app.core.runtime_guard import get_local_session_token
from app.data.daily_snapshot import snapshot_id
from app.main import app
from app.mcp import auth, server, tools
from app.mcp.artifact_bus import ArtifactBus, artifact_bus
from app.models.entities import (
    AccountHolding,
    BrokerTrade,
    GuardianAccount,
    GuardianJournalScope,
    HoldingImportBatch,
    ManualTradeRecord,
    MonitorRule,
    RiskFetchRecord,
    TeamArtifact,
    TeamSession,
    TradeJournalMemory,
)


AUTH = {"Authorization": "Bearer financial-mcp-test-token"}
SSE_TURN = 612
TOOL_NAMES = {
    "lookup_stock", "get_live_quote", "get_intraday_chart", "get_daily_bars_and_stats", "compare_stocks",
    "run_event_study", "run_strategy_backtest", "get_market_radar", "get_stock_risk_and_news",
    "get_portfolio_and_journal", "draft_action", "present_canvas_view",
}


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("MAKEMONEY_MCP_TOKEN", "financial-mcp-test-token")


@pytest.fixture
def database(tmp_path, monkeypatch):
    engine = create_database_engine(f"sqlite:///{(tmp_path / 'mcp.db').as_posix()}")
    Base.metadata.create_all(engine)

    def get_test_db():
        with Session(engine) as db:
            yield db

    with Session(engine) as db:
        row = TeamSession(title="MCP research", updated_at=datetime(2000, 1, 1))
        db.add(row)
        db.flush()
        session_id = row.id
        db.commit()

    monkeypatch.setitem(app.dependency_overrides, get_db, get_test_db)
    monkeypatch.setattr(server, "dispatch_mcp_tool", partial(tools.dispatch_mcp_tool, db_bind=engine))
    yield engine, session_id
    engine.dispose()


def rpc(method, params=None, *, request_id=1):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def tool_call(name, **arguments):
    return rpc("tools/call", {"name": name, "arguments": arguments})


def tool_content(response, *, is_error=False):
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["isError"] is is_error, result
    assert len(result["content"]) == 1
    assert result["content"][0]["type"] == "text"
    return json.loads(result["content"][0]["text"])


def saved_artifact(engine, artifact_id):
    with Session(engine) as db:
        row = db.get(TeamArtifact, artifact_id)
        assert row is not None and row.artifact_type == "research"
        return row, json.loads(row.payload_json)


def test_generated_token_is_stable_and_environment_takes_precedence(tmp_path, monkeypatch):
    token_dir = tmp_path / "nested"
    monkeypatch.setattr(auth, "DATA_DIR", token_dir)
    monkeypatch.delenv("MAKEMONEY_MCP_TOKEN")
    generated = auth.get_mcp_token()
    assert len(generated) >= 40
    assert (token_dir / "mcp_token.secret").read_text().strip() == generated
    assert auth.get_mcp_token() == generated
    assert auth.verify_mcp_bearer(f"Bearer {generated}")
    assert not auth.verify_mcp_bearer(f"bearer {generated}")
    assert not auth.verify_mcp_bearer("Bearer 无效")
    monkeypatch.setenv("MAKEMONEY_MCP_TOKEN", "  override  ")
    assert auth.get_mcp_token() == "override"
    assert not auth.verify_mcp_bearer(f"Bearer {generated}")


def test_mcp_auth_and_runtime_guard(monkeypatch):
    monkeypatch.setattr(settings, "enforce_session_token", True)
    docker = TestClient(app, base_url="http://host.docker.internal:8000")
    local = TestClient(app, base_url="http://localhost:8000")
    with closing(docker), closing(local):
        for headers in ({}, {"Authorization": "Bearer wrong"}, {"X-MakeMoney-Token": get_local_session_token()}):
            denied = docker.post("/mcp", headers=headers, json=rpc("ping"))
            assert denied.status_code == 401
            assert denied.headers["WWW-Authenticate"] == "Bearer"
        for origin in ("http://localhost:5173", "https://foreign.example", ""):
            denied = docker.post("/mcp", headers={**AUTH, "Origin": origin}, json=rpc("ping"))
            assert denied.status_code == 403
            assert denied.json()["detail"] == "MCP endpoint does not allow browser Origin"
        assert docker.post("/mcp", headers=AUTH, json=rpc("ping")).json()["result"] == {}
        assert docker.get("/api/team/research/capabilities", headers=AUTH).json()["detail"] == "Host must be loopback"
        assert local.post("/api/team/sessions/1/research/2/confirm", headers=AUTH).status_code == 403
    with closing(TestClient(app, root_path="/mounted", base_url="http://host.docker.internal:8000")) as mounted:
        assert mounted.post("/mounted/mcp", headers=AUTH, json=rpc("ping")).json()["result"] == {}
        assert mounted.post("/mounted/mcp", headers={**AUTH, "Origin": ""}, json=rpc("ping")).status_code == 403


def test_protocol_handshake_schemas_and_errors(database):
    client = TestClient(app, base_url="http://host.docker.internal:8000", headers=AUTH)
    try:
        for requested in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "1900-01-01"):
            init = client.post("/mcp", json=rpc("initialize", {"protocolVersion": requested}, request_id="init"))
            expected = "2025-06-18" if requested == "1900-01-01" else requested
            assert init.status_code == 200
            assert init.json() == {"jsonrpc": "2.0", "id": "init", "result": {
                "protocolVersion": expected, "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "makemoney-finance", "version": "1.0.0"},
            }}
        notice = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert notice.status_code == 202 and not notice.content
        listing = client.post("/mcp", json=rpc("tools/list"), headers={"MCP-Protocol-Version": "2025-11-25"})
        assert listing.status_code == 200
        definitions = listing.json()["result"]["tools"]
        assert len(definitions) == len(TOOL_NAMES)
        assert {tool["name"] for tool in definitions} == TOOL_NAMES
        for tool in definitions:
            assert tool["description"]
            schema = tool["inputSchema"]
            assert schema["type"] == "object"
            assert isinstance(schema["properties"], dict)
            assert set(schema.get("required", [])) <= schema["properties"].keys()
            assert all(isinstance(field, dict) for field in schema["properties"].values())
            json.dumps(schema, allow_nan=False)
        assert client.post("/mcp", json=rpc("no/such/method")).json()["error"]["code"] == -32601
        malformed = client.post("/mcp", content=b"{")
        assert malformed.json()["error"]["code"] == -32700
        unsupported = client.post("/mcp", json=rpc("ping"), headers={"MCP-Protocol-Version": "invalid"})
        assert unsupported.status_code == 400
        assert client.post("/mcp", content=b" " * 131073).status_code == 413
        get_response = client.get("/mcp")
        assert get_response.status_code == 405
        assert get_response.headers["Allow"] == "POST"
        assert "error" in tool_content(client.post("/mcp", json=tool_call("execute_order")), is_error=True)
    finally:
        client.close()


@pytest.mark.parametrize("primary", [False, True])
def test_daily_exact_stats_persist_and_reach_active_http_stream(database, monkeypatch, primary):
    engine, session_id = database
    dates = [f"2024-03-{day:02d}" for day in range(4, 9)]
    bars = [dict(zip(("date", "open", "high", "low", "close", "volume"), values)) for values in zip(
        dates, (9, 14, 11, 8, 12), (11, 17, 13, 10, 16), (8, 13, 10, 6, 10),
        (10, 15, 12, 7, 13), (100, 300, 0, 200, 400),
    )]
    bars[-1].update(ma5=11.4, ma10=12.345678, ma20=10.987654)
    spec_calls = []

    def research(spec):
        spec_calls.append(spec)
        return {"bars": bars, "spec": spec, "warnings": [], "metadata": {
            "actual_start": dates[0], "actual_end": dates[-1], "volume_unit": "shares", "source": "frozen bars",
        }}

    async def exercise():
        context_ready = asyncio.Event()
        canvas_received = asyncio.Event()
        canvas_events = []

        async def upstream_chat(db, sid, message, **kwargs):
            yield {"event": "message", "data": {"id": SSE_TURN, "sender_role": "user"}}
            context_ready.set()
            await asyncio.wait_for(canvas_received.wait(), 5)
            yield {"event": "done", "data": {"session_id": sid}}

        async def observe_sse(scope, receive, send):
            async def observe(message):
                body = message.get("body", b"")
                if body.startswith(b"event: artifact\n"):
                    _, data = body.decode().strip().split("\n", 1)
                    canvas_events.append(json.loads(data.removeprefix("data: ")))
                    canvas_received.set()
                await send(message)

            await app(scope, receive, observe)

        monkeypatch.setattr(team_routes, "is_agentteams_primary_enabled", lambda db: primary)
        monkeypatch.setattr(team_routes, "stream_agentteams_chat" if primary else "stream_workspace_chat", upstream_chat)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=observe_sse),
                                     base_url="http://localhost:8000") as client:
            chat = asyncio.create_task(client.post(f"/api/team/sessions/{session_id}/chat", json={
                "message": "Show the verified daily chart", "workspace": True, "account_id": 71,
            }))
            try:
                await asyncio.wait_for(context_ready.wait(), 5)
                turn = artifact_bus.get_turn_context(session_id)
                assert (turn.turn_id, turn.account_id, turn.primary) == (SSE_TURN, 71, primary)
                assert not chat.done()
                response = await client.post("/mcp", headers=AUTH, json=tool_call(
                    "get_daily_bars_and_stats", symbol="600519", ma_windows=[5, 10, 20],
                    include_intraday=False, session_id=None if primary else str(session_id),
                ))
                payload = tool_content(response)
                chat_response = await asyncio.wait_for(chat, 5)
            finally:
                if not chat.done():
                    chat.cancel()
                    await asyncio.gather(chat, return_exceptions=True)

        assert chat_response.status_code == 200
        assert chat_response.text.index("event: artifact") < chat_response.text.index("event: done")
        assert len(canvas_events) == 1
        assert canvas_events[0]["id"] == payload["artifact_id"]
        assert canvas_events[0]["payload"]["stats"] == payload["stats"]
        assert artifact_bus.get_turn_context(session_id) is None
        return payload

    monkeypatch.setattr(tools, "run_daily_research", research)
    payload = asyncio.run(exercise())
    assert spec_calls[0]["recent_bars"] == 22
    stats = payload["stats"]
    expected = {
        "bar_count": 5, "actual_start": dates[0], "actual_end": dates[-1], "first_open": 9,
        "first_close": 10, "last_close": 13, "mean_close": 11.4, "median_close": 12,
        "vwap": 12.1, "period_high": 17, "period_high_date": dates[1], "period_low": 6,
        "period_low_date": dates[3], "max_drawdown_peak_date": dates[1], "max_drawdown_trough_date": dates[3],
        "avg_volume": 200, "total_volume": 1000, "volume_unit": "shares",
        "latest_ma": {"ma5": 11.4, "ma10": 12.3457, "ma20": 10.9877},
    }
    assert {key: stats[key] for key in expected} == expected
    assert stats["period_change_pct"] == pytest.approx(30)
    assert stats["max_drawdown_pct"] == pytest.approx(53.3333, abs=0.0001)
    assert "bars" not in payload and len(payload["recent_bars_tail"]) == 5
    row, data = saved_artifact(engine, payload["artifact_id"])
    assert row.session_id == session_id and row.ref_id == str(SSE_TURN)
    assert data["kind"] == "kline" and data["turn_id"] == SSE_TURN and data["version"] == 1
    assert data["mcp_tool"] == "get_daily_bars_and_stats" and data["bars"] == bars
    with Session(engine) as db:
        assert db.get(TeamSession, session_id).updated_at > datetime(2000, 1, 1)

    standalone = tools.dispatch_mcp_tool("get_daily_bars_and_stats", {
        "symbol": "600519", "start_date": dates[0], "end_date": dates[-1],
        "include_intraday": False, "include_bars": True,
    }, db_bind=engine)
    assert standalone["artifact_id"] is None and standalone["bars"] == bars
    assert spec_calls[-1]["start_date"] == dates[0] and spec_calls[-1].get("recent_bars") is None


def test_unique_primary_session_id_counts_distinct_primary_sessions():
    async def exercise():
        bus = ArtifactBus()
        assert bus.unique_primary_session_id() is None
        bus.register_stream(1, primary=False)
        assert bus.unique_primary_session_id() is None
        bus.register_stream(2, primary=True)
        assert bus.unique_primary_session_id() == 2
        bus.register_stream(2, primary=True)
        assert bus.unique_primary_session_id() == 2
        other, _ = bus.register_stream(1, primary=True)
        assert bus.unique_primary_session_id() is None
        bus.unregister_stream(1, other)
        assert bus.unique_primary_session_id() == 2

    asyncio.run(exercise())


def test_bus_multicasts_committed_public_artifact_and_isolates_sessions(database):
    engine, session_id = database
    payload = {"kind": "kline", "title": "Fixture", "value": float("inf"), "snapshot": {"private": True}}

    async def exercise():
        first, queue_a = artifact_bus.register_stream(session_id, turn_id=13, account_id=2)
        second, queue_b = artifact_bus.register_stream(session_id, turn_id=14, account_id=3)
        other, other_queue = artifact_bus.register_stream(session_id + 1, turn_id=15)
        try:
            assert artifact_bus.get_turn_context(session_id).turn_id == 14
            saved = await asyncio.to_thread(artifact_bus.publish_research_artifact, session_id, payload,
                                            tool_name="test_fixture", db_bind=engine)
            received = {"event": "artifact", "data": saved}
            assert await asyncio.wait_for(queue_a.get(), 1) == received
            assert await asyncio.wait_for(queue_b.get(), 1) == received
            assert other_queue.empty()
            assert saved["payload"]["value"] is None
            assert "snapshot" not in saved["payload"]
            assert saved_artifact(engine, saved["id"])[1]["turn_id"] == 14
            assert await asyncio.to_thread(artifact_bus.publish_research_artifact, session_id + 1, payload,
                                           tool_name="test_fixture", db_bind=engine) is None
            assert other_queue.empty()
        finally:
            artifact_bus.unregister_stream(session_id, first)
            artifact_bus.unregister_stream(session_id, second)
            artifact_bus.unregister_stream(session_id + 1, other)
        assert artifact_bus.get_turn_context(session_id) is None

    asyncio.run(exercise())


def test_artifact_published_immediately_before_chat_done_reaches_client(database, monkeypatch):
    engine, session_id = database

    async def upstream_chat(db, sid, message):
        yield {"event": "message", "data": {"id": SSE_TURN, "sender_role": "user"}}
        # Pause this event loop until the worker schedules its queue callback.
        with ThreadPoolExecutor(max_workers=1) as worker:
            worker.submit(artifact_bus.publish_research_artifact, session_id, {"kind": "market"},
                          tool_name="get_market_radar", db_bind=engine).result(timeout=5)
        yield {"event": "done", "data": {"session_id": sid}}

    monkeypatch.setattr(team_routes, "stream_team_chat", upstream_chat)
    with closing(TestClient(app, base_url="http://localhost:8000")) as client:
        response = client.post(f"/api/team/sessions/{session_id}/chat", json={"message": "Market session"})
    names = [line for line in response.text.splitlines() if line.startswith("event:")]
    assert response.status_code == 200 and names == ["event: message", "event: artifact", "event: done"]


def test_lookup_and_live_quotes_preserve_missing_values(database, monkeypatch):
    engine, _ = database
    catalog = {"symbol": "600519", "name": "贵州茅台"}
    monkeypatch.setattr(tools, "lookup_stocks", lambda query, limit: {"items": [catalog], "partial": False})
    monkeypatch.setattr(tools, "stock_profile", lambda code: {**catalog, "industry": "白酒"})
    monkeypatch.setattr(tools, "fetch_live_quote_ticks", lambda codes: {"600519": {
        "symbol": "600519", "price": 101.0, "as_of": "2024-03-04T10:00:00+08:00", "source": "fixture",
    }})
    monkeypatch.setattr(tools.market_data, "get_stock_info", lambda code: {"pe_ttm": 20, "pb": 0, "name": "贵州茅台"})
    lookup = tools.dispatch_mcp_tool("lookup_stock", {"query": "600519"}, db_bind=engine)
    assert lookup["count"] == 1 and lookup["matches"][0]["symbol"] == "600519"
    assert "白酒" in json.dumps(lookup, ensure_ascii=False)
    quotes = tools.dispatch_mcp_tool("get_live_quote", {"symbols": ["贵州茅台", "000858"]}, db_bind=engine)
    assert quotes["missing_symbols"] == ["000858"]
    assert quotes["as_of"] == "2024-03-04T10:00:00+08:00"
    assert quotes["quotes"]["600519"]["price"] == 101
    assert quotes["quotes"]["600519"]["pe_ttm"] == 20
    assert quotes["quotes"]["600519"]["pb"] is None
    assert quotes["quotes"]["600519"]["missing_valuations"] == ["pb"]

    valuation_as_of = "2024-03-04T10:00:10+08:00"
    monkeypatch.setattr(tools.market_data, "get_stock_info", lambda code: {"pe_ttm": 0, "pb": 2, "as_of": valuation_as_of})
    enriched = tools.dispatch_mcp_tool("get_live_quote", {"symbols": ["600519"]}, db_bind=engine)["quotes"]["600519"]
    assert (enriched["pe_ttm"], enriched["pb"], enriched["valuation_as_of"]) == (0, 2, valuation_as_of)
    assert enriched["missing_valuations"] == []


def test_intraday_output_is_compact_but_artifact_keeps_points(database, monkeypatch):
    engine, session_id = database
    as_of = "2024-03-05T10:31:00+08:00"
    points = [{"timestamp": 1709602200 + i * 60, "date": day, "price": price,
               "avg_price": average, "avg_price_basis": "turnover", "change_pct": change, "volume": 200}
              for i, (day, price, average, change) in enumerate([
        ("2024-03-04", 98, 99.0, -2), ("2024-03-05", 103, 101.0, 3), ("2024-03-05", 101, 100.25, 1),
    ])]
    series = {"symbol": "600519", "span": "5d", "source": "verified fixture", "points": points, "quote": {
        "name": "贵州茅台", "price": 101, "prev_close": 100, "as_of": as_of, "is_live": True,
        "date": "2024-03-05", "high": 103, "low": 101, "change_pct": 1,
    }}
    monkeypatch.setattr(tools, "fetch_intraday_series", lambda code, span: series)
    output = tools.dispatch_mcp_tool("get_intraday_chart", {
        "symbol": "600519", "span": "5d", "session_id": session_id,
    }, db_bind=engine)
    assert {key: output[key] for key in (
        "symbol", "span", "prev_close", "latest_price", "latest_avg_price", "high", "low", "change_pct",
        "point_count", "as_of", "is_live",
    )} == {"symbol": "600519", "span": "5d", "prev_close": 100, "latest_price": 101,
           "latest_avg_price": 100.25, "high": 103, "low": 98, "change_pct": 1, "point_count": 3,
           "as_of": as_of, "is_live": True}
    assert "points" not in output and "intraday" not in output
    artifact = saved_artifact(engine, output["artifact_id"])[1]
    assert artifact["kind"] == "intraday" and artifact["intraday"]["points"] == points

    points[-1]["avg_price_basis"] = "sample_mean"
    fallback = tools.dispatch_mcp_tool("get_intraday_chart", {"symbol": "600519", "span": "5d"}, db_bind=engine)
    assert fallback["latest_price"] == 101
    assert fallback["latest_avg_price"] is None and fallback["warnings"]


def quant_snapshot(symbol):
    candles = []
    current = date(2024, 3, 4)
    while len(candles) < 50:
        close = (20 if symbol == "600519" else 30) + len(candles) / 10
        if current.weekday() < 5:
            candles.append({"date": current.isoformat(), "open": close - 0.04, "high": close + 0.05,
                            "low": close - 0.07, "close": close, "volume": 1000})
        current += timedelta(days=1)
    first, last = candles[0]["date"], candles[-1]["date"]
    snapshot = {"symbol": symbol, "bars": candles, "source": "frozen quant fixture", "volume_unit": "shares",
                "adjustment": "qfq", "as_of": f"{last}T15:00:00+08:00", "requested_end": last,
                "fetched_start": first, "fetched_end": last, "missing_dates": [], "invalid_dates": [],
                "calendar_start": first, "calendar_end": last, "calendar_source": "fixture calendar"}
    snapshot["snapshot_id"] = snapshot_id(snapshot)
    return snapshot


def test_daily_intraday_uses_same_candle_and_warmup_logic_as_chart(database, monkeypatch):
    engine, _ = database
    snapshot = quant_snapshot("600519")
    today = (date.fromisoformat(snapshot["fetched_end"]) + timedelta(days=3)).isoformat()
    now = datetime.fromisoformat(f"{today}T10:00:00+08:00")

    class Clock:
        @staticmethod
        def now(zone):
            return now.astimezone(zone)

    monkeypatch.setattr(tools, "datetime", Clock)
    monkeypatch.setattr("app.quant.daily_research.load_snapshot", lambda rules: snapshot)
    quote_calls = []

    def quote(codes):
        quote_calls.append(codes)
        return {"600519": {"date": today, "as_of": now.isoformat(), "open": 25, "high": 27, "low": 24,
                           "price": 26, "volume": 2000, "source": "fixture quote"}}

    monkeypatch.setattr(tools, "fetch_live_quote_ticks", quote)
    arguments = {"symbol": "600519", "recent_bars": 3, "ma_windows": [5, 10, 20], "include_bars": True}
    live = tools.dispatch_mcp_tool("get_daily_bars_and_stats", arguments, db_bind=engine)
    closed = tools.dispatch_mcp_tool("get_daily_bars_and_stats", {**arguments, "include_intraday": False}, db_bind=engine)
    dated = tools.dispatch_mcp_tool("get_daily_bars_and_stats", {**arguments, "end_date": snapshot["fetched_end"]}, db_bind=engine)
    assert quote_calls == [["600519"]]
    assert live["metadata"]["has_intraday_bar"] and not closed["metadata"]["has_intraday_bar"]
    assert not dated["metadata"]["has_intraday_bar"] and dated["stats"]["actual_end"] == snapshot["fetched_end"]
    assert live["bars"][:-1] == closed["bars"] and live["stats"]["actual_end"] == today
    today_bar = live["bars"][-1]
    assert (today_bar["date"], today_bar["close"], today_bar["volume"], today_bar["is_intraday"]) == (today, 26, 2000, True)
    for window in (5, 10, 20):
        expected = (26 + sum(bar["close"] for bar in snapshot["bars"][-(window - 1):])) / window
        assert today_bar[f"ma{window}"] == pytest.approx(expected)


@pytest.mark.parametrize("primary_count", [0, 2])
def test_sessionless_tools_do_not_publish_without_a_unique_primary(database, monkeypatch, primary_count):
    engine, session_id = database
    monkeypatch.setattr("app.quant.daily_research.load_snapshot", lambda rules: quant_snapshot(rules.symbol))
    with Session(engine) as db:
        other = TeamSession(title="Concurrent research")
        db.add(other)
        db.flush()
        other_id = other.id
        db.commit()

    async def exercise():
        streams = [(sid, *artifact_bus.register_stream(sid, turn_id=10, primary=True))
                   for sid in (session_id, other_id)[:primary_count]]
        try:
            daily = await asyncio.to_thread(tools.dispatch_mcp_tool, "get_daily_bars_and_stats", {
                "symbol": "600519", "include_intraday": False, "session_id": None,
            }, db_bind=engine)
            draft = await asyncio.to_thread(tools.dispatch_mcp_tool, "draft_action", {
                "kind": "reminder", "symbol": "600519", "rule_type": "PRICE_ABOVE", "threshold": 100,
                "session_id": None,
            }, db_bind=engine)
            assert daily["artifact_id"] is None and draft["artifact_id"] is None
            assert all(queue.empty() for _, _, queue in streams)
        finally:
            for sid, subscription, _ in streams:
                artifact_bus.unregister_stream(sid, subscription)

    asyncio.run(exercise())
    with Session(engine) as db:
        assert db.scalars(select(TeamArtifact)).all() == []


def test_present_canvas_view_publishes_table_and_metrics_to_active_primary_session(database):
    engine, session_id = database
    metrics = [
        {"label": "平均收盘价", "value": 100.5, "note": "两日均值", "tone": "neutral"},
        {"label": "区间涨跌幅", "value": "+1%", "note": None, "tone": "up"},
    ]
    columns = ["日期", "收盘价", "MA5"]
    rows = [
        {"日期": "2024-03-04", "收盘价": 100, "MA5": None},
        {"日期": "2024-03-05", "收盘价": 101, "MA5": 99.5},
    ]
    footnotes = ["数据口径：前复权日线"]
    arguments = {"title": "均线明细", "summary": "区间均线与收盘价", "session_id": None}

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=AUTH) as client:
            subscription, queue = artifact_bus.register_stream(session_id, turn_id=88, primary=True)
            try:
                response = await client.post("/mcp", json=tool_call(
                    "present_canvas_view", **arguments, kind="table", symbol="600519",
                    metrics=metrics, columns=columns, rows=rows, footnotes=footnotes,
                ))
                output = tool_content(response)
                artifact_id = output["artifact_id"]
                assert isinstance(artifact_id, int)
                assert output["status"] == "PRESENTED" and output["symbol"] == "600519"
                assert (output["metric_count"], output["row_count"]) == (2, 2)

                event = await asyncio.wait_for(queue.get(), 1)
                assert event["event"] == "artifact" and event["data"]["id"] == artifact_id
                row, payload = saved_artifact(engine, artifact_id)
                assert row.session_id == session_id and event["data"]["payload"] == payload
                assert payload["kind"] == "table" and payload["mcp_tool"] == "present_canvas_view"
                assert payload["turn_id"] == 88
                assert payload["metrics_cards"] == metrics and payload["columns"] == columns
                assert payload["rows"] == rows and payload["footnotes"] == footnotes
            finally:
                artifact_bus.unregister_stream(session_id, subscription)

            output = tool_content(await client.post("/mcp", json=tool_call(
                "present_canvas_view", **arguments, kind="metrics", metrics=metrics,
            )))
            assert output["status"] == "PREPARED_WITHOUT_SESSION" and output["artifact_id"] is None
            assert output["kind"] == "metrics"

            for invalid in (
                {"metrics": [], "rows": []},
                {"metrics": [{"label": "均价", "value": float("nan")}]},
                {"rows": [{"均价": float("inf")}]},
                {"metrics": metrics, "extra": True},
            ):
                body = json.dumps(tool_call("present_canvas_view", **arguments, **invalid))
                tool_content(await client.post("/mcp", content=body), is_error=True)
            return artifact_id

    artifact_id = asyncio.run(exercise())
    with Session(engine) as db:
        assert db.scalars(select(TeamArtifact.id)).all() == [artifact_id]


def test_comparison_uses_common_window_with_compact_per_symbol_stats(database, monkeypatch):
    engine, session_id = database
    monkeypatch.setattr("app.quant.daily_research.load_snapshot", lambda rules: quant_snapshot(rules.symbol))
    output = tools.dispatch_mcp_tool("compare_stocks", {
        "symbols": ["600519", "000858"], "recent_bars": 5, "session_id": session_id,
    }, db_bind=engine)
    dates = [bar["date"] for bar in quant_snapshot("600519")["bars"][-5:]]
    assert (output["actual_start"], output["actual_end"]) == (dates[0], dates[-1])
    by_code = {row["symbol"]: row for row in output["specimens"]}
    assert by_code["600519"]["mean_close"] == pytest.approx(24.7)
    assert by_code["000858"]["first_close"] == pytest.approx(34.5)
    assert by_code["000858"]["last_close"] == pytest.approx(34.9)
    assert by_code["000858"]["return_pct"] == pytest.approx((34.9 / 34.5 - 1) * 100, abs=0.01)
    assert by_code["600519"]["high"] == pytest.approx(24.95)
    assert by_code["600519"]["low"] == pytest.approx(24.43)
    assert all("bars" not in row for row in by_code.values())
    artifact = saved_artifact(engine, output["artifact_id"])[1]
    assert artifact["kind"] == "compare" and len(artifact["series"]) == 2
    assert all(len(row["values"]) == 5 for row in artifact["series"])


@pytest.mark.parametrize("name,kind", [("run_event_study", "event_study"), ("run_strategy_backtest", "strategy")])
def test_quant_research_returns_engine_results_and_full_canvas_artifact(database, monkeypatch, name, kind):
    engine, session_id = database
    monkeypatch.setattr("app.quant.daily_research.load_snapshot", lambda rules: quant_snapshot(rules.symbol))
    output = tools.dispatch_mcp_tool(name, {
        "symbol": "600519", "conditions": [{"kind": "above_ma", "window": 2}],
        "hold_days": 2, "recent_bars": 30, "session_id": session_id,
    }, db_bind=engine)
    saved = saved_artifact(engine, output["artifact_id"])[1]
    assert saved["kind"] == kind and len(saved["bars"]) == 30
    assert output["metadata"]["source"] == "frozen quant fixture" and "warnings" in output
    assert "bars" not in output and "snapshot" not in output
    if kind == "event_study":
        study = output["event_study"]
        assert study["signal_count"] == 30 and study["complete_count"] == 28
        samples = study.get("samples", output.get("signal_samples"))
        assert len(samples) == 10
        assert {"signal_date", "entry_date", "exit_date", "return_pct", "complete"} <= samples[0].keys()
        assert len(saved["event_study"]["samples"]) == 30
    else:
        assert output["backtest"]["metrics"] == saved["backtest"]["metrics"]
        assert output["backtest"]["metrics"]["closed_trades"] > 5
        assert output["backtest"]["assumptions"] == saved["backtest"]["assumptions"]
        assert output["trades"] == saved["backtest"]["trades"][-10:]
        assert output["unfilled_count"] >= 0


def test_market_radar_and_cached_risk_publish_canvas_kinds(database, monkeypatch):
    engine, session_id = database
    radar = {"advancing": 2, "declining": 3, "flat": 4, "limit_up": 1, "limit_down": 0, "top_sectors": [],
             "bottom_sectors": [], "sentiment_score": 48, "sentiment_label": "fixture", "source": "frozen radar"}
    monkeypatch.setattr(tools.market_data, "get_market_radar", lambda: radar)
    output = tools.dispatch_mcp_tool("get_market_radar", {"session_id": session_id}, db_bind=engine)
    assert {key: output[key] for key in ("advancing", "declining", "flat", "limit_up", "limit_down")} == {
        "advancing": 2, "declining": 3, "flat": 4, "limit_up": 1, "limit_down": 0,
    }
    assert saved_artifact(engine, output["artifact_id"])[1]["kind"] == "market"

    with Session(engine) as db:
        for status, fetched_at in [("ERROR", "2024-03-05T09:00:00+08:00"), ("PARTIAL", "2024-03-05T10:00:00+08:00")]:
            db.add(RiskFetchRecord(exchange="SH", symbol="600519", domain="PLEDGE", window_start=date(2024, 3, 4),
                                   window_end=date(2024, 3, 5), status=status, completeness="PARTIAL", fetched_at=fetched_at))
        db.commit()

    monkeypatch.setattr(tools, "_news", lambda plan: {"kind": "events", "title": "Timeline", "summary": "Verified events",
                        "events": [{"date": "2024-03-05", "title": f"Event {i}"} for i in range(20)], "missing": []})
    monkeypatch.setattr(tools, "_financials", lambda plan: {"example": [{"报告期": f"200{i}-12-31"} for i in range(9)],
                        "missing": []})
    output = tools.dispatch_mcp_tool("get_stock_risk_and_news", {
        "symbol": "600519", "include_disclosure": False, "include_financials": True, "session_id": session_id,
    }, db_bind=engine)
    domains = output["risk_domains"]
    assert set(domains) == {"DISCLOSURE", "FINANCIAL", "LITIGATION", "PLEDGE", "UNLOCK"}
    assert domains["PLEDGE"]["status"] == "PARTIAL"
    assert len(output["events"]) == 15 and len(output["financials"]) == 8
    assert saved_artifact(engine, output["artifact_id"])[1]["kind"] == "events"


def test_portfolio_scope_quotes_journal_and_fills_without_writes(database, monkeypatch):
    engine, session_id = database
    with Session(engine) as db:
        account = GuardianAccount(name="Manual ledger", mode="MANUAL_TRACK", revision=4)
        other = GuardianAccount(name="Other account", mode="QMT_SIM")
        db.add_all([account, other])
        db.flush()
        account_id, other_id = account.id, other.id
        batch = HoldingImportBatch(account_id=account_id, base_revision=0, source_kind="fixture", file_hash="fixture",
                                   kind="TRADE", coverage="PARTIAL", captured_at="2024-03-05T10:00:00+08:00",
                                   warnings=[], status="CONFIRMED")
        db.add(batch)
        db.flush()
        db.add_all([
            AccountHolding(account_id=account_id, exchange="SH", symbol="600519", quantity=100, avg_cost="90"),
            AccountHolding(account_id=other_id, exchange="SH", symbol="600519", quantity=200, avg_cost="80"),
            ManualTradeRecord(account_id=account_id, batch_id=batch.id, trade_date="2024-03-04", exchange="SH",
                              symbol="600519", broker_trade_id="manual", side="BUY", quantity=100, price="90"),
            BrokerTrade(account_id=account_id, broker_trading_day="2024-03-05", exchange="SH", symbol="600519",
                        broker_trade_id="broker", broker_order_id="1", side="BUY", quantity=50, price="91", source="fixture"),
            BrokerTrade(account_id=other_id, broker_trading_day="2024-03-06", exchange="SH", symbol="600519",
                        broker_trade_id="private-other", broker_order_id="1", side="BUY", quantity=25, price="88", source="fixture"),
            MonitorRule(symbol="600519", rule_type="PRICE_ABOVE", threshold=110, action_side="ALERT", quantity=0),
            MonitorRule(symbol="600519", rule_type="PRICE_BELOW", threshold=80, action_side="ALERT", quantity=0, status="PAUSED"),
            MonitorRule(symbol="000858", rule_type="PRICE_ABOVE", threshold=100, action_side="ALERT", quantity=0),
        ])
        memories = [TradeJournalMemory(title=title, content=title, symbol=symbol) for title, symbol in [
            ("Global", "600519"), ("Mine", "600519"), ("Private to other account", "600519"), ("Wrong stock", "000858"),
        ]]
        db.add_all(memories)
        db.flush()
        db.add_all([GuardianJournalScope(memory_id=memories[1].id, account_id=account_id),
                    GuardianJournalScope(memory_id=memories[2].id, account_id=other_id)])
        db.commit()

    monkeypatch.setattr(tools.market_data, "get_stock_info", lambda symbol: {
        "price": 101, "as_of": "2024-03-05T10:00:00+08:00",
    })
    writes = []

    @event.listens_for(engine, "before_cursor_execute")
    def collect_writes(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith(("INSERT ", "UPDATE ", "DELETE ")):
            writes.append(statement)

    standalone = tools.dispatch_mcp_tool("get_portfolio_and_journal", {"symbol": "600519"}, db_bind=engine)
    assert writes == [] and standalone["artifact_id"] is None
    assert standalone["account"]["id"] == account_id
    assert {account["id"] for account in standalone["accounts"]} == {account_id, other_id}
    assert standalone["known_market_value"] == 10100
    assert len(standalone["holdings"]) == 1
    holding = standalone["holdings"][0]
    assert (holding["quantity"], holding["market_value"], holding["weight_pct"]) == (100, 10100, 100)
    assert {memory["title"] for memory in standalone["journal_memories"]} == {"Global", "Mine"}
    assert [fill["broker_trade_id"] for fill in standalone["recent_fills"]] == ["broker", "manual"]
    assert [rule["threshold"] for rule in standalone["active_monitor_rules"]] == [110]

    async def exercise():
        subscription, queue = artifact_bus.register_stream(session_id, turn_id=10, account_id=other_id, primary=True)
        try:
            implicit = await asyncio.to_thread(tools.dispatch_mcp_tool, "get_portfolio_and_journal",
                                               {"session_id": None}, db_bind=engine)
            assert implicit["account"]["id"] == other_id
            frame = await asyncio.wait_for(queue.get(), 1)
            assert frame["event"] == "artifact" and frame["data"]["id"] == implicit["artifact_id"]
            row, payload = saved_artifact(engine, implicit["artifact_id"])
            assert (row.session_id, payload["turn_id"], payload["account"]["id"]) == (session_id, 10, other_id)
            explicit = await asyncio.to_thread(tools.dispatch_mcp_tool, "get_portfolio_and_journal",
                                               {"session_id": session_id, "account_id": account_id}, db_bind=engine)
            assert explicit["account"]["id"] == account_id
            return explicit
        finally:
            artifact_bus.unregister_stream(session_id, subscription)

    published = asyncio.run(exercise())
    assert len(writes) == 4 and all("team_artifacts" in sql or "team_sessions" in sql for sql in writes)
    assert saved_artifact(engine, published["artifact_id"])[1]["kind"] == "portfolio"


def test_empty_portfolio_without_an_account_is_explicit(database):
    engine, _ = database
    output = tools.dispatch_mcp_tool("get_portfolio_and_journal", {}, db_bind=engine)
    assert output["accounts"] == [] and output["account"] is None and output["holdings"] == []
    assert output["recent_fills"] == [] and output["artifact_id"] is None


def test_sessionless_holding_draft_inherits_primary_account_and_turn(database):
    engine, session_id = database
    with Session(engine) as db:
        account = GuardianAccount(name="Active ledger", mode="MANUAL_TRACK", revision=4)
        db.add(account)
        db.flush()
        account_id = account.id
        db.commit()

    async def exercise():
        subscription, queue = artifact_bus.register_stream(session_id, turn_id=11, account_id=account_id, primary=True)
        arguments = {"kind": "holding", "symbol": "600519", "quantity": 100, "session_id": None}
        try:
            output = await asyncio.to_thread(tools.dispatch_mcp_tool, "draft_action", arguments, db_bind=engine)
            frame = await asyncio.wait_for(queue.get(), 1)
            assert frame["event"] == "artifact" and frame["data"]["id"] == output["artifact_id"]
            row, payload = saved_artifact(engine, output["artifact_id"])
            assert (row.session_id, row.ref_id, payload["turn_id"]) == (session_id, "11", 11)
            assert payload["account"]["id"] == account_id and payload["holding"]["expected_revision"] == 4

            unknown_id = session_id + 1
            with pytest.raises(ValueError, match=f"Unknown MakeMoney team session: {unknown_id}"):
                await asyncio.to_thread(tools.dispatch_mcp_tool, "draft_action", {
                    **arguments, "session_id": unknown_id, "account_id": account_id,
                }, db_bind=engine)
            assert queue.empty()
        finally:
            artifact_bus.unregister_stream(session_id, subscription)

    asyncio.run(exercise())


def test_drafts_require_human_confirmation_and_existing_endpoint_can_apply_them(database, monkeypatch):
    engine, session_id = database
    monkeypatch.setattr(settings, "enforce_session_token", True)
    with Session(engine) as db:
        manual = GuardianAccount(name="My ledger", mode="MANUAL_TRACK", revision=4)
        live = GuardianAccount(name="Live ledger", mode="QMT_LIVE")
        db.add_all([manual, live])
        db.flush()
        manual_id, live_id = manual.id, live.id
        db.commit()

    with closing(TestClient(app, base_url="http://localhost:8000")) as client:
        def draft(**arguments):
            return client.post("/mcp", headers=AUTH, json=tool_call("draft_action", session_id=session_id, **arguments))

        for invalid in (
            {"kind": "reminder", "rule_type": "PRICE_ABOVE", "threshold": 0},
            {"kind": "reminder", "rule_type": "CHANGE_PCT_ABOVE", "threshold": -1},
            {"kind": "reminder", "rule_type": "CHANGE_PCT_BELOW", "threshold": 101},
            {"kind": "holding", "account_id": manual_id, "quantity": -1},
            {"kind": "holding", "account_id": live_id, "quantity": 100},
        ):
            assert tool_content(draft(symbol="600519", **invalid), is_error=True)["error"]

        reminder = tool_content(draft(kind="reminder", symbol="600519", rule_type="CHANGE_PCT_BELOW", threshold=3))
        holding = tool_content(draft(kind="holding", symbol="600519", quantity=100, avg_cost=109.25, account_id=manual_id))
        with Session(engine) as db:
            assert db.scalars(select(MonitorRule)).all() == []
            assert db.scalars(select(AccountHolding)).all() == []
            assert db.get(GuardianAccount, manual_id).revision == 4
            assert len(db.scalars(select(TeamArtifact)).all()) == 2

        for output in (reminder, holding):
            assert output["status"] == "DRAFT_CREATED"
            assert output["requires_human_confirmation"] is True
        reminder_payload = saved_artifact(engine, reminder["artifact_id"])[1]
        assert reminder_payload["reminder"]["threshold"] == -3
        assert reminder_payload["reminder"]["action_side"] == "ALERT"
        assert reminder_payload["reminder"]["execution_mode"] == "NOTIFY_ONLY"
        assert reminder_payload["reminder"]["quantity"] == 0 and reminder_payload["reminder"]["one_shot"]
        holding_payload = saved_artifact(engine, holding["artifact_id"])[1]
        assert holding_payload["account"]["id"] == manual_id
        assert holding_payload["holding"]["expected_revision"] == 4

        confirm = f"/api/team/sessions/{session_id}/research"
        assert client.post(f"{confirm}/{reminder['artifact_id']}/confirm", headers=AUTH).status_code == 403
        local_auth = {"X-MakeMoney-Token": get_local_session_token()}
        reminder_confirm = client.post(f"{confirm}/{reminder['artifact_id']}/confirm", headers=local_auth, json={"threshold": 2})
        assert reminder_confirm.status_code == 200, reminder_confirm.text
        holding_path = f"{confirm}/{holding['artifact_id']}/confirm"
        assert client.post(holding_path, headers=local_auth, json={"account_id": live_id}).status_code == 409
        confirmed = client.post(holding_path, headers=local_auth, json={"account_id": manual_id, "quantity": 123})
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json() == client.post(holding_path, headers=local_auth, json={"account_id": manual_id}).json()

    with Session(engine) as db:
        rule = db.scalars(select(MonitorRule)).one()
        row = db.scalars(select(AccountHolding)).one()
        assert (rule.threshold, rule.execution_mode) == (-2, "NOTIFY_ONLY")
        assert (row.account_id, row.quantity, Decimal(row.avg_cost)) == (manual_id, 123, Decimal("109.25"))
        assert db.get(GuardianAccount, manual_id).revision == 5
