import logging
import re
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query

from app.data.intraday import SHANGHAI, SOURCE, fetch_intraday_series, fetch_live_quote_ticks
from app.quant.daily_research import run_daily_research
from app.quant.daily_rules import ASHARE_CODE_PATTERN, AShareCode


stock_chart_router = APIRouter(prefix="/api/stocks", tags=["stocks"])
logger = logging.getLogger(__name__)


@stock_chart_router.get("/quotes/live")
def live_quotes(symbols: Annotated[str, Query(max_length=450)]):
    codes = [code.strip() for code in symbols.split(",")]
    if len(codes) > 50 or any(not re.fullmatch(ASHARE_CODE_PATTERN, code, flags=re.ASCII) for code in codes):
        raise HTTPException(status_code=422, detail="请输入 1 至 50 个以逗号分隔的六位 A 股代码。")
    return {"quotes": fetch_live_quote_ticks(list(dict.fromkeys(codes)))}


@stock_chart_router.get("/{symbol}/intraday")
def intraday(symbol: AShareCode, span: Literal["1d", "5d"] = "1d"):
    if not re.fullmatch(ASHARE_CODE_PATTERN, symbol, flags=re.ASCII):
        raise HTTPException(status_code=422, detail="请输入六位 A 股代码。")
    return fetch_intraday_series(symbol, span)


@stock_chart_router.get("/{symbol}/chart")
def quick_chart(symbol: AShareCode, days: Annotated[int, Query(ge=1, le=250)] = 60,
                include_intraday: bool = True):
    windows = (5, 20, 60)
    study = run_daily_research({"mode": "chart", "symbol": symbol, "recent_bars": days,
                                "ma_windows": list(windows)})
    meta = study["metadata"]
    last = meta["actual_end"]
    now = datetime.now(SHANGHAI)
    today = now.date()
    stale = bool(last and today - date.fromisoformat(last) > timedelta(days=7))
    metadata = {**meta, "stale": stale, "has_intraday_bar": False}
    bars = study["bars"]
    notes = list(study["warnings"])
    if stale:
        notes.insert(0, f"可用日线截至 {last}，距今超过一周。")
    response = {"symbol": symbol, "bars": bars, "metadata": metadata, "missing": notes}
    if include_intraday:
        live = live_daily_candle(symbol, study, now=now, requested_end=meta.get("requested_end", today.isoformat()),
                                 ma_windows=windows, fetch_quotes=fetch_live_quote_ticks)
        if live:
            bar, quote = live
            return {**response, "bars": [*bars, bar], "quote": quote,
                    "metadata": {**metadata, "has_intraday_bar": True,
                                 "intraday_as_of": quote["as_of"], "intraday_source": SOURCE},
                    "missing": [note for note in notes if "未收盘或未来日期无可用数据" not in note]}
    return response


def live_daily_candle(symbol: str, study: dict, *, now: datetime, requested_end: str,
                      ma_windows: Sequence[int], fetch_quotes: Callable[[list[str]], dict[str, dict]]) -> tuple[dict, dict] | None:
    meta, bars = study["metadata"], study["bars"]
    last = meta.get("actual_end")
    session_date = now.date().isoformat()
    if not (last and last < session_date <= requested_end and now.hour * 60 + now.minute >= 570):
        return None
    try:
        quote = fetch_quotes([symbol]).get(symbol)
        if not quote or quote["date"] != session_date or not all(
            (quote.get(key) or 0) > 0 for key in ("open", "high", "low", "price")
        ) or quote["as_of"][11:16] < "09:30":
            return None
        history = [row["close"] for row in study.get("snapshot", {}).get("bars", bars) if row["date"] <= last]
        close = quote["price"]
        closes = [*history, close]
        volume = quote.get("volume")
        bar = {"date": session_date, "open": quote["open"], "high": quote["high"], "low": quote["low"],
               "close": close, "volume": volume / 100 if volume is not None and meta.get("volume_unit") == "手" else volume,
               "is_intraday": True}
        for window in ma_windows:
            bar[f"ma{window}"] = sum(closes[-window:]) / window if len(closes) >= window else None
        return bar, quote
    except Exception:
        logger.warning("Tencent live candle unavailable for %s", symbol, exc_info=True)
        return None
