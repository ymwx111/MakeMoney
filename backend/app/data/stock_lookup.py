"""Interactive A-share search and public security profiles, independent of team sessions."""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

import httpx

from app.data.market_data import (
    POPULAR_ASHARES, _read_cache, _write_cache, fetch_tencent_quotes,
    to_baostock_code, to_tencent_code,
)
from app.quant.daily_rules import ASHARE_CODE_PATTERN

_DAY = 86400
_DIRECTORY_TTL = 90 * _DAY
_LOOKUP_CACHE = "quick_lookup_names"
_lock = Lock()
_quote_lock = Lock()
_CN = ZoneInfo("Asia/Shanghai")
_A_SHARE = re.compile(ASHARE_CODE_PATTERN)


def _directory() -> dict[str, dict]:
    rows = [*POPULAR_ASHARES, *(_read_cache("ashare_master_list", _DIRECTORY_TTL) or []),
            *(_read_cache(_LOOKUP_CACHE, _DIRECTORY_TTL) or [])]
    return {r["symbol"]: r for r in rows if _A_SHARE.fullmatch(r.get("symbol") or "") and r.get("name")}


def local_stock_matches(text: str) -> list[dict]:
    """Full names in text, in mention order, without a network request."""
    value = text.casefold()
    hits = [row for row in _directory().values() if row["name"].casefold() in value]
    return sorted(hits, key=lambda row: value.index(row["name"].casefold()))


def _remember(rows: list[dict]) -> None:
    if not rows:
        return
    with _lock:
        previous = _read_cache(_LOOKUP_CACHE, _DIRECTORY_TTL) or []
        by_code = {r["symbol"]: r for r in previous}
        for row in rows:
            by_code.pop(row["symbol"], None)
            by_code[row["symbol"]] = {"symbol": row["symbol"], "name": row["name"]}
        _write_cache(_LOOKUP_CACHE, list(by_code.values())[-1000:])


def _suggest(query: str) -> list[dict]:
    response = httpx.get("https://smartbox.gtimg.cn/s3/", params={"v": 2, "t": "gp", "q": query}, timeout=2.5)
    response.raise_for_status()
    # Provider returns a quoted JSON-compatible JS string with Unicode escapes.
    match = re.fullmatch(r'\s*v_hint\s*=\s*("(?:[^"\\]|\\.)*");?\s*', response.text)
    if not match:
        raise ValueError("Unrecognized securities directory response")
    records = []
    for item in json.loads(match[1]).split("^"):
        parts = item.split("~")
        if (len(parts) >= 5 and parts[0] in {"sh", "sz", "bj"}
                and _A_SHARE.fullmatch(parts[1]) and parts[2] and parts[4] == "GP-A"):
            records.append({"symbol": parts[1], "name": parts[2]})
    return records


def _suggest_eastmoney(query: str) -> list[dict]:
    response = httpx.get("https://searchapi.eastmoney.com/api/suggest/get",
                         params={"input": query, "type": 14, "count": 10}, timeout=2)
    response.raise_for_status()
    table = response.json()["QuotationCodeTable"]
    if table.get("Status") != 0:
        raise ValueError("Securities directory unavailable")
    return [{"symbol": row["Code"], "name": row["Name"]} for row in table.get("Data") or []
            if row.get("SecurityTypeName") in {"沪A", "深A", "京A"} and row.get("Name")
            and _A_SHARE.fullmatch(row.get("Code") or "")]


def lookup_stocks(query: str, limit: int = 10) -> dict:
    q = query.strip().casefold()
    qualified = re.fullmatch(r"(?:(sh|sz|bj)\.?)?(\d{6})(?:\.(sh|sz|bj))?", q)
    if qualified:
        q = qualified[2]
        if any(exchange != to_tencent_code(q)[:2] for exchange in (qualified[1], qualified[3]) if exchange):
            return {"items": [], "partial": False}
    directory = _directory()
    if not q:
        return {"items": POPULAR_ASHARES[:limit], "partial": False}
    local = [r for r in directory.values() if q in r["symbol"] or q in r["name"].casefold()]
    exact = [r for r in local if q in (r["symbol"], r["name"].casefold())]
    if exact:
        return {"items": exact[:limit], "partial": False}
    partial = False
    try:
        live = _suggest(q)
    except (httpx.HTTPError, ValueError):
        live = []
        partial = True
    if not live and not local:
        # Tencent's search directory omits some Beijing listings even when their quotes exist.
        try:
            live = _suggest_eastmoney(q)
            partial = False
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            partial = True
    _remember(live)
    combined = {r["symbol"]: r for r in [*live, *local]}
    return {"items": list(combined.values())[:limit], "partial": partial}


