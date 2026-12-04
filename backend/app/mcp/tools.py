"""Read-only market research and human-confirmed draft tools for MCP."""
from __future__ import annotations

import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC, date, datetime
from statistics import mean, median
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from app.api.stock_chart import live_daily_candle
from app.core.database import SessionLocal
from app.data.intraday import SHANGHAI, SOURCE, fetch_intraday_series, fetch_live_quote_ticks
from app.data.market_data import market_data
from app.data.risk_evidence import _expired, _latest_records
from app.data.risk_sources import RISK_DOMAINS
from app.data.stock_lookup import lookup_stocks, stock_profile
from app.mcp.artifact_bus import artifact_bus
from app.mcp.portfolio import draft_action, get_portfolio_and_journal
from app.portfolio.statements import normalize_instrument
from app.quant.daily_research import run_daily_research
from app.quant.daily_rules import ASHARE_CODE_PATTERN, Condition
from app.team.research import _financials, _news, compare_securities, json_data, result, run_daily
from app.team.research_plan import _NAMES, security_name
from app.team.tools import tool_get_market_radar

logger = logging.getLogger(__name__)
_CODE = re.compile(ASHARE_CODE_PATTERN, re.ASCII)
_MA_WINDOWS = (5, 10, 20, 60)
_RISK_DOMAINS = ("DISCLOSURE", "FINANCIAL", "LITIGATION", "PLEDGE", "UNLOCK")


def _integer(value):
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value.strip()):
        return int(value)
    if type(value) is not int:
        raise ValueError("expected an integer")
    return value


CoercedID = Annotated[int, Field(ge=-(2**63), le=2**63 - 1), BeforeValidator(_integer)]
RecentBars = Annotated[int, Field(ge=1, le=10000)]
DateString = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
Combine = Literal["all", "any"]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class _Session(_Input):
    session_id: CoercedID | None = None


class _Interval(_Session):
    start_date: DateString | None = None
    end_date: DateString | None = None


class _Lookup(_Input):
    query: str
    limit: int = Field(8, ge=1, le=20)


class _Quotes(_Input):
    symbols: list[str] = Field(min_length=1, max_length=20)


class _Intraday(_Session):
    symbol: str
    span: Literal["1d", "5d"] = "1d"


class _Daily(_Interval):
    symbol: str
    recent_bars: Annotated[int, Field(ge=1, le=250)] | None = None
    ma_windows: list[Annotated[int, Field(ge=2, le=250)]] = Field(
        default=list(_MA_WINDOWS), max_length=6,
    )
    include_intraday: bool = True
    include_bars: bool = False

    @field_validator("ma_windows", mode="before")
    @classmethod
    def valid_windows(cls, raw):
        if not isinstance(raw, list):
            raise ValueError("ma_windows must be an array")
        windows = []
        for value in raw:
            try:
                window = _integer(value)
            except ValueError:
                continue
            if 2 <= window <= 250 and window not in windows:
                windows.append(window)
                if len(windows) == 6:
                    break
        return windows


class _Compare(_Interval):
    symbols: list[str] = Field(min_length=2, max_length=5)
    recent_bars: RecentBars = 60


class _Event(_Interval):
    symbol: str
    conditions: list[Condition] = Field(min_length=1, max_length=8)
    combine: Combine = "all"
    hold_days: int = Field(5, ge=1, le=500)
    recent_bars: RecentBars = 120


class _Strategy(_Event):
    exit_conditions: list[Condition] = Field(default_factory=list, max_length=8)
    exit_combine: Combine = "any"
    exit_at: Literal["open", "close"] = "close"
    position_pct: float = Field(50.0, gt=0, le=100)
    initial_capital: float = Field(1000000.0, ge=1, le=1e12)


class _Risk(_Interval):
    symbol: str
    include_disclosure: bool = True
    include_financials: bool = False


class _Portfolio(_Session):
    account_id: CoercedID | None = None
    symbol: str | None = None


