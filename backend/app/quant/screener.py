from __future__ import annotations

from typing import Any
from sqlalchemy.orm import Session

from app.data.market_data import market_data, POPULAR_ASHARES
from app.models.entities import RecommendationRecord


SCREENER_PRESETS: dict[str, dict[str, Any]] = {
    "value_quality": {
        "id": "value_quality",
        "name": "低估稳健白马",
        "description": "筛选市盈率合理、市值较大、剔除ST、走势平稳的价值标的",
        "filters": {
            "min_mv_billion": 20.0,
            "max_pe": 30.0,
            "min_pe": 3.0,
            "max_pb": 5.0,
            "min_change_pct": -3.0,
            "max_change_pct": 6.0,
            "exclude_st": True,
        },
    },
    "momentum_breakout": {
        "id": "momentum_breakout",
        "name": "放量动量启动",
        "description": "筛选量比放大、换手活跃、当日强势上涨且未涨停封死的动量标的",
        "filters": {
            "min_mv_billion": 8.0,
            "min_volume_ratio": 1.3,
            "min_turnover": 2.0,
            "max_turnover": 18.0,
            "min_change_pct": 2.0,
            "max_change_pct": 8.5,
            "exclude_st": True,
        },
    },
    "oversold_rebound": {
        "id": "oversold_rebound",
        "name": "超跌企稳反弹",
        "description": "筛选近60日回调充分、估值偏低、当日止跌翻红的左侧机会",
        "filters": {
            "min_mv_billion": 10.0,
            "max_pe": 35.0,
            "min_pe": 1.0,
            "max_pct_60d": -5.0,
            "min_change_pct": 0.5,
            "max_change_pct": 6.0,
            "exclude_st": True,
        },
    },
    "high_liquidity_leaders": {
        "id": "high_liquidity_leaders",
        "name": "高流动性成交龙头",
        "description": "筛选当日成交额靠前、机构关注度高的核心大票",
        "filters": {
            "min_mv_billion": 50.0,
            "min_amount_million": 500.0,
            "exclude_st": True,
        },
    },
}


