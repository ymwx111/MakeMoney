"""Tencent intraday chart data and lightweight A-share quotes."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo

import httpx

from app.data.market_data import _safe_float, to_tencent_code

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")
SOURCE = "腾讯行情"
# httpx.Client shares its connection pool safely across FastAPI worker threads.
_client = httpx.Client(timeout=5.0)
_quote_line = re.compile(r'v_([a-z]{2}[0-9]{6})="([^"\r\n]*)"')

MAJOR_INDEX_SPECS: tuple[tuple[str, str, str], ...] = (
    ("sh000001", "000001", "上证指数"),
    ("sz399001", "399001", "深证成指"),
    ("sz399006", "399006", "创业板指"),
    ("sh000688", "000688", "科创50"),
)
ALLOWED_INDEX_SPECS: dict[str, tuple[str, str]] = {
    **{code: (symbol, name) for code, symbol, name in MAJOR_INDEX_SPECS},
    "sh000300": ("000300", "沪深300"),
}


def _trading_time(when: datetime) -> bool:
    minute = when.hour * 60 + when.minute
    return when.weekday() < 5 and (570 <= minute < 690 or 780 <= minute < 900)


def _parse_quote(fields: list[str], symbol: str, now: datetime) -> dict | None:
    if len(fields) < 38 or fields[2] != symbol:
        return None
    price = _safe_float(fields[3])
    if price is None or price <= 0:
        return None
    try:
        at = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=SHANGHAI)
    except ValueError:
        return None
    lots = _safe_float(fields[36])
    amount = _safe_float(fields[35].rsplit("/", 1)[-1]) if "/" in fields[35] else None
    amount_wan = _safe_float(fields[37])
    if amount is None and amount_wan is not None:
        amount = amount_wan * 10000
    return {"symbol": symbol, "name": fields[1], "price": price, "prev_close": _safe_float(fields[4]),
            "open": _safe_float(fields[5]), "high": _safe_float(fields[33]), "low": _safe_float(fields[34]),
            "volume": int(lots * 100) if lots is not None and lots >= 0 else None,
            "amount": amount,
            "change": _safe_float(fields[31]), "change_pct": _safe_float(fields[32]),
            "date": at.date().isoformat(), "as_of": at.isoformat(),
            "is_trading_time": at.date() == now.date() and at.hour * 60 + at.minute >= 570 and _trading_time(now),
            "source": SOURCE}


def _day_points(block: dict, prev_close: float | None, *, use_turnover_vwap: bool = True) -> list[dict]:
    raw_date = block.get("date")
    lines = block.get("data")
    if not isinstance(raw_date, str) or not isinstance(lines, list):
        return []
    try:
        day = datetime.strptime(raw_date, "%Y%m%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return []
    date = day.date().isoformat()
    points = []
    prev_cum_vol = 0
    price_total = 0.0
    for line in lines:
        fields = line.split() if isinstance(line, str) else []
        if len(fields) < 3 or not re.fullmatch(r"[0-9]{4}", fields[0]):
            continue
        hhmm = fields[0]
        hour, minute = int(hhmm[:2]), int(hhmm[2:])
        if not "0930" <= hhmm <= "1500" or minute >= 60:
            continue
        price, cum_vol = map(_safe_float, fields[1:3])
        if price is None or price <= 0 or cum_vol is None or cum_vol < 0:
            continue
        volume = max(0, int(cum_vol) - prev_cum_vol)
        prev_cum_vol = int(cum_vol)
        price_total += price
        avg_price = price_total / (len(points) + 1)
        avg_price_basis = "sample_mean"
        if use_turnover_vwap and cum_vol > 0 and len(fields) > 3:
            amount = _safe_float(fields[3])
            if amount is not None:
                for divisor in (cum_vol * 100, cum_vol):
                    candidate = amount / divisor
                    if 0.5 * price <= candidate <= 2.0 * price:
                        avg_price = candidate
                        avg_price_basis = "turnover"
                        break
        # Lightweight Charts displays these timestamps in UTC. Encode the Shanghai clock as-is.
        points.append({"timestamp": int(day.replace(hour=hour, minute=minute).timestamp()),
                       "date": date, "time": f"{hour:02d}:{minute:02d}", "price": price,
                       "avg_price": avg_price, "avg_price_basis": avg_price_basis, "volume": volume,
                       "change_pct": (price / prev_close - 1) * 100 if prev_close else None})
    return points


def fetch_intraday_series(symbol: str, span: Literal["1d", "5d"] = "1d") -> dict:
    return _fetch_intraday_by_tencent_code(to_tencent_code(symbol), span, use_turnover_vwap=True)


def fetch_index_intraday_series(index_code: str, span: Literal["1d", "5d"] = "1d") -> dict:
    code = index_code.strip().lower()
    if code not in ALLOWED_INDEX_SPECS:
        raise ValueError(f"Unsupported index code: {index_code}")
    # Exchange turnover and volume do not measure the price of an index point.
    series = _fetch_intraday_by_tencent_code(code, span, use_turnover_vwap=False)
    return {**series, "code": code, "name": (series["quote"] or {}).get("name") or ALLOWED_INDEX_SPECS[code][1]}


def _fetch_intraday_by_tencent_code(
    code: str, span: Literal["1d", "5d"] = "1d", *, use_turnover_vwap: bool = True
) -> dict:
    result = {"symbol": code[2:], "span": span, "points": [], "quote": None, "source": SOURCE}
    endpoint = "minute" if span == "1d" else "day"
    try:
        response = _client.get(f"https://web.ifzq.gtimg.cn/appstock/app/{endpoint}/query", params={"code": code})
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") != 0:
            return result
        stock = payload["data"][code]
        now = datetime.now(SHANGHAI)
        fields = (stock.get("qt") or {}).get(code)
        quote = _parse_quote(fields, code[2:], now) if isinstance(fields, list) else None
        if quote:
            result["quote"] = {**quote, "is_live": quote["is_trading_time"]}
        blocks = [stock["data"]] if span == "1d" else stock["data"]
        previous_close = None
        for block in sorted((block for block in blocks if isinstance(block, dict)), key=lambda block: str(block.get("date", ""))):
            baseline = previous_close
            if quote and quote["date"].replace("-", "") == block.get("date"):
                baseline = quote["prev_close"] or baseline
            points = _day_points(block, baseline if baseline and baseline > 0 else None, use_turnover_vwap=use_turnover_vwap)
            if points:
                result["points"].extend(points)
                previous_close = points[-1]["price"]
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as exc:
        logger.warning("Tencent intraday request failed for %s: %s", code, exc)
    return result


def fetch_live_index_quotes() -> list[dict]:
    codes = ",".join(code for code, _, _ in MAJOR_INDEX_SPECS)
    try:
        response = _client.get(f"https://qt.gtimg.cn/q={codes}")
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("Tencent live index quote request failed: %s", exc)
        return []

    now = datetime.now(SHANGHAI)
    payloads = dict(_quote_line.findall(response.content.decode("gb18030", errors="replace")))
    quotes = []
    for code, symbol, name in MAJOR_INDEX_SPECS:
        if (payload := payloads.get(code)) and (quote := _parse_quote(payload.split("~"), symbol, now)):
            quotes.append({**quote, "code": code, "name": quote["name"] or name})
    return quotes


def fetch_live_quote_ticks(symbols: list[str]) -> dict[str, dict]:
    codes = list(dict.fromkeys(map(to_tencent_code, symbols)))
    now = datetime.now(SHANGHAI)
    quotes = {}
    for start in range(0, len(codes), 40):
        batch = codes[start:start + 40]
        try:
            response = _client.get(f"https://qt.gtimg.cn/q={','.join(batch)}")
            response.raise_for_status()
            for match in _quote_line.finditer(response.content.decode("gb18030", errors="replace")):
                code, payload = match.groups()
                if code in batch and (quote := _parse_quote(payload.split("~"), code[2:], now)):
                    quotes[code[2:]] = quote
        except httpx.HTTPError as exc:
            logger.warning("Tencent live quote request failed: %s", exc)
    return quotes