class _Draft(_Session):
    kind: Literal["reminder", "holding"]
    symbol: str
    rule_type: Literal["PRICE_ABOVE", "PRICE_BELOW", "CHANGE_PCT_ABOVE", "CHANGE_PCT_BELOW"] | None = None
    threshold: float | None = None
    note: str | None = None
    quantity: int | None = Field(None, gt=0)
    avg_cost: float | None = Field(None, ge=0)
    account_id: CoercedID | None = None


class _CanvasMetric(_Input):
    label: str = Field(min_length=1, max_length=48)
    value: str | int | float
    note: str | None = Field(default=None, max_length=120)
    tone: Literal["neutral", "up", "down", "accent"] | None = None

    @field_validator("label")
    @classmethod
    def non_blank_label(cls, raw: str) -> str:
        text = raw.strip()
        if not text:
            raise ValueError("指标标签不能为空。")
        return text

    @field_validator("value")
    @classmethod
    def valid_value(cls, raw: str | int | float) -> str | int | float:
        if isinstance(raw, str):
            text = raw.strip()
            if not text:
                raise ValueError("指标数值不能为空。")
            return text
        return raw


class _CanvasView(_Session):
    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=800)
    kind: Literal["table", "metrics"] = "table"
    symbol: str | None = Field(default=None, max_length=32)
    metrics: list[_CanvasMetric] = Field(default_factory=list, max_length=12)
    columns: list[Annotated[str, Field(min_length=1, max_length=48)]] = Field(default_factory=list, max_length=12)
    rows: list[dict[str, str | int | float | bool | None]] = Field(default_factory=list, max_length=200)
    footnotes: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_content(self):
        self.title = self.title.strip()
        self.summary = self.summary.strip()
        if not self.title or not self.summary:
            raise ValueError("标题与摘要不能为空。")
        if not self.metrics and not self.rows:
            raise ValueError("请至少提供一组指标卡片（metrics）或表格行（rows）。")
        self.columns = list(dict.fromkeys(col.strip() for col in self.columns if col.strip()))
        self.footnotes = [item.strip() for item in self.footnotes if item.strip()]
        return self


def _normalize_symbol(raw: str) -> str:
    query = raw.strip()
    if not query:
        raise ValueError("请提供 A 股代码或名称。")
    if _CODE.fullmatch(query):
        return query
    lookup = lookup_stocks(query, limit=20)
    candidates = {row["symbol"]: row for row in lookup["items"] if _CODE.fullmatch(row.get("symbol", ""))}
    exact = [code for code, row in candidates.items() if row.get("name", "").casefold() == query.casefold()]
    if len(exact) == 1:
        return exact[0]
    if not exact and query in _NAMES:
        return _NAMES[query]
    if len(candidates) == 1 and not lookup.get("partial"):
        return next(iter(candidates))
    if candidates:
        raise ValueError(f"无法唯一确认股票「{query}」，可选代码：{', '.join(candidates)}。请提供六位代码。")
    raise ValueError(f"未找到可验证的 A 股标的「{query}」。")


def _bounds(start_date, end_date, recent_bars=None):
    for day in (start_date, end_date):
        if day and date.fromisoformat(day).year < 1990:
            raise ValueError("日期须在 1990 年及以后。")
    if start_date and end_date and start_date > end_date:
        raise ValueError("开始日期须早于或等于结束日期。")
    bounds = {key: value for key, value in (("start_date", start_date), ("end_date", end_date)) if value}
    if not start_date and recent_bars is not None:
        bounds["recent_bars"] = recent_bars
    return bounds


def _publish(session_id, payload, *, tool_name, db_bind=None):
    artifact = artifact_bus.publish_research_artifact(session_id, payload, tool_name=tool_name, db_bind=db_bind)
    return artifact["id"] if artifact else None


def lookup_stock(query, limit=8, *, db_bind=None):
    query = query.strip()
    lookup = lookup_stocks(query, limit=limit)
    matches = lookup["items"]
    if _CODE.fullmatch(query) and (profile := stock_profile(query)):
        matches = [profile]
    response = {"query": query, "matches": matches, "count": len(matches)}
    if not matches or lookup.get("partial"):
        response["missing"] = ["证券目录搜索覆盖不完整" if lookup.get("partial") else "未找到匹配标的"]
    return response


