from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import Future
from datetime import datetime, time as wall_time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from threading import Lock, Thread
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from app.core.config import DATA_DIR

logger = logging.getLogger(__name__)

CACHE_DIR = DATA_DIR / "market_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

_MAJOR_INDEX_TARGETS = [
    ("000001", "sh000001", "上证指数"),
    ("399001", "sz399001", "深证成指"),
    ("399006", "sz399006", "创业板指"),
    ("000300", "sh000300", "沪深300"),
]
_RADAR_TTL_SECONDS = 300
_RADAR_PRIMARY_WAIT_SECONDS = 0.8
_SHANGHAI = ZoneInfo("Asia/Shanghai")

# Curated high-liquidity A-share liquid universe for fast fallback/screening
POPULAR_ASHARES: list[dict[str, str]] = [
    {"symbol": "600519", "name": "贵州茅台", "industry": "白酒"},
    {"symbol": "300750", "name": "宁德时代", "industry": "电池"},
    {"symbol": "000858", "name": "五粮液", "industry": "白酒"},
    {"symbol": "601318", "name": "中国平安", "industry": "保险"},
    {"symbol": "600036", "name": "招商银行", "industry": "银行"},
    {"symbol": "002594", "name": "比亚迪", "industry": "汽车整车"},
    {"symbol": "600900", "name": "长江电力", "industry": "电力"},
    {"symbol": "000333", "name": "美的集团", "industry": "白色家电"},
    {"symbol": "601899", "name": "紫金矿业", "industry": "工业金属"},
    {"symbol": "688981", "name": "中芯国际", "industry": "半导体"},
    {"symbol": "300059", "name": "东方财富", "industry": "证券"},
    {"symbol": "600276", "name": "恒瑞医药", "industry": "化学制药"},
    {"symbol": "601012", "name": "隆基绿能", "industry": "光伏设备"},
    {"symbol": "002475", "name": "立讯精密", "industry": "消费电子"},
    {"symbol": "600309", "name": "万华化学", "industry": "化学制品"},
    {"symbol": "000001", "name": "平安银行", "industry": "银行"},
    {"symbol": "601138", "name": "工业富联", "industry": "通信设备"},
    {"symbol": "002230", "name": "科大讯飞", "industry": "软件开发"},
    {"symbol": "688111", "name": "金山办公", "industry": "软件开发"},
    {"symbol": "300308", "name": "中际旭创", "industry": "通信设备"},
    {"symbol": "600030", "name": "中信证券", "industry": "证券"},
    {"symbol": "601888", "name": "中国中免", "industry": "旅游零售"},
    {"symbol": "000725", "name": "京东方A", "industry": "光学光电子"},
    {"symbol": "600887", "name": "伊利股份", "industry": "饮料乳品"},
    {"symbol": "002415", "name": "海康威视", "industry": "计算机设备"},
    {"symbol": "601919", "name": "中远海控", "industry": "航运港口"},
    {"symbol": "600585", "name": "海螺水泥", "industry": "水泥"},
    {"symbol": "300760", "name": "迈瑞医疗", "industry": "医疗器械"},
    {"symbol": "603288", "name": "海天味业", "industry": "调味发酵品"},
    {"symbol": "002371", "name": "北方华创", "industry": "半导体"},
]


def normalize_symbol(symbol: str) -> str:
    s = symbol.strip().upper()
    for prefix in ("SH.", "SZ.", "BJ.", "SH", "SZ", "BJ"):
        if s.startswith(prefix):
            s = s[len(prefix):]
            break
    if "." in s:
        s = s.split(".")[0]
    return s.zfill(6) if s.isdigit() else s


def to_baostock_code(symbol: str) -> str:
    code = normalize_symbol(symbol)
    if code.startswith(("8", "4", "92")):
        return f"bj.{code}"
    if code.startswith(("6", "9")):
        return f"sh.{code}"
    return f"sz.{code}"


def to_tencent_code(symbol: str) -> str:
    code = normalize_symbol(symbol)
    if code.startswith(("8", "4", "92")):
        return f"bj{code}"
    if code.startswith(("6", "9")):
        return f"sh{code}"
    return f"sz{code}"


