"""Freeze closed, adjusted A-share bars and the local exchange calendar together."""
from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_left, bisect_right
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, distribution
from typing import Any
from zoneinfo import ZoneInfo

from app.data.daily_fetch import fetch_daily
from app.quant.daily_rules import DailySpec


@lru_cache(maxsize=1)
def trading_calendar() -> tuple[str, ...]:
    try:
        path = distribution("akshare").locate_file("akshare/data/calendar.json")
        days = json.loads(path.read_text(encoding="utf-8"))
        return tuple(sorted({date.fromisoformat(d).isoformat() for d in days}))
    except (OSError, ValueError, PackageNotFoundError):
        return ()


def _records(frame, start: str, end: str):
    bars = {}
    invalid_dates = set()
    for row in frame.to_dict(orient="records"):
        try:
            day = date.fromisoformat(str(row["date"])[:10]).isoformat()
        except (KeyError, ValueError):
            continue
        if not start <= day <= end or day in invalid_dates:
            continue
        try:
            values = {k: float(row[k]) for k in ("open", "high", "low", "close", "volume")}
            if not all(math.isfinite(v) and v > 0 for v in values.values()):
                raise ValueError
            if not values["low"] <= min(values["open"], values["close"]) <= max(values["open"], values["close"]) <= values["high"]:
                raise ValueError
            if day in bars and bars[day] != {"date": day, **values}:
                raise ValueError
            bars[day] = {"date": day, **values}
        except (KeyError, TypeError, ValueError):
            bars.pop(day, None)
            invalid_dates.add(day)
    return [bars[d] for d in sorted(bars)], sorted(invalid_dates)


def snapshot_id(snapshot: dict) -> str:
    data = {k: v for k, v in snapshot.items() if k != "snapshot_id"}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()[:24]


def load_snapshot(spec: DailySpec) -> dict[str, Any]:
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    calendar = trading_calendar()
    today = now.date().isoformat()
    calendar_known = bool(calendar and calendar[0] <= today <= calendar[-1])
    market_day = today in calendar if calendar_known else now.weekday() < 5
    last_closed = now.date() - timedelta(days=int(market_day and now.time() < time(15)))
    requested_end = spec.end_date or now.date()
    end = min(requested_end, last_closed)
    # Keep enough prior observations for common follow-up rules on the same frozen series.
    reserve = max(60, spec.warmup)
    anchor = min(spec.start_date or end, end)
    count = reserve + (spec.recent_bars or 0)
    anchor_index = bisect_left(calendar, anchor.isoformat())
    if calendar and calendar[0] <= anchor.isoformat() <= calendar[-1]:
        begin = date.fromisoformat(calendar[max(0, anchor_index - count)])
    else:
        begin = max(date(1990, 1, 1), anchor - timedelta(days=count * 2 + 14))
    bars, invalid = [], []
    attrs = {}
    first_begin = begin
    if spec.start_date is None or spec.start_date <= end:
        # A multi-year suspension can exhaust any fixed calendar-day multiplier.
        # Query all prior history once if the first pass cannot supply the requested observations.
        for attempt in range(2):
            frame = fetch_daily(spec.symbol, begin.isoformat(), end.isoformat())
            candidate, invalid_dates = _records(frame, begin.isoformat(), end.isoformat())
            if attempt and not {r["date"] for r in bars}.issubset({r["date"] for r in candidate}):
                begin = first_begin
                break
            bars, invalid, attrs = candidate, invalid_dates, frame.attrs
            available = (sum(r["date"] < spec.start_date.isoformat() for r in bars)
                         if spec.start_date else len(bars))
            needed = spec.warmup + (spec.recent_bars or 0)
            if available >= needed or begin.year <= 1990 or attrs.get("retrieval_note"):
                break
            if attempt == 0:
                begin = date(1990, 1, 1)
    if bars:
        kept = (bisect_left([b["date"] for b in bars], spec.start_date.isoformat()) - reserve
                if spec.start_date else len(bars) - count)
        if kept > 0:
            bars = bars[kept:]
            begin = date.fromisoformat(bars[0]["date"])
    fetched_start, fetched_end = begin.isoformat(), end.isoformat()
    expected = calendar[bisect_left(calendar, fetched_start):bisect_right(calendar, fetched_end)]
    observed = {bar["date"] for bar in bars}
    snapshot = {
        "symbol": spec.symbol, "source": attrs.get("source", "来源未记录"),
        "adjustment": attrs.get("adjustment", "qfq"), "volume_unit": attrs.get("volume_unit", "股"),
        "as_of": attrs.get("as_of", now.isoformat()), "as_of_basis": attrs.get("as_of_basis", "数据抓取时间"),
        "requested_end": requested_end.isoformat(),
        "retrieval_note": attrs.get("retrieval_note"),
        "fetched_start": fetched_start, "fetched_end": fetched_end, "bars": bars,
        "missing_dates": [day for day in expected if day not in observed], "invalid_dates": invalid,
        "calendar_source": "AKShare 内置沪深交易日历" if calendar else None,
        "calendar_start": calendar[0] if calendar else None, "calendar_end": calendar[-1] if calendar else None,
    }
    snapshot["snapshot_id"] = snapshot_id(snapshot)
    return snapshot