def get_live_quote(symbols, *, db_bind=None):
    codes = list(dict.fromkeys(map(_normalize_symbol, symbols)))
    ticks = fetch_live_quote_ticks(codes)

    def enrich(code):
        try:
            return market_data.get_stock_info(code)
        except Exception:
            logger.warning("MCP valuation unavailable for %s", code, exc_info=True)
            return {}

    available = [code for code in codes if code in ticks]
    quotes = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for code, info in zip(available, pool.map(enrich, available)):
            valuation_as_of = info.get("as_of") or info.get("quote_date") or info.get("quote_time")
            valuations = {}
            for key in ("pe_ttm", "pb"):
                value = info.get(key)
                # Undated spot lookups can use zero as a placeholder.
                valid = type(value) in (float, int) and math.isfinite(value) and (value != 0 or valuation_as_of)
                valuations[key] = value if valid else None
            quotes[code] = {**ticks[code], "name": ticks[code].get("name") or info.get("name") or security_name(code),
                            **valuations, "valuation_as_of": valuation_as_of,
                            "missing_valuations": [key for key, value in valuations.items() if value is None]}
    return {"quotes": quotes, "missing_symbols": [code for code in codes if code not in quotes],
            "as_of": max((row["as_of"] for row in quotes.values() if row.get("as_of")), default=None)}


def get_intraday_chart(symbol, span="1d", session_id=None, *, db_bind=None):
    code = _normalize_symbol(symbol)
    series = fetch_intraday_series(code, span)
    points, quote = series.get("points") or [], series.get("quote") or {}
    latest = points[-1] if points else {}
    label = series.get("name") or quote.get("name") or security_name(code)
    prices = [point["price"] for point in points]
    as_of = series.get("as_of") or quote.get("as_of")
    if not as_of and latest.get("date") and latest.get("time"):
        as_of = datetime.fromisoformat(f"{latest['date']}T{latest['time']}").replace(tzinfo=SHANGHAI).isoformat()
    latest_avg_price = latest.get("avg_price") if latest.get("avg_price_basis") == "turnover" else None
    stats = {
        "latest_price": latest.get("price", quote.get("price")), "latest_avg_price": latest_avg_price,
        "high": max(prices, default=quote.get("high")), "low": min(prices, default=quote.get("low")),
        "change_pct": latest.get("change_pct") if latest.get("change_pct") is not None else quote.get("change_pct"),
        "point_count": len(points), "trading_days": len({point["date"] for point in points if point.get("date")}),
    }
    source = series.get("source") or quote.get("source")
    missing = [] if points else ["分时行情点"]
    warnings = ["最新分时点缺少可核验的成交量加权均价。"] if points and latest_avg_price is None else []
    summary = f"取得 {stats['trading_days']} 个交易日、{len(points)} 个分时行情点。" if points else "暂未取得有效分时行情。"
    title = f"{label} · {'5日分时' if span == '5d' else '当日分时'}"
    payload = result("intraday", title, summary, intraday=series, stats=stats, missing=missing, warnings=warnings,
                     spec={"symbol": code, "span": span},
                     metadata={"symbol": code, "name": label, "source": source, "as_of": as_of, "frequency": "分时"})
    artifact_id = _publish(session_id, payload, tool_name="get_intraday_chart", db_bind=db_bind)
    return {"symbol": code, "name": label, "span": span,
            "prev_close": series.get("prev_close", quote.get("prev_close")), **stats, "as_of": as_of, "source": source,
            "is_live": series.get("is_live", quote.get("is_live", quote.get("is_trading_time", False))),
            "missing": missing, "warnings": warnings, "artifact_id": artifact_id}