def _safe_float(val: str | None) -> float | None:
    if val is None or val == "":
        return None
    try:
        number = float(val)
        return number if math.isfinite(number) else None
    except Exception:
        return None


def fetch_tencent_quotes(
    tencent_codes: list[str], *, timeout: float = 6.0, preserve_missing: bool = False
) -> dict[str, dict[str, Any]]:
    """Fast, reliable, free real-time A-share & index quotes via Tencent Finance."""
    if not tencent_codes:
        return {}
    import httpx

    out: dict[str, dict[str, Any]] = {}
    # Batch 40 symbols per request
    for i in range(0, len(tencent_codes), 40):
        batch = tencent_codes[i : i + 40]
        url = f"https://qt.gtimg.cn/q={','.join(batch)}"
        try:
            resp = httpx.get(url, timeout=timeout)
            resp.encoding = "gbk"
            for line in resp.text.splitlines():
                if '="' not in line:
                    continue
                lhs, rhs = line.split('="', 1)
                raw_code = lhs.split("_")[-1].strip()
                parts = rhs.rstrip('";').split("~")
                if len(parts) < 47 or not parts[1]:
                    continue
                price = _safe_float(parts[3]) or 0.0
                pre_close = _safe_float(parts[4]) or price
                change = _safe_float(parts[31]) or round(price - pre_close, 2)
                change_pct = _safe_float(parts[32]) or 0.0
                turnover = _safe_float(parts[38])
                pe_ttm = _safe_float(parts[39])
                mv_billion = _safe_float(parts[45])  # 总市值(亿元)
                pb = _safe_float(parts[46])
                volume_lots = _safe_float(parts[36]) or 0.0
                amount_wan = _safe_float(parts[37]) or 0.0
                vol_ratio = _safe_float(parts[49]) if len(parts) > 49 else None

                sym = parts[2].strip()
                quote = {
                    "symbol": sym,
                    "name": parts[1].strip(),
                    "open": _safe_float(parts[5]),
                    "previous_close": _safe_float(parts[4]),
                    "high": _safe_float(parts[33]),
                    "low": _safe_float(parts[34]),
                    "price": round(price, 2),
                    "change": round(change, 2),
                    "change_pct": round(change_pct, 2),
                    "turnover_rate": round(turnover, 2) if turnover is not None else None,
                    "pe_ttm": round(pe_ttm, 2) if pe_ttm is not None else None,
                    "pb": round(pb, 2) if pb is not None else None,
                    "total_mv": (mv_billion * 1e8) if mv_billion is not None else 0.0,
                    "mv_billion": round(mv_billion, 2) if mv_billion is not None else None,
                    "volume": volume_lots * 100.0,
                    "amount": amount_wan * 1e4,
                    "volume_ratio": round(vol_ratio, 2) if vol_ratio is not None else None,
                }
                if preserve_missing:
                    for field, index in (("change_pct", 32), ("amount", 37), ("volume", 36),
                                         ("change", 31), ("total_mv", 45)):
                        if _safe_float(parts[index]) is None:
                            quote[field] = None
                    for field in ("open", "previous_close", "high", "low"):
                        if quote[field] is not None and quote[field] <= 0:
                            quote[field] = None
                try:
                    quote["as_of"] = datetime.strptime(parts[30], "%Y%m%d%H%M%S").replace(
                        tzinfo=_SHANGHAI
                    ).isoformat()
                except ValueError:
                    pass
                out[raw_code] = quote
        except Exception as exc:
            logger.warning("Tencent quote fetch failed: %s", exc)
    return out


def get_limit_pct(symbol: str, name: str = "") -> float:
    """Return A-share daily price limit ratio (0.05 ST, 0.10 Main, 0.20 ChiNext/STAR, 0.30 BSE)."""
    if "ST" in name.upper():
        return 0.05
    code = normalize_symbol(symbol)
    if code.startswith(("300", "301", "688", "689")):
        return 0.20
    if code.startswith(("8", "4", "92")):
        return 0.30
    return 0.10


