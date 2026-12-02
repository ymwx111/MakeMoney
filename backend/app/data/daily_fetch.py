"""Bound the interactive wait and reuse a single dated cache on a provider outage."""
from __future__ import annotations

from concurrent.futures import Future, TimeoutError
from datetime import datetime, timezone
import json
import logging
from threading import Lock, Thread
from zoneinfo import ZoneInfo

import pandas as pd

from app.data.market_data import CACHE_DIR, market_data

logger = logging.getLogger(__name__)
_lock = Lock()
_fetches = {}
FETCH_TIMEOUT = 18


def _cached(symbol, start, end):
    # One provider vintage per run. Combining vintages can change qfq ratios.
    best = None
    for pattern in (f"kline_v2_{symbol}_*.json", f"kline_{symbol}_*.json"):
        for path in CACHE_DIR.glob(pattern):
            try:
                parts = path.stem.removesuffix("_closed").split("_")
                if parts[-1] < start.replace("-", "") or parts[-2] > end.replace("-", ""):
                    continue
                item = json.loads(path.read_text(encoding="utf-8"))
                raw = item["rows"] if isinstance(item, dict) else item
                rows = [r for r in raw if start <= r["date"] <= end]
                if not rows:
                    continue
                timestamp = path.stat().st_mtime
                meta = (dict(item["metadata"]) if isinstance(item, dict) else
                        {"source": "旧版本地行情缓存（供应商未记录）", "volume_unit": "原始单位未记录",
                         "adjustment": "qfq", "as_of_basis": "旧缓存文件修改时间",
                         "as_of": datetime.fromtimestamp(timestamp, timezone.utc).isoformat()})
                # An older intraday cache's final row may be provisional.
                fetched_at = datetime.fromisoformat(meta["as_of"])
                if fetched_at.tzinfo:
                    fetched_at = fetched_at.astimezone(ZoneInfo("Asia/Shanghai"))
                if fetched_at.hour < 15 and not path.stem.endswith("_closed"):
                    rows = [r for r in rows if r["date"] < fetched_at.date().isoformat()]
                if not rows:
                    continue
                rank = (len(rows), isinstance(item, dict), max(r["date"] for r in rows), timestamp)
                if best is None or rank > best[0]:
                    best = (rank, rows, meta)
            except (OSError, ValueError, KeyError, TypeError):
                continue
    if best:
        frame = pd.DataFrame(best[1])
        frame.attrs.update(best[2])
        frame.attrs["retrieval_note"] = "在线取数未完成，使用单次本地缓存。数据截至时间与供应商按该缓存记录。"
        return frame
    frame = pd.DataFrame()
    frame.attrs["retrieval_note"] = "在线行情源未返回有效日线，本地没有覆盖该区间的缓存。"
    return frame


def _run(key, future):
    symbol, start, end = key
    try:
        future.set_result(market_data.get_daily_kline(symbol, start_date=start, end_date=end))
    except Exception as exc:
        future.set_exception(exc)
    finally:
        with _lock:
            _fetches.pop(key, None)


def fetch_daily(symbol, start, end):
    key = (symbol, start, end)
    with _lock:
        future = _fetches.get(key)
        if future is None and len(_fetches) < 4:
            future = Future()
            _fetches[key] = future
            Thread(target=_run, args=(key, future), daemon=True).start()
    if future is not None:
        try:
            frame = future.result(timeout=FETCH_TIMEOUT)
            if not frame.empty:
                return frame
        except TimeoutError:
            logger.warning("Daily history exceeded interactive deadline for %s", symbol)
        except Exception as exc:
            logger.warning("Daily history failed for %s: %s", symbol, type(exc).__name__)
    return _cached(symbol, start, end)