def _daily_stats(bars, volume_unit, windows):
    first = bars[0] if bars else {}
    last = bars[-1] if bars else {}
    closes = [bar["close"] for bar in bars]
    highest = max(bars, key=lambda bar: bar["high"], default={})
    lowest = min(bars, key=lambda bar: bar["low"], default={})
    weighted = [(bar["close"], bar["volume"]) for bar in bars if (bar.get("volume") or 0) > 0]
    volumes = [bar["volume"] for bar in bars if bar.get("volume") is not None]
    weight = math.fsum(volume for _, volume in weighted)
    peak = first
    drawdown, peak_date, trough_date = 0.0, None, None
    for bar in bars:
        if bar["close"] >= peak["close"]:
            peak = bar
        decline = (1 - bar["close"] / peak["close"]) * 100
        if decline > drawdown:
            drawdown, peak_date, trough_date = decline, peak["date"], bar["date"]
    latest_ma = {key: round(last[key], 4) if last.get(key) is not None else None
                 for key in (f"ma{window}" for window in windows)}
    return {
        "bar_count": len(bars), "actual_start": first.get("date"), "actual_end": last.get("date"),
        "first_open": first.get("open"), "first_close": first.get("close"), "last_close": last.get("close"),
        "period_change_pct": round((closes[-1] / closes[0] - 1) * 100, 4) if bars else None,
        "mean_close": round(mean(closes), 4) if closes else None,
        "median_close": round(median(closes), 4) if closes else None,
        "vwap": round(math.fsum(close * volume for close, volume in weighted) / weight, 4) if weight else None,
        "period_high": highest.get("high"), "period_high_date": highest.get("date"),
        "period_low": lowest.get("low"), "period_low_date": lowest.get("date"),
        "max_drawdown_pct": round(drawdown, 4) if bars else None,
        "max_drawdown_peak_date": peak_date, "max_drawdown_trough_date": trough_date,
        "avg_volume": mean(volumes) if volumes else None, "total_volume": sum(volumes) if volumes else None,
        "volume_unit": volume_unit, "latest_ma": latest_ma,
    }


def get_daily_bars_and_stats(symbol, start_date=None, end_date=None, recent_bars=None, ma_windows=None,
                             include_intraday=True, include_bars=False, session_id=None, *, db_bind=None):
    code = _normalize_symbol(symbol)
    windows = list(_MA_WINDOWS) if ma_windows is None else ma_windows
    bounds = _bounds(start_date, end_date, None if start_date or end_date else recent_bars or 22)
    spec = {"mode": "chart", "symbol": code, "ma_windows": windows, **bounds}
    study = run_daily_research(spec)
    bars = study["bars"]
    metadata = {**study["metadata"], "has_intraday_bar": False}
    warnings = list(study.get("warnings") or [])
    label = metadata.get("name") or security_name(code)
    if include_intraday:
        now = datetime.now(SHANGHAI)
        live = live_daily_candle(code, study, now=now, requested_end=end_date or now.date().isoformat(),
                                 ma_windows=windows, fetch_quotes=fetch_live_quote_ticks)
        if live:
            bar, quote = live
            bars = [*bars, bar]
            metadata.update(has_intraday_bar=True, intraday_as_of=quote["as_of"], intraday_source=quote.get("source") or SOURCE)
            if end_date is None or end_date == bar["date"]:
                warnings = [note for note in warnings if "未收盘或未来日期无可用数据" not in note]
            warnings.append("末根为当日分时合成的日 K，包含盘中临时数据。")
            label = quote.get("name") or label
    stats = _daily_stats(bars, metadata.get("volume_unit"), windows)
    metadata.update({key: stats[key] for key in ("bar_count", "actual_start", "actual_end")})
    if bars:
        summary = (f"实取区间 {stats['actual_start']} 至 {stats['actual_end']}，共 {len(bars)} 根日 K。"
                   f"首日收盘 {stats['first_close']:.2f} 元，末日收盘 {stats['last_close']:.2f} 元。")
    else:
        summary = "所选区间暂未取得有效日线。"
        if not warnings:
            warnings.append(summary)
    payload = result("kline", f"{label} · 日 K 与成交量", summary, bars=bars, metadata=metadata,
                     spec=study.get("spec") or spec, stats=stats, warnings=warnings)
    artifact_id = _publish(session_id, payload, tool_name="get_daily_bars_and_stats", db_bind=db_bind)
    fields = ("date", "open", "high", "low", "close", "volume", *(f"ma{window}" for window in windows))
    response = {"symbol": code, "name": label, "metadata": metadata, "stats": stats,
                "recent_bars_tail": [{key: bar.get(key) for key in fields} for bar in bars[-5:]],
                "warnings": warnings, "artifact_id": artifact_id}
    if include_bars:
        response["bars"] = bars
    return response