def run_quantitative_screener(
    preset_id: str | None = None,
    custom_filters: dict[str, Any] | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Stage 1 deterministic A-share screener (0 LLM token cost)."""
    filters: dict[str, Any] = {}
    if preset_id and preset_id in SCREENER_PRESETS:
        filters.update(SCREENER_PRESETS[preset_id]["filters"])
    if custom_filters:
        for k, v in custom_filters.items():
            if v is not None:
                filters[k] = v

    spot = market_data.get_all_spot_snapshot()
    if not spot:
        # Graceful fallback using popular A-share kline snapshots
        fallback: list[dict[str, Any]] = []
        for item in POPULAR_ASHARES[:12]:
            df = market_data.get_daily_kline(item["symbol"], days=30)
            if not df.empty:
                last = df.iloc[-1]
                fallback.append(
                    {
                        "symbol": item["symbol"],
                        "name": item["name"],
                        "price": round(float(last["close"]), 2),
                        "change_pct": round(float(last.get("pct_chg", 0) or 0), 2),
                        "turnover_rate": round(float(last.get("turnover", 0) or 0), 2),
                        "pe_ttm": None,
                        "pb": None,
                        "total_mv": 0.0,
                        "amount": float(last.get("amount", 0) or 0),
                        "volume_ratio": 1.0,
                        "quant_score": 70,
                        "match_reasons": ["流动性核心池"],
                    }
                )
        return fallback[:limit]

    exclude_st = filters.get("exclude_st", True)
    min_mv = float(filters.get("min_mv_billion", 0) or 0) * 1e8  # 亿元 -> 元
    max_mv = float(filters.get("max_mv_billion", 0) or 0) * 1e8
    min_pe = filters.get("min_pe")
    max_pe = filters.get("max_pe")
    max_pb = filters.get("max_pb")
    min_chg = filters.get("min_change_pct")
    max_chg = filters.get("max_change_pct")
    min_turn = filters.get("min_turnover")
    max_turn = filters.get("max_turnover")
    min_vr = filters.get("min_volume_ratio")
    min_amt = float(filters.get("min_amount_million", 0) or 0) * 1e6
    max_pct_60d = filters.get("max_pct_60d")

    candidates: list[dict[str, Any]] = []
    for row in spot:
        name = row.get("name", "")
        symbol = row.get("symbol", "")
        if exclude_st and ("ST" in name.upper() or "退" in name):
            continue
        # Exclude BSE 8/4/92 by default unless specifically wanted
        if symbol.startswith(("8", "4", "92")):
            continue

        mv = float(row.get("total_mv") or 0)
        pe = row.get("pe_ttm")
        pb = row.get("pb")
        chg = float(row.get("change_pct") or 0)
        turn = float(row.get("turnover_rate") or 0)
        vr = row.get("volume_ratio")
        amt = float(row.get("amount") or 0)
        pct60 = row.get("pct_60d")

        if min_mv > 0 and mv < min_mv:
            continue
        if max_mv > 0 and mv > max_mv:
            continue
        if min_pe is not None and (pe is None or pe < float(min_pe)):
            continue
        if max_pe is not None and (pe is None or pe <= 0 or pe > float(max_pe)):
            continue
        if max_pb is not None and (pb is None or pb <= 0 or pb > float(max_pb)):
            continue
        if min_chg is not None and chg < float(min_chg):
            continue
        if max_chg is not None and chg > float(max_chg):
            continue
        if min_turn is not None and turn < float(min_turn):
            continue
        if max_turn is not None and turn > float(max_turn):
            continue
        if min_vr is not None and (vr is None or vr < float(min_vr)):
            continue
        if min_amt > 0 and amt < min_amt:
            continue
        if max_pct_60d is not None and (pct60 is None or pct60 > float(max_pct_60d)):
            continue

        # Deterministic composite quant score (0-100)
        score = 50
        reasons: list[str] = []
        if pe is not None and 5 <= pe <= 25:
            score += 12
            reasons.append(f"估值合理(PE {pe:.1f})")
        if vr is not None and vr >= 1.5:
            score += 10
            reasons.append(f"放量活跃(量比 {vr:.1f})")
        if 1.5 <= chg <= 7.0:
            score += 10
            reasons.append(f"走势偏强({chg:+.2f}%)")
        if mv >= 300e8:
            score += 8
            reasons.append(f"大市值龙头({mv/1e8:.0f}亿)")
        if amt >= 5e8:
            score += 10
            reasons.append(f"成交充沛({amt/1e8:.1f}亿)")

        candidates.append(
            {
                **row,
                "mv_billion": round(mv / 1e8, 1),
                "amount_million": round(amt / 1e6, 1),
                "quant_score": min(99, score),
                "match_reasons": reasons or ["满足初筛条件"],
            }
        )

    candidates.sort(key=lambda x: (x["quant_score"], x.get("amount", 0)), reverse=True)
    return candidates[:limit]


def refresh_recommendation_returns(db: Session) -> int:
    """Update real post-recommendation T+1 / T+5 / T+10 / T+20 returns for tracked picks."""
    records = db.query(RecommendationRecord).filter(RecommendationRecord.status == "ACTIVE").all()
    updated = 0
    for rec in records:
        if rec.recommend_price <= 0:
            continue
        df = market_data.get_daily_kline(rec.symbol, start_date=rec.recommend_date, days=40)
        if df.empty:
            continue
        sub = df[df["date"] >= rec.recommend_date].reset_index(drop=True)
        if sub.empty:
            continue

        latest_close = float(sub.iloc[-1]["close"])
        rec.latest_price = round(latest_close, 2)
        rec.current_return_pct = round((latest_close / rec.recommend_price - 1.0) * 100.0, 2)

        for idx, attr in ((1, "return_t1"), (5, "return_t5"), (10, "return_t10"), (20, "return_t20")):
            if len(sub) > idx:
                px = float(sub.iloc[idx]["close"])
                setattr(rec, attr, round((px / rec.recommend_price - 1.0) * 100.0, 2))
        updated += 1

    db.commit()
    return updated