def _read_cache(cache_name: str, ttl_seconds: int) -> Any | None:
    p = CACHE_DIR / f"{cache_name}.json"
    if not p.exists():
        return None
    if time.time() - p.stat().st_mtime > ttl_seconds:
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_cache(cache_name: str, data: Any) -> None:
    p = CACHE_DIR / f"{cache_name}.json"
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CACHE_DIR, delete=False) as file:
            temp_path = Path(file.name)
            json.dump(data, file, ensure_ascii=False)
        os.replace(temp_path, p)
    except Exception as exc:
        logger.warning("Cache write failed for %s: %s", cache_name, exc)
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


def get_market_session_status() -> dict[str, str]:
    now = datetime.now()
    wd = now.weekday()
    hm = now.hour * 100 + now.minute
    if wd >= 5:
        return {"status": "CLOSED", "label": "周末休市"}
    if hm < 915:
        return {"status": "PRE_MARKET", "label": "A股盘前"}
    if 915 <= hm < 930:
        return {"status": "AUCTION", "label": "集合竞价"}
    if (930 <= hm <= 1130) or (1300 <= hm <= 1500):
        return {"status": "TRADING", "label": "A股交易中"}
    if 1130 < hm < 1300:
        return {"status": "MIDDAY_BREAK", "label": "午间休市"}
    return {"status": "POST_MARKET", "label": "A股盘后"}


def _radar_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _radar_stock(
    symbol: str, name: str, pct: float, price: float | None, previous: float | None
) -> tuple[float, bool, bool]:
    limit = get_limit_pct(symbol, name)
    if price is not None and previous is not None and price > 0 and previous > 0:
        # Exchange limits are rounded to the nearest tick, or one fen for A-shares.
        close = Decimal(str(previous))
        ratio = Decimal(str(limit))
        tick = Decimal("0.01")
        limit_up = (close * (1 + ratio)).quantize(tick, rounding=ROUND_HALF_UP)
        limit_down = (close * (1 - ratio)).quantize(tick, rounding=ROUND_HALF_UP)
        return pct, pct > 0 and price == float(limit_up), pct < 0 and price == float(limit_down)
    return pct, math.isclose(pct, limit * 100, abs_tol=0.05), math.isclose(pct, -limit * 100, abs_tol=0.05)