def compare_stocks(symbols, start_date=None, end_date=None, recent_bars=60, session_id=None, *, db_bind=None):
    codes = list(dict.fromkeys(map(_normalize_symbol, symbols)))
    if len(codes) < 2:
        raise ValueError("请提供至少两只不同的股票。")
    payload = compare_securities({"symbols": codes, "range": _bounds(start_date, end_date, recent_bars)})
    metadata = payload.get("metadata") or {}
    left, right = metadata.get("actual_start"), metadata.get("actual_end")
    specimens = payload.get("specimens") or []
    dates = set.intersection(*[{bar["date"] for bar in item["bars"] if left <= bar["date"] <= right}
                               for item in specimens]) if left and right and specimens else set()
    comparisons = []
    for item in specimens:
        bars = [bar for bar in item["bars"] if bar["date"] in dates]
        first = bars[0]["close"] if bars else None
        last = bars[-1]["close"] if bars else None
        comparisons.append({"symbol": item["symbol"], "name": item["name"], "actual_start": left, "actual_end": right,
                            "mean_close": round(mean(bar["close"] for bar in bars), 4) if bars else None,
                            "first_close": first, "last_close": last,
                            "return_pct": round((last / first - 1) * 100, 2) if bars else None,
                            "high": max((bar["high"] for bar in bars), default=None),
                            "low": min((bar["low"] for bar in bars), default=None)})
    missing = list(payload.get("missing") or [])
    if not dates:
        missing.append("同口径的共同有效交易区间")
    payload = {**payload, "comparison_rows": comparisons, "missing": missing}
    artifact_id = _publish(session_id, payload, tool_name="compare_stocks", db_bind=db_bind)
    return {"specimens": comparisons, "actual_start": left, "actual_end": right, "metadata": metadata,
            "summary": payload["summary"], "missing": missing, "artifact_id": artifact_id}


def _run_daily_tool(mode, tool_name, symbol, start_date, end_date, recent_bars, session_id, db_bind, parameters):
    code = _normalize_symbol(symbol)
    spec = {"mode": mode, "symbol": code, **_bounds(start_date, end_date, recent_bars), **parameters}
    payload = run_daily({"spec": spec}, None)
    payload["kind"] = "event_study" if mode == "event" else "strategy"
    artifact_id = _publish(session_id, payload, tool_name=tool_name, db_bind=db_bind)
    return payload, {"symbol": code, "metadata": payload.get("metadata") or {},
                     "warnings": payload.get("warnings") or [], "missing": payload.get("missing") or [],
                     "artifact_id": artifact_id}


def run_event_study(symbol, conditions, combine="all", hold_days=5, start_date=None, end_date=None,
                    recent_bars=120, session_id=None, *, db_bind=None):
    payload, response = _run_daily_tool("event", "run_event_study", symbol, start_date, end_date, recent_bars,
                                       session_id, db_bind, {"conditions": conditions, "combine": combine, "hold_days": hold_days})
    study = payload.get("event_study") or {}
    samples = [{"signal_date": sample.get("signal_date", sample.get("date")), "entry_date": sample.get("entry_date"),
                "exit_date": sample.get("exit_date"), "return_pct": sample.get("return_pct"),
                "complete": sample.get("complete", sample.get("status") == "complete")}
               for sample in (study.get("samples") or [])[:10]]
    summary = {key: value for key, value in study.items() if key not in {"samples", "baseline_samples"}}
    return {**response, "event_study": {**summary, "samples": samples}}


