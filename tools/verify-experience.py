"""Exercise the isolated experience release with live market data."""
from __future__ import annotations

import argparse
import json
import uuid
from urllib.request import ProxyHandler, Request, build_opener


def verify(base: str) -> None:
    http = build_opener(ProxyHandler({}))

    def get(path: str, payload: dict | None = None, token: str | None = None):
        headers = {}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["X-MakeMoney-Token"] = token
        data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        with http.open(Request(f"{base}{path}", data=data, headers=headers), timeout=45) as response:
            raw = response.read().decode("utf-8")
        return raw if path.endswith("/chat") else json.loads(raw)

    assert get("/health")["status"] == "ok"
    startup = get("/api/runtime/bootstrap")
    assert startup["instance_locked"]
    profile = get("/api/team/roster")
    session_id = get("/api/team/sessions", {"title": "体验版真实行情验收"})["id"]
    endpoint = f"/api/team/sessions/{session_id}"

    def question(text: str, previous: dict | None = None, spec: dict | None = None) -> dict:
        request = {"workspace": True, "message": text, "client_request_id": uuid.uuid4().hex}
        if previous:
            request["artifact_id"] = previous["id"]
        if spec:
            request["run_spec"] = spec
        raw = get(f"{endpoint}/chat", request)
        frames = dict((event.removeprefix("event: "), json.loads(payload.removeprefix("data: ")))
                      for frame in raw.strip().split("\n\n") for event, payload in [frame.split("\n", 1)])
        assert "done" in frames and "artifact" in frames, raw[-200:]
        artifact = frames["artifact"]
        assert artifact["payload"]["turn_id"] and artifact["payload"]["kind"] != "missing", artifact["payload"]["summary"]
        return artifact

    chart = question("看贵州茅台 2024 年 1 月 1 日到 6 月 30 日的日K，叠加20日均线")
    data = chart["payload"]
    assert data["kind"] == "kline" and len(data["bars"]) == 117, data["summary"]
    metadata = data["metadata"]
    assert metadata["actual_start"] == "2024-01-02" and metadata["actual_end"] == "2024-06-28"
    assert data["bars"][0]["ma20"] > 0 and data["bars"][-1]["close"] > 0
    event = question("收盘突破此前20日最高价，并且成交量超过此前5日均量1.5倍，之后5个交易日怎么走？", chart)
    assert event["payload"]["kind"] == "event_study"
    study = event["payload"]["event_study"]
    assert study["signal_count"] >= 1
    preview = question("次日开盘买，持有五个交易日，第五天收盘卖，仓位50%，本金100万", event)
    assert preview["payload"]["kind"] == "strategy_draft"
    simulated = question("运行这条策略", preview, preview["payload"]["spec"])
    assert simulated["payload"]["kind"] == "strategy"
    backtest = simulated["payload"]["backtest"]
    assert backtest["metrics"]["closed_trades"] >= 1
    altered = question("把量能门槛改成5倍", simulated)
    revision = question("运行策略", altered, altered["payload"]["spec"])
    assert revision["payload"]["comparison"]["removed_signals"]
    saved = get(endpoint)["artifacts"]
    assert len(saved) >= 6 and metadata["snapshot_id"] == revision["payload"]["metadata"]["snapshot_id"]
    assert all("snapshot" not in item["payload"] for item in saved)

    comparison = question("和五粮液比呢", chart)["payload"]
    assert comparison["kind"] == "compare" and len(comparison["series"]) == 2
    assert all(item["values"][0]["value"] == 100 for item in comparison["series"])
    reminder = question("茅台比昨收跌3%时提醒我")
    updated = question("改成2%", reminder)
    assert updated["payload"]["reminder"]["threshold"] == -2

    print(json.dumps({
        "session_id": session_id, "model_configured": profile["llm_configured"],
        "source": metadata["source"], "from": metadata["actual_start"], "to": metadata["actual_end"],
        "bars": metadata["bar_count"], "signal_hits": study["signal_count"],
        "closed_trades": backtest["metrics"]["closed_trades"],
        "removed_signals": len(revision["payload"]["comparison"]["removed_signals"]),
        "peer_series": len(comparison["series"]), "reminder_draft_threshold": updated["payload"]["reminder"]["threshold"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5184, help="Port for the isolated local experience")
    verify(f"http://127.0.0.1:{parser.parse_args().port}")