def _radar_payload(
    source: str,
    sectors: list[dict[str, Any]],
    stocks: list[tuple[float, bool, bool]],
    indices: list[float] | None = None,
) -> dict[str, Any]:
    advancing = sum(pct > 0 for pct, _, _ in stocks)
    declining = sum(pct < 0 for pct, _, _ in stocks)
    flat = len(stocks) - advancing - declining
    if stocks:
        score = round(100 * (advancing + flat / 2) / len(stocks))
    elif indices:
        positive = sum(pct > 0 for pct in indices)
        unchanged = sum(pct == 0 for pct in indices)
        score = round(100 * (positive + unchanged / 2) / len(indices))
    else:
        score = 50

    ranked = sorted(sectors, key=lambda row: row["change_pct"])
    if not ranked:
        ranked = [{"name": "行情暂不可用", "change_pct": 0.0, "leader": "", "leader_pct": 0.0}]
    labels = ("冰点谨慎", "偏弱震荡", "中性平衡", "偏暖活跃", "情绪高潮")
    return {
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": source,
        "sentiment_score": score,
        "sentiment_label": labels[min(score // 20, 4)],
        "advancing": advancing,
        "declining": declining,
        "flat": flat,
        "limit_up": sum(up for _, up, _ in stocks),
        "limit_down": sum(down for _, _, down in stocks),
        "top_sectors": ranked[-8:][::-1],
        "bottom_sectors": ranked[:8],
    }


def _akshare_radar() -> dict[str, Any] | None:
    try:
        import akshare as ak

        sectors = []
        for row in ak.stock_board_industry_name_em().to_dict("records"):
            pct = _radar_number(row.get("涨跌幅"))
            name = row.get("板块名称")
            if pct is not None and isinstance(name, str) and name:
                leader = row.get("领涨股票")
                sectors.append({
                    "name": name,
                    "change_pct": pct,
                    "leader": leader if isinstance(leader, str) else "",
                    "leader_pct": _radar_number(row.get("领涨股票-涨跌幅")) or 0.0,
                })
        if not sectors:
            return None

        stocks = []
        for row in ak.stock_zh_a_spot_em().to_dict("records"):
            pct = _radar_number(row.get("涨跌幅"))
            price = _radar_number(row.get("最新价"))
            if pct is not None and (price is None or price > 0):
                stocks.append(_radar_stock(
                    str(row.get("代码", "")), str(row.get("名称", "")), pct, price,
                    _radar_number(row.get("昨收")),
                ))
        if stocks:
            return _radar_payload("akshare", sectors, stocks)
    except Exception as exc:
        logger.warning("AKShare market radar failed: %s", exc)
    return None


def _tencent_radar() -> dict[str, Any] | None:
    stock_codes = [to_tencent_code(stock["symbol"]) for stock in POPULAR_ASHARES]
    index_codes = [code for _, code, _ in _MAJOR_INDEX_TARGETS]
    try:
        quotes = fetch_tencent_quotes(stock_codes + index_codes, timeout=1.0)
    except Exception as exc:
        logger.warning("Tencent market radar failed: %s", exc)
        return None

    industries: dict[str, list[tuple[float, str]]] = {}
    stocks = []
    for stock, code in zip(POPULAR_ASHARES, stock_codes):
        quote = quotes.get(code, {})
        pct = _radar_number(quote.get("change_pct"))
        price = _radar_number(quote.get("price"))
        if pct is None or (price is not None and price <= 0):
            continue
        name = quote.get("name") or stock["name"]
        change = _radar_number(quote.get("change"))
        previous = round(price - change, 2) if price is not None and change is not None else None
        stocks.append(_radar_stock(stock["symbol"], name, pct, price, previous))
        industries.setdefault(stock["industry"], []).append((pct, name))
    sectors = []
    for name, members in industries.items():
        leader_pct, leader = max(members)
        sectors.append({
            "name": name,
            "change_pct": round(sum(pct for pct, _ in members) / len(members), 2),
            "leader": leader,
            "leader_pct": leader_pct,
        })
    indices = []
    for code in index_codes:
        quote = quotes.get(code, {})
        pct = _radar_number(quote.get("change_pct"))
        price = _radar_number(quote.get("price"))
        if pct is not None and (price is None or price > 0):
            indices.append(pct)
    if stocks or indices:
        return _radar_payload("tencent_core_fallback", sectors, stocks, indices)
    return None


class MarketDataService:
    """Unified free A-share market data layer: AKShare primary + BaoStock fallback + local cache."""

    def __init__(self) -> None:
        self._radar_lock = Lock()
        self._radar_refresh: Future[dict[str, Any] | None] | None = None

    def get_market_radar(self) -> dict[str, Any]:
        with self._radar_lock:
            refresh = self._radar_refresh
            if refresh is not None and refresh.done():
                self._radar_refresh = None
                if radar := refresh.result():
                    _write_cache("market_radar", radar)
                    return radar

            cached = _read_cache("market_radar", ttl_seconds=_RADAR_TTL_SECONDS)
            if cached:
                return cached

            if self._radar_refresh is None:
                refresh = Future()
                self._radar_refresh = refresh
                # AKShare paginates the all-market snapshot. Let it finish in the
                # background while requests use one bounded, batched Tencent call.
                Thread(target=lambda: refresh.set_result(_akshare_radar()), daemon=True).start()
            else:
                refresh = self._radar_refresh

            try:
                radar = refresh.result(timeout=_RADAR_PRIMARY_WAIT_SECONDS)
                self._radar_refresh = None
            except TimeoutError:
                radar = None

            radar = radar or _tencent_radar()
            if radar:
                _write_cache("market_radar", radar)
                return radar
            return _read_cache("market_radar", ttl_seconds=86400) or _radar_payload(
                "tencent_core_fallback", [], []
            )

    def get_major_indices(self) -> list[dict[str, Any]]:
        cached = _read_cache("major_indices", ttl_seconds=60)
        if cached:
            return cached

        targets = _MAJOR_INDEX_TARGETS
        results: list[dict[str, Any]] = []

        # 1) Fast & reliable real-time Tencent Finance quotes
        qt = fetch_tencent_quotes([t[1] for t in targets])
        for code, tcode, fallback_name in targets:
            if tcode in qt and qt[tcode]["price"] > 0:
                q = qt[tcode]
                results.append(
                    {
                        "symbol": code,
                        "name": q["name"] or fallback_name,
                        "price": q["price"],
                        "change": q["change"],
                        "change_pct": q["change_pct"],
                        "volume": q["amount"],
                    }
                )

        # 2) Fallback: BaoStock latest daily bar
        if not results:
            try:
                import baostock as bs

                lg = bs.login()
                if lg.error_code == "0":
                    end_dt = datetime.now().strftime("%Y-%m-%d")
                    start_dt = (datetime.now() - timedelta(days=15)).strftime("%Y-%m-%d")
                    bs_codes = [
                        ("000001", "sh.000001", "上证指数"),
                        ("399001", "sz.399001", "深证成指"),
                        ("399006", "sz.399006", "创业板指"),
                        ("000300", "sh.000300", "沪深300"),
                    ]
                    for code, bcode, name in bs_codes:
                        rs = bs.query_history_k_data_plus(
                            bcode, "date,close,preclose,pctChg,amount",
                            start_date=start_dt, end_date=end_dt, frequency="d"
                        )
                        rows = []
                        while rs.error_code == "0" and rs.next():
                            rows.append(rs.get_row_data())
                        if rows:
                            last = rows[-1]
                            close = float(last[1] or 0)
                            pre = float(last[2] or close)
                            pct = float(last[3] or 0)
                            results.append(
                                {
                                    "symbol": code,
                                    "name": name,
                                    "price": round(close, 2),
                                    "change": round(close - pre, 2),
                                    "change_pct": round(pct, 2),
                                    "volume": float(last[4] or 0),
                                }
                            )
                    bs.logout()
            except Exception as exc:
                logger.warning("BaoStock index fallback failed: %s", exc)

        if results:
            _write_cache("major_indices", results)
        return results

    def get_ashare_master_list(self) -> list[dict[str, str]]:
        """Full 5,000+ A-share code & name directory cached locally for 24 hours."""
        cached = _read_cache("ashare_master_list", ttl_seconds=86400)
        if cached:
            return cached

        items: list[dict[str, str]] = []
        # 1) Try BaoStock query_all_stock (very stable)
        try:
            import baostock as bs

            lg = bs.login()
            if lg.error_code == "0":
                for offset in range(0, 10):
                    day_str = (datetime.now() - timedelta(days=offset)).strftime("%Y-%m-%d")
                    rs = bs.query_all_stock(day=day_str)
                    rows = []
                    while rs.error_code == "0" and rs.next():
                        rows.append(rs.get_row_data())
                    if rows:
                        for row in rows:
                            bcode = row[0]  # sh.600206
                            name = row[2] if len(row) > 2 else ""
                            if "." not in bcode:
                                continue
                            ex, num = bcode.split(".", 1)
                            # Keep A-share equities (60xxxx, 68xxxx, 00xxxx, 30xxxx)
                            if (ex == "sh" and num.startswith(("60", "68"))) or (
                                ex == "sz" and num.startswith(("00", "30"))
                            ):
                                items.append({"symbol": num, "name": name, "industry": ""})
                        break
                bs.logout()
        except Exception as exc:
            logger.warning("BaoStock master list failed: %s", exc)

        # 2) Fallback: AKShare code-name table
        if not items:
            try:
                import akshare as ak

                df = ak.stock_info_a_code_name()
                if df is not None and not df.empty:
                    for _, row in df.iterrows():
                        items.append(
                            {
                                "symbol": str(row.get("code", "")).zfill(6),
                                "name": str(row.get("name", "")),
                                "industry": "",
                            }
                        )
            except Exception as exc:
                logger.warning("AKShare code_name failed: %s", exc)

        if items:
            _write_cache("ashare_master_list", items)
        return items or POPULAR_ASHARES

    def get_all_spot_snapshot(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Get A-share spot snapshot (cached 10 minutes to respect free API limits)."""
        if not force_refresh:
            cached = _read_cache("ashare_spot_all", ttl_seconds=600)
            if cached:
                return cached

        records: list[dict[str, Any]] = []
        try:
            import akshare as ak

            df = ak.stock_zh_a_spot_em()
            if df is not None and not df.empty:
                for _, row in df.iterrows():
                    price = row.get("最新价")
                    if pd.isna(price) or float(price) <= 0:
                        continue
                    records.append(
                        {
                            "symbol": str(row.get("代码", "")).zfill(6),
                            "name": str(row.get("名称", "")),
                            "price": round(float(price), 2),
                            "change_pct": round(float(row.get("涨跌幅", 0) or 0), 2),
                            "volume": float(row.get("成交量", 0) or 0),
                            "amount": float(row.get("成交额", 0) or 0),
                            "turnover_rate": round(float(row.get("换手率", 0) or 0), 2),
                            "pe_ttm": round(float(row.get("市盈率-动态", 0) or 0), 2)
                            if not pd.isna(row.get("市盈率-动态")) else None,
                            "pb": round(float(row.get("市净率", 0) or 0), 2)
                            if not pd.isna(row.get("市净率")) else None,
                            "total_mv": float(row.get("总市值", 0) or 0),
                            "volume_ratio": round(float(row.get("量比", 0) or 0), 2)
                            if not pd.isna(row.get("量比")) else None,
                            "pct_60d": round(float(row.get("60日涨跌幅", 0) or 0), 2)
                            if not pd.isna(row.get("60日涨跌幅")) else None,
                        }
                    )
        except Exception as exc:
            logger.warning("AKShare spot_em failed: %s", exc)

        if records:
            _write_cache("ashare_spot_all", records)
        return records

    def search_stocks(self, query: str, limit: int = 15) -> list[dict[str, Any]]:
        q = query.strip().lower()
        # Instant fast-path for exact 6-digit A-share code (50ms via Tencent real-time quote)
        if q.isdigit() and len(q) == 6:
            tcode = to_tencent_code(q)
            qt = fetch_tencent_quotes([tcode])
            if tcode in qt:
                return [qt[tcode]]

        master = self.get_ashare_master_list()
        if not q:
            matched = POPULAR_ASHARES[:limit]
        else:
            matched = [
                r for r in master
                if q in r["symbol"].lower() or q in r["name"].lower()
            ][:limit]

        # Enrich matched results with fast real-time Tencent quotes
        if matched:
            tcodes = [to_tencent_code(m["symbol"]) for m in matched]
            qt = fetch_tencent_quotes(tcodes)
            enriched: list[dict[str, Any]] = []
            for m, tc in zip(matched, tcodes):
                if tc in qt:
                    enriched.append({**m, **qt[tc]})
                else:
                    enriched.append(m)
            return enriched
        return []

    def get_stock_info(self, symbol: str) -> dict[str, Any]:
        code = normalize_symbol(symbol)
        cache_key = f"quote_{code}"
        cached = _read_cache(cache_key, ttl_seconds=60)
        if cached:
            return cached

        # 1) Fast live quote from Tencent Finance (name, price, change%, PE, PB, MV, turnover)
        tcode = to_tencent_code(code)
        qt = fetch_tencent_quotes([tcode])
        if tcode in qt and qt[tcode]["price"] > 0:
            info = qt[tcode]
            _write_cache(cache_key, info)
            return info

        # 2) Fallback to cached spot snapshot
        spot = self.get_all_spot_snapshot()
        for item in spot:
            if item["symbol"] == code:
                return item

        # 3) Fallback to master list
        for item in self.get_ashare_master_list():
            if item["symbol"] == code:
                return {**item, "price": 0.0, "change_pct": 0.0}

        return {"symbol": code, "name": code, "industry": "", "price": 0.0, "change_pct": 0.0}

    def get_daily_kline(
        self,
        symbol: str,
        start_date: str | None = None,
        end_date: str | None = None,
        days: int = 240,
    ) -> pd.DataFrame:
        """Fetch前复权(qfq) daily OHLCV DataFrame with columns: date, open, high, low, close, volume, amount, pct_chg, turnover."""
        code = normalize_symbol(symbol)
        market_now = datetime.now(_SHANGHAI)
        market_date = market_now.strftime("%Y%m%d")
        end_dt = end_date or market_date
        end_dt_clean = end_dt.replace("-", "")
        if start_date:
            start_dt_clean = start_date.replace("-", "")
        else:
            anchor = datetime.strptime(end_dt_clean, "%Y%m%d") if end_date else market_now
            start_dt_clean = (anchor - timedelta(days=int(days * 1.6))).strftime("%Y%m%d")

        # v2 keeps the provider and uses shares for both providers.
        cache_key = f"kline_v2_{code}_{start_dt_clean}_{end_dt_clean}"
        if end_dt_clean >= market_date and market_now.time() >= wall_time(15):
            # The last bar in the intraday cache may still be incomplete.
            cache_key += "_closed"
        cached = _read_cache(cache_key, ttl_seconds=1800)
        if isinstance(cached, dict) and cached.get("rows"):
            df = pd.DataFrame(cached["rows"])
            df.attrs.update(cached["metadata"])
            return df

        df = pd.DataFrame()
        # 1) Try AKShare
        try:
            import akshare as ak

            history = getattr(ak, "stock_zh_a_hist_em", None) or ak.stock_zh_a_hist
            raw = history(
                symbol=code,
                period="daily",
                start_date=start_dt_clean,
                end_date=end_dt_clean,
                adjust="qfq",
            )
            if raw is not None and not raw.empty:
                df = pd.DataFrame(
                    {
                        "date": pd.to_datetime(raw["日期"]).dt.strftime("%Y-%m-%d"),
                        "open": pd.to_numeric(raw["开盘"], errors="coerce"),
                        "high": pd.to_numeric(raw["最高"], errors="coerce"),
                        "low": pd.to_numeric(raw["最低"], errors="coerce"),
                        "close": pd.to_numeric(raw["收盘"], errors="coerce"),
                        "volume": pd.to_numeric(raw["成交量"], errors="coerce") * 100,
                        "amount": pd.to_numeric(raw["成交额"], errors="coerce"),
                        "pct_chg": pd.to_numeric(raw["涨跌幅"], errors="coerce"),
                        "turnover": pd.to_numeric(raw["换手率"], errors="coerce"),
                    }
                ).dropna(subset=["close"]).reset_index(drop=True)
                df.attrs["source"] = "AKShare / 东方财富"
        except Exception as exc:
            logger.warning("AKShare daily kline failed for %s: %s", code, exc)

        # Isolate the SDK's global socket from concurrent requests and enforce a deadline.
        if df.empty:
            try:
                process = subprocess.run(
                    [sys.executable, str(Path(__file__).with_name("baostock_history.py")),
                     to_baostock_code(code), start_dt_clean, end_dt_clean],
                    capture_output=True, timeout=12, check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                rows = json.loads(process.stdout)
                if rows:
                    raw = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close",
                                                      "volume", "amount", "pct_chg", "turnover"])
                    for col in raw.columns.drop("date"):
                        raw[col] = pd.to_numeric(raw[col], errors="coerce")
                    df = raw.dropna(subset=["close"]).reset_index(drop=True)
                    df.attrs["source"] = "BaoStock"
            except Exception as exc:
                logger.warning("BaoStock daily kline fallback failed for %s: %s", code, exc)

        if not df.empty:
            df.attrs.update(adjustment="qfq", volume_unit="股", as_of=market_now.isoformat())
            _write_cache(cache_key, {"metadata": df.attrs, "rows": df.to_dict(orient="records")})
        return df

    def get_stock_news(self, symbol: str, limit: int = 8) -> list[dict[str, Any]]:
        code = normalize_symbol(symbol)
        cache_key = f"news_{code}"
        cached = _read_cache(cache_key, ttl_seconds=1800)
        if cached:
            return cached[:limit]

        items: list[dict[str, Any]] = []
        try:
            import akshare as ak

            df = ak.stock_news_em(symbol=code)
            if df is not None and not df.empty:
                for _, row in df.head(limit).iterrows():
                    items.append(
                        {
                            "title": str(row.get("新闻标题", "")),
                            "content": str(row.get("新闻内容", ""))[:300],
                            "time": str(row.get("发布时间", "")),
                            "source": str(row.get("文章来源", "")),
                            "url": str(row.get("新闻链接", "")),
                        }
                    )
        except Exception as exc:
            logger.warning("AKShare stock_news_em failed for %s: %s", code, exc)

        if items:
            _write_cache(cache_key, items)
        return items


market_data = MarketDataService()