def run_strategy_backtest(symbol, conditions, combine="all", exit_conditions=None, exit_combine="any", hold_days=5,
                          exit_at="close", position_pct=50, initial_capital=1000000, start_date=None, end_date=None,
                          recent_bars=120, session_id=None, *, db_bind=None):
    parameters = {"conditions": conditions, "combine": combine, "exit_conditions": exit_conditions or [],
                  "exit_combine": exit_combine, "hold_days": hold_days, "exit_at": exit_at,
                  "position_pct": position_pct, "initial_capital": initial_capital}
    payload, response = _run_daily_tool("strategy", "run_strategy_backtest", symbol, start_date, end_date, recent_bars,
                                       session_id, db_bind, parameters)
    backtest = payload.get("backtest") or {}
    unfilled = backtest.get("unfilled")
    return {**response, "backtest": {"metrics": backtest.get("metrics"), "assumptions": backtest.get("assumptions")},
            "trades": (backtest.get("trades") or [])[-10:], "unfilled_count": len(unfilled) if unfilled is not None else None}


def get_market_radar(session_id=None, *, db_bind=None):
    with (Session(bind=db_bind) if db_bind is not None else SessionLocal()) as db:
        radar = tool_get_market_radar(db)
    summary, data = radar["summary"], radar["data"]
    fields = ("advancing", "declining", "flat", "limit_up", "limit_down")
    has_sample = any(data.get(key) for key in fields[:3])
    counts = {key: data.get(key) if has_sample else None for key in fields}
    sectors = {key: [row for row in data.get(key, []) if row.get("name") != "行情暂不可用"]
               for key in ("top_sectors", "bottom_sectors")}
    missing = ([] if has_sample else ["有效市场涨跌样本"]) + ([] if any(sectors.values()) else ["板块行情"])
    metadata = {"source": data.get("source"), "as_of": data.get("updated_at")}
    payload = result("market", "A 股市场宽度", summary, **counts, **sectors, missing=missing, metadata=metadata)
    artifact_id = _publish(session_id, payload, tool_name="get_market_radar", db_bind=db_bind)
    return {**counts, **sectors, "summary": summary, "missing": missing, "metadata": metadata, "artifact_id": artifact_id}


def get_stock_risk_and_news(symbol, start_date=None, end_date=None, include_disclosure=True, include_financials=False,
                            session_id=None, *, db_bind=None):
    code = _normalize_symbol(symbol)
    exchange, code = normalize_instrument(code)
    bounds = _bounds(start_date, end_date)
    payload = _news({"symbol": code, "range": bounds, "disclosure": include_disclosure})
    with (Session(bind=db_bind) if db_bind is not None else SessionLocal()) as db:
        records = _latest_records(db, exchange, code)
    risk_domains = {}
    missing = list(payload.get("missing") or [])
    now = datetime.now(UTC)
    for domain in _RISK_DOMAINS:
        row = records.get(domain)
        stale = None
        if row and row.status in {"OK", "PARTIAL"} and domain in RISK_DOMAINS:
            with suppress(TypeError, ValueError):
                stale = _expired(row, now)
        risk_domains[domain] = {
            "status": row.status, "completeness": row.completeness, "fetch_id": row.id, "fetched_at": row.fetched_at,
            "as_of": row.as_of, "window_start": row.window_start, "window_end": row.window_end,
            "detail": row.detail, "evidence_refs": row.evidence_refs, "stale": stale,
        } if row else {"status": "MISSING", "completeness": "UNKNOWN", "detail": "尚无缓存核查记录"}
        if not row:
            missing.append(f"{domain} 缓存覆盖")
    financial_rows = {}
    if include_financials:
        financial = _financials({"symbols": [code], "range": bounds})
        financial_rows["financials"] = sorted(financial.get("example") or [],
                                              key=lambda row: row.get("披露日期") or row.get("报告期") or "",
                                              reverse=True)[:8]
        missing.extend(financial.get("missing") or [])
    payload = {**payload, "risk_domains": risk_domains, "missing": missing, **financial_rows}
    artifact_id = _publish(session_id, payload, tool_name="get_stock_risk_and_news", db_bind=db_bind)
    return {"symbol": code, "name": security_name(code), "risk_domains": risk_domains,
            "events": (payload.get("events") or [])[:15], **financial_rows, "missing": missing,
            "summary": payload["summary"], "artifact_id": artifact_id}