def _company_info(code: str) -> dict:
    key = f"quick_company_{code}"
    cached = _read_cache(key, 7 * _DAY)
    if cached:
        return cached
    try:
        response = httpx.get("https://push2.eastmoney.com/api/qt/stock/get", params={
            "secid": f"{1 if code.startswith('6') else 0}.{code}", "fltt": 2,
            "invt": 2, "fields": "f57,f58,f127,f189",
        }, timeout=2.5)
        response.raise_for_status()
        item = response.json().get("data") or {}
        if item.get("f57") == code and item.get("f58"):
            listed = str(item.get("f189", ""))
            try:
                listed = date.fromisoformat(listed).isoformat() if re.fullmatch(r"\d{8}", listed) else None
            except ValueError:
                listed = None
            industry = item.get("f127")
            profile = {"name": item["f58"], "industry": industry if industry not in ("-", "--", "") else None,
                       "listing_date": listed, "profile_source": "东方财富",
                       "profile_checked_at": datetime.now(_CN).isoformat(timespec="seconds")}
            _write_cache(key, profile)
            return profile
    except (httpx.HTTPError, ValueError, AttributeError):
        pass
    stale = _read_cache(key, _DIRECTORY_TTL)
    if stale:
        return stale
    try:
        run = subprocess.run([sys.executable, str(Path(__file__).with_name("baostock_history.py")),
                              "profile", to_baostock_code(code)],
                             capture_output=True, timeout=4, check=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        profile = json.loads(run.stdout)
        if profile.get("name"):
            profile["profile_checked_at"] = datetime.now(_CN).isoformat(timespec="seconds")
            _write_cache(key, profile)
            return profile
    except (subprocess.SubprocessError, OSError, ValueError):
        pass
    return {}


def _valid_quote(quote: dict | None, code: str) -> bool:
    if not quote or quote.get("symbol") != code:
        return False
    price = quote.get("price")
    try:
        timestamp = datetime.fromisoformat(quote["as_of"])
    except (KeyError, TypeError, ValueError):
        return False
    return timestamp.tzinfo is not None and isinstance(price, (int, float)) and math.isfinite(price) and price > 0


def _profile_quote(code: str) -> tuple[dict | None, bool]:
    key = f"quick_quote_v2_{code}"
    cached = _read_cache(key, 60)
    if _valid_quote(cached, code):
        return cached, True
    previous = _read_cache(key, 30 * _DAY)
    if not _valid_quote(previous, code):
        previous = _read_cache(f"quote_{code}", 30 * _DAY)
        if _valid_quote(previous, code):
            # Earlier writers substituted zero when these source fields were missing.
            previous = {**previous, **{field: None for field in ("change_pct", "amount", "volume", "total_mv", "change")
                                      if previous.get(field) == 0}}
        else:
            previous = None
    tcode = to_tencent_code(code)
    live = fetch_tencent_quotes([tcode], timeout=2.5, preserve_missing=True).get(tcode)
    if _valid_quote(live, code) and (not previous or datetime.fromisoformat(live["as_of"]) >= datetime.fromisoformat(previous["as_of"])):
        with _quote_lock:
            latest = _read_cache(key, 60)
            if _valid_quote(latest, code) and datetime.fromisoformat(latest["as_of"]) > datetime.fromisoformat(live["as_of"]):
                return latest, True
            _write_cache(key, live)
            return live, False
    return previous, previous is not None


def stock_profile(code: str) -> dict | None:
    if not _A_SHARE.fullmatch(code):
        return None
    company = _company_info(code)
    known = _directory().get(code, {})
    quote, from_cache = _profile_quote(code)
    if not (company or known or quote):
        return None
    prefix = to_tencent_code(code)[:2]
    exchange = {"bj": "北交所", "sh": "上交所", "sz": "深交所"}[prefix]
    board = ("科创板" if code.startswith("68") else "创业板" if code.startswith("30")
             else "北交所" if prefix == "bj" else "主板")
    default = next((r for r in POPULAR_ASHARES if r["symbol"] == code), {})
    name = company.get("name") or (quote or {}).get("name") or known.get("name") or code
    local_industry = default.get("industry") or known.get("industry")
    source = company.get("profile_source") or ("本地证券目录" if known else "腾讯行情证券名称")
    if company and not company.get("industry") and local_industry:
        source += " / 本地行业目录"
    return {
        "symbol": code, "name": name, "exchange": exchange, "board": board,
        "industry": company.get("industry") or local_industry or None,
        "listing_date": company.get("listing_date"), "profile_checked_at": company.get("profile_checked_at"),
        "profile_source": source,
        "quote": quote, "quote_source": "腾讯行情" if quote else None,
        "quote_cached": from_cache and bool(quote),
    }
