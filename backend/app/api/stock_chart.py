from datetime import date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query

from app.quant.daily_research import run_daily_research
from app.quant.daily_rules import AShareCode


stock_chart_router = APIRouter(prefix="/api/stocks", tags=["stocks"])


@stock_chart_router.get("/{symbol}/chart")
def quick_chart(symbol: AShareCode, days: Annotated[int, Query(ge=1, le=250)] = 60):
    study = run_daily_research({"mode": "chart", "symbol": symbol, "recent_bars": days,
                                "ma_windows": [5, 20, 60]})
    meta = study["metadata"]
    last = meta["actual_end"]
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    stale = bool(last and today - date.fromisoformat(last) > timedelta(days=7))
    notes = list(study["warnings"])
    if stale:
        notes.insert(0, f"可用日线截至 {last}，距今超过一周。")
    return {"symbol": symbol, "bars": study["bars"], "metadata": {**meta, "stale": stale},
            "missing": notes}