def present_canvas_view(
    title,
    summary,
    kind="table",
    symbol=None,
    metrics=None,
    columns=None,
    rows=None,
    footnotes=None,
    session_id=None,
    *,
    db_bind=None,
):
    code = _normalize_symbol(symbol) if isinstance(symbol, str) and symbol.strip() else None
    label = security_name(code) if code else None
    metric_items = list(metrics or [])
    row_items = list(rows or [])
    resolved_columns = list(columns or [])
    for row in row_items:
        for key in row:
            if key not in resolved_columns and len(resolved_columns) < 12:
                resolved_columns.append(key)
    metadata: dict[str, Any] = {"source": "AgentTeams 结构化核验视图"}
    if code:
        metadata["symbol"] = code
        if label:
            metadata["name"] = label
    payload = result(
        kind,
        title,
        summary,
        metrics_cards=metric_items,
        columns=resolved_columns,
        rows=row_items,
        footnotes=list(footnotes or []),
        spec={"symbol": code} if code else {},
        metadata=metadata,
    )
    artifact_id = _publish(session_id, payload, tool_name="present_canvas_view", db_bind=db_bind)
    return {
        "status": "PRESENTED" if artifact_id is not None else "PREPARED_WITHOUT_SESSION",
        "artifact_id": artifact_id,
        "kind": kind,
        "title": title,
        "symbol": code,
        "metric_count": len(metric_items),
        "row_count": len(row_items),
    }


_TOOLS = {
    "lookup_stock": (_Lookup, "Find verified A-share symbols by name or code. Exact codes include a public profile when available.", lookup_stock),
    "get_live_quote": (_Quotes, "Fetch timestamped A-share quotes and best-effort PE TTM and PB enrichment.", get_live_quote),
    "get_intraday_chart": (_Intraday, "Summarize a one- or five-day minute chart and publish the full chart to the session canvas.", get_intraday_chart),
    "get_daily_bars_and_stats": (_Daily, "Compute OHLCV, moving averages and interval statistics from verified daily bars. Defaults to 22 bars without dates.", get_daily_bars_and_stats),
    "compare_stocks": (_Compare, "Compare A-share returns and prices on common trading dates using comparable adjustment.", compare_stocks),
    "run_event_study": (_Event, "Measure historical returns after verified daily price or volume conditions.", run_event_study),
    "run_strategy_backtest": (_Strategy, "Simulate a daily strategy using historical bars, board lots, price limits and modeled fees.", run_strategy_backtest),
    "get_market_radar": (_Session, "Read A-share market breadth, limit counts and sector leaders and laggards.", get_market_radar),
    "get_stock_risk_and_news": (_Risk, "Read sourced news and optional disclosures and financials alongside cached risk coverage.", get_stock_risk_and_news),
    "get_portfolio_and_journal": (_Portfolio, "Read account holdings, valuations, scoped journal memories, fills and active alerts.", get_portfolio_and_journal),
    "draft_action": (_Draft, "Create a reminder or manual holding preview for explicit human confirmation in MakeMoney.", draft_action),
    "present_canvas_view": (
        _CanvasView,
        "Publish a structured KPI metrics card and/or interactive data table (such as period averages, MA5 evolution, multi-stock metric comparisons, or factor breakdowns) directly to the user's live research canvas.",
        present_canvas_view,
    ),
}

MCP_TOOLS: list[dict[str, Any]] = [
    {"name": name, "description": description, "inputSchema": model.model_json_schema()}
    for name, (model, description, _) in _TOOLS.items()
]


def dispatch_mcp_tool(name: str, arguments: dict[str, Any], *, db_bind=None) -> dict[str, Any]:
    if name not in _TOOLS:
        raise ValueError(f"Unknown MCP tool: {name}")
    model, _, handler = _TOOLS[name]
    values = model.model_validate(arguments).model_dump()
    if name in {"get_portfolio_and_journal", "draft_action"} and values["symbol"] is not None:
        values["symbol"] = _normalize_symbol(values["symbol"])
    return json_data(handler(**values, db_bind=db_bind))