def select_range(spec: DailySpec, snapshot: dict):
    if snapshot["symbol"] != spec.symbol or snapshot_id(snapshot) != snapshot["snapshot_id"]:
        raise ValueError("冻结行情的标的或快照校验值不匹配")
    start = spec.start_date.isoformat() if spec.start_date else None
    end = spec.end_date.isoformat() if spec.end_date else snapshot["requested_end"]
    filtered = [r for r in snapshot["bars"] if r["date"] <= end]
    first = bisect_left([r["date"] for r in filtered], start) if start else max(0, len(filtered) - spec.recent_bars)
    visible = filtered[first:]
    actual_start = visible[0]["date"] if visible else None
    actual_end = visible[-1]["date"] if visible else None
    interval_start = start or actual_start or snapshot["fetched_start"]
    gaps = [d for d in snapshot["missing_dates"] if interval_start <= d <= end]
    warmup_start = filtered[max(0, first - spec.warmup)]["date"] if visible and first else interval_start
    warmup_gaps = [d for d in snapshot["missing_dates"] if warmup_start < d < interval_start]
    warnings = [snapshot["retrieval_note"]] if snapshot.get("retrieval_note") else []
    if not visible:
        warnings.append("请求区间内没有有效的已收盘日线。")
    if first < spec.warmup and visible:
        warnings.append(f"预热仅有 {first} 根，所需 {spec.warmup} 根；窗口不足的指标和条件留空。")
    if spec.recent_bars and len(visible) < spec.recent_bars:
        warnings.append(f"请求最近 {spec.recent_bars} 根，实际取得 {len(visible)} 根。")
    if gaps:
        warnings.append(f"有 {len(gaps)} 个交易日无有效行情，可能为停牌、未上市或数据缺失。")
    if warmup_gaps:
        warnings.append(f"预热区间缺少 {len(warmup_gaps)} 个交易日，跨越缺口的滚动值留空。")
    if (not snapshot["calendar_start"] or interval_start < snapshot["calendar_start"]
            or end > snapshot["calendar_end"]):
        warnings.append("部分日期超出本地交易日历，无法完整核对缺失交易日。")
    if (start and start < snapshot["fetched_start"]) or end > snapshot["requested_end"]:
        warnings.append("请求区间超出冻结快照覆盖。")
    if end > snapshot["fetched_end"]:
        warnings.append(f"已收盘行情仅查询至 {snapshot['fetched_end']}，未收盘或未来日期无可用数据。")
    observed = {b["date"] for b in filtered}

    def endpoint(day):
        if day is None:
            return None
        if day in observed:
            return "observed"
        if day > snapshot["fetched_end"]:
            return "not_fetched"
        if day < snapshot["fetched_start"] or not snapshot["calendar_start"] or not snapshot["calendar_start"] <= day <= snapshot["calendar_end"]:
            return "unknown"
        return "missing" if day in snapshot["missing_dates"] else "non_trading_day"

    metadata = {
        **{k: snapshot[k] for k in ("symbol", "snapshot_id", "adjustment", "volume_unit", "as_of", "source", "calendar_source")},
        "requested_start": start, "requested_end": end, "recent_bars": spec.recent_bars,
        "actual_start": actual_start, "actual_end": actual_end, "frequency": "daily", "currency": "CNY",
        "start_endpoint": endpoint(start), "end_endpoint": endpoint(end),
        "as_of_basis": snapshot.get("as_of_basis", "数据抓取时间"),
        "warmup_bars": min(first, spec.warmup), "warmup_required": spec.warmup,
        "bar_count": len(visible), "missing_dates": gaps, "warmup_missing_dates": warmup_gaps,
        "coverage": "empty" if not visible else ("partial" if warnings else "complete"),
    }
    return filtered, first, metadata, warnings
