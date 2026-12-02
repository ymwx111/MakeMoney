from __future__ import annotations

import json
import math
from datetime import datetime
from threading import Lock
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import desc
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.deepseek_engine import (
    analyze_stock_with_agents,
    diagnose_backtest_with_ai,
    rank_screener_candidates_with_ai,
    _build_client,
    _chat,
)
from app.core.database import get_db
from app.core.runtime_guard import runtime_bootstrap
from app.core.settings_store import (
    get_runtime_settings,
    mask_secret,
    update_runtime_settings,
)
from app.data.market_data import (
    get_market_session_status,
    market_data,
    normalize_symbol,
)
from app.execution.broker import paper_broker
from app.data.stock_lookup import lookup_stocks, stock_profile
from app.models.entities import (
    AccountState,
    BacktestRun,
    DailyAnalysisReport,
    GuardianAccount,
    Position,
    RecommendationRecord,
    SchedulerLog,
    TradeOrder,
    TradeProposal,
    WatchlistItem,
)
from app.portfolio.accounts import AccountMode, create_guardian_account, list_guardian_accounts
from app.quant.backtester import STRATEGY_TEMPLATES, run_ashare_backtest
from app.quant.indicators import compute_indicators, summarize_latest_indicators
from app.quant.risk import evaluate_trade_risk
from app.quant.screener import (
    SCREENER_PRESETS,
    refresh_recommendation_returns,
    run_quantitative_screener,
)
from app.scheduler.jobs import run_daily_watchlist_analysis

router = APIRouter(prefix="/api")
router.add_api_route("/runtime/bootstrap", runtime_bootstrap, methods=["GET"])
_trade_execution_lock = Lock()


# ---------- Pydantic Schemas ----------

class WatchlistCreate(BaseModel):
    symbol: str
    name: str = ""
    industry: str = ""
    group_name: str = "核心自选"
    notes: str = ""


class AnalyzeStockRequest(BaseModel):
    create_proposal: bool = True


class ScreenerRunRequest(BaseModel):
    preset_id: str | None = "value_quality"
    custom_filters: dict[str, Any] | None = None
    limit: int = 20
    use_ai_ranking: bool = True
    save_recommendations: bool = True
    top_n: int = 5


class BacktestRequest(BaseModel):
    symbol: str
    strategy_id: str = "dual_ma"
    start_date: str | None = None
    end_date: str | None = None
    days: int = 240
    initial_capital: float = 100_000.0
    params: dict[str, Any] = Field(default_factory=dict)
    run_ai_diagnosis: bool = True


class CreateProposalRequest(BaseModel):
    symbol: str
    name: str = ""
    side: str  # BUY | SELL
    price: float
    quantity: int = 100
    stop_loss_price: float | None = None
    take_profit_price: float | None = None
    rationale: str = "手动发起交易提案"
    source: str = "MANUAL"


class ConfirmProposalRequest(BaseModel):
    price: float | None = None
    quantity: int | None = None
    note: str | None = ""


class DirectTradeRequest(BaseModel):
    symbol: str
    name: str = ""
    side: Literal["BUY", "SELL"]
    price: float = Field(gt=0, allow_inf_nan=False)
    quantity: int = Field(gt=0)
    rationale: str = ""


class RejectProposalRequest(BaseModel):
    reason: str = "人工评估暂不执行"


class ResetAccountRequest(BaseModel):
    initial_capital: float = 500_000.0


class GuardianAccountCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    mode: AccountMode = "MANUAL_TRACK"
    broker_account_ref: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128),
    ] | None = None
    cash: Decimal | None = Field(default=None, max_digits=18, decimal_places=2)


class GuardianAccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    mode: AccountMode
    broker_account_ref: str | None
    source: str
    revision: int
    as_of: str | None
    coverage: str
    cash: str | None


class SettingsUpdateRequest(BaseModel):
    llm_provider: str | None = None
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_fast_model: str | None = None
    llm_reasoning_model: str | None = None
    primary_data_source: str | None = None
    tushare_token: str | None = None
    max_single_position_pct: float | None = None
    max_total_position_pct: float | None = None
    max_daily_drawdown_pct: float | None = None
    min_cash_reserve_pct: float | None = None
    block_st_stocks: bool | None = None
    webhook_url: str | None = None
    webhook_type: str | None = None
    monitor_enabled: bool | None = None
    briefing_enabled: bool | None = None
    qmt_enabled: bool | None = None
    qmt_gateway_url: str | None = None


class TestLlmRequest(BaseModel):
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_fast_model: str | None = None
    llm_reasoning_model: str | None = None


# ---------- Helper Serializers ----------

def _serialize_report(r: DailyAnalysisReport) -> dict[str, Any]:
    return {
        "id": r.id,
        "symbol": r.symbol,
        "name": r.name,
        "trade_date": r.trade_date,
        "latest_price": r.latest_price,
        "change_pct": r.change_pct,
        "rating": r.rating,
        "confidence": r.confidence,
        "score": r.score,
        "technical_summary": r.technical_summary,
        "fundamental_summary": r.fundamental_summary,
        "sentiment_summary": r.sentiment_summary,
        "bull_thesis": r.bull_thesis,
        "bear_thesis": r.bear_thesis,
        "final_verdict": r.final_verdict,
        "risk_warnings": r.risk_warnings,
        "suggested_action": r.suggested_action,
        "entry_price_low": r.entry_price_low,
        "entry_price_high": r.entry_price_high,
        "stop_loss_price": r.stop_loss_price,
        "take_profit_price": r.take_profit_price,
        "suggested_position_pct": r.suggested_position_pct,
        "model_used": r.model_used,
        "indicators": json.loads(r.indicators_json or "{}"),
        "created_at": r.created_at.isoformat() if r.created_at else "",
    }


def _serialize_proposal(p: TradeProposal) -> dict[str, Any]:
    return {
        "id": p.id,
        "symbol": p.symbol,
        "name": p.name,
        "side": p.side,
        "source": p.source,
        "suggested_price": p.suggested_price,
        "suggested_quantity": p.suggested_quantity,
        "stop_loss_price": p.stop_loss_price,
        "take_profit_price": p.take_profit_price,
        "confidence": p.confidence,
        "rationale": p.rationale,
        "risk_passed": p.risk_passed,
        "risk_level": p.risk_level,
        "risk_checks": json.loads(p.risk_checks_json or "[]"),
        "status": p.status,
        "human_note": p.human_note,
        "created_at": p.created_at.isoformat() if p.created_at else "",
        "resolved_at": p.resolved_at.isoformat() if p.resolved_at else None,
    }


def _build_account_summary(db: Session) -> dict[str, Any]:
    paper_broker.refresh_t1_availability(db)
    acc = db.get(AccountState, 1)
    if not acc:
        acc = AccountState(id=1)
        db.add(acc)
        db.commit()
        db.refresh(acc)

    positions = db.query(Position).filter(Position.quantity > 0).all()
    market_value = 0.0
    pos_list: list[dict[str, Any]] = []
    for p in positions:
        px = p.last_price or p.avg_cost
        mv = px * p.quantity
        cost_val = p.avg_cost * p.quantity
        unrealized = mv - cost_val
        unrealized_pct = (unrealized / cost_val * 100.0) if cost_val > 0 else 0.0
        market_value += mv
        pos_list.append(
            {
                "id": p.id,
                "symbol": p.symbol,
                "name": p.name,
                "quantity": p.quantity,
                "available_quantity": p.available_quantity,
                "avg_cost": round(p.avg_cost, 3),
                "last_price": round(px, 2),
                "market_value": round(mv, 2),
                "unrealized_pnl": round(unrealized, 2),
                "unrealized_pnl_pct": round(unrealized_pct, 2),
                "last_buy_date": p.last_buy_date,
            }
        )

    total_equity = acc.cash + market_value
    total_pnl = total_equity - acc.initial_capital
    total_pnl_pct = (total_pnl / acc.initial_capital * 100.0) if acc.initial_capital > 0 else 0.0
    position_ratio_pct = (market_value / total_equity * 100.0) if total_equity > 0 else 0.0

    return {
        "account_name": acc.account_name,
        "broker_mode": acc.broker_mode,
        "initial_capital": round(acc.initial_capital, 2),
        "cash": round(acc.cash, 2),
        "market_value": round(market_value, 2),
        "total_equity": round(total_equity, 2),
        "total_pnl": round(total_pnl, 2),
        "total_pnl_pct": round(total_pnl_pct, 2),
        "realized_pnl": round(acc.realized_pnl, 2),
        "position_ratio_pct": round(position_ratio_pct, 1),
        "positions": pos_list,
    }


# ---------- 1. Dashboard & Scheduler ----------

@router.get("/dashboard")
def get_dashboard(db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = get_runtime_settings(db)
    indices = market_data.get_major_indices()
    account = _build_account_summary(db)

    watchlist = db.query(WatchlistItem).order_by(WatchlistItem.id.asc()).all()
    watchlist_rows: list[dict[str, Any]] = []
    for item in watchlist:
        latest_report = (
            db.query(DailyAnalysisReport)
            .filter(DailyAnalysisReport.symbol == item.symbol)
            .order_by(desc(DailyAnalysisReport.id))
            .first()
        )
        spot = market_data.get_stock_info(item.symbol)
        watchlist_rows.append(
            {
                "symbol": item.symbol,
                "name": item.name or spot.get("name", item.symbol),
                "industry": item.industry,
                "group_name": item.group_name,
                "price": spot.get("price") or (latest_report.latest_price if latest_report else 0.0),
                "change_pct": spot.get("change_pct") if spot.get("price") else (latest_report.change_pct if latest_report else 0.0),
                "latest_report": _serialize_report(latest_report) if latest_report else None,
            }
        )

    pending_proposals = (
        db.query(TradeProposal)
        .filter(TradeProposal.status == "PENDING")
        .order_by(desc(TradeProposal.id))
        .limit(10)
        .all()
    )
    logs = db.query(SchedulerLog).order_by(desc(SchedulerLog.id)).limit(5).all()

    return {
        "market_session": get_market_session_status(),
        "llm_configured": bool((cfg.get("llm_api_key") or "").strip()),
        "llm_provider": cfg.get("llm_provider", "deepseek"),
        "llm_fast_model": cfg.get("llm_fast_model", "deepseek-chat"),
        "llm_reasoning_model": cfg.get("llm_reasoning_model", "deepseek-reasoner"),
        "indices": indices,
        "account": account,
        "watchlist": watchlist_rows,
        "pending_proposals": [_serialize_proposal(p) for p in pending_proposals],
        "scheduler_logs": [
            {
                "id": lg.id,
                "job_name": lg.job_name,
                "status": lg.status,
                "summary": lg.summary,
                "created_at": lg.created_at.isoformat() if lg.created_at else "",
            }
            for lg in logs
        ],
    }


@router.post("/scheduler/run-daily")
def trigger_daily_analysis(db: Session = Depends(get_db)) -> dict[str, Any]:
    return run_daily_watchlist_analysis(db)


# ---------- 2. Watchlist & Stock Lab ----------

@router.get("/stocks/search")
def search_stocks(q: str = Query(default=""), limit: int = Query(default=15, le=50)) -> dict[str, Any]:
    return {"items": market_data.search_stocks(q, limit=limit)}


@router.get("/stocks/lookup")
def quick_stock_lookup(q: str = Query(default="", max_length=64),
                      limit: int = Query(default=10, ge=1, le=20)) -> dict:
    return lookup_stocks(q, limit)


@router.get("/stocks/{symbol}/profile")
def quick_stock_profile(symbol: str) -> dict:
    profile = stock_profile(symbol)
    if profile is None:
        raise HTTPException(status_code=404, detail="暂未取得该证券的资料")
    return profile


@router.get("/watchlist")
def list_watchlist(db: Session = Depends(get_db)) -> dict[str, Any]:
    items = db.query(WatchlistItem).order_by(WatchlistItem.id.asc()).all()
    return {
        "items": [
            {
                "id": i.id,
                "symbol": i.symbol,
                "name": i.name,
                "industry": i.industry,
                "group_name": i.group_name,
                "notes": i.notes,
            }
            for i in items
        ]
    }


@router.post("/watchlist")
def add_watchlist(req: WatchlistCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    code = normalize_symbol(req.symbol)
    existing = db.query(WatchlistItem).filter(WatchlistItem.symbol == code).first()
    if existing:
        return {"id": existing.id, "symbol": existing.symbol, "name": existing.name}

    info = market_data.get_stock_info(code)
    item = WatchlistItem(
        symbol=code,
        name=req.name or info.get("name", code),
        industry=req.industry or info.get("industry", ""),
        group_name=req.group_name,
        notes=req.notes,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"id": item.id, "symbol": item.symbol, "name": item.name}


@router.delete("/watchlist/{symbol}")
def remove_watchlist(symbol: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    code = normalize_symbol(symbol)
    item = db.query(WatchlistItem).filter(WatchlistItem.symbol == code).first()
    if not item:
        raise HTTPException(status_code=404, detail="股票不在自选股中")
    db.delete(item)
    db.commit()
    return {"ok": True}


@router.get("/stocks/{symbol}/overview")
def get_stock_overview(symbol: str, days: int = 180, db: Session = Depends(get_db)) -> dict[str, Any]:
    code = normalize_symbol(symbol)
    spot = market_data.get_stock_info(code)
    df = market_data.get_daily_kline(code, days=days)
    if df.empty:
        raise HTTPException(status_code=404, detail=f"未获取到 {code} 的历史行情数据，请检查代码或网络")

    ind_df = compute_indicators(df)
    indicators = summarize_latest_indicators(df)
    news = market_data.get_stock_news(code, limit=8)

    reports = (
        db.query(DailyAnalysisReport)
        .filter(DailyAnalysisReport.symbol == code)
        .order_by(desc(DailyAnalysisReport.id))
        .limit(5)
        .all()
    )

    kline_records = [
        {
            "time": str(r["date"]),
            "open": round(float(r["open"]), 2),
            "high": round(float(r["high"]), 2),
            "low": round(float(r["low"]), 2),
            "close": round(float(r["close"]), 2),
            "volume": float(r["volume"]),
            "ma5": round(float(r["ma5"]), 2),
            "ma20": round(float(r["ma20"]), 2),
            "ma60": round(float(r["ma60"]), 2),
        }
        for _, r in ind_df.iterrows()
    ]

    in_watchlist = db.query(WatchlistItem).filter(WatchlistItem.symbol == code).first() is not None

    return {
        "symbol": code,
        "name": spot.get("name", code),
        "in_watchlist": in_watchlist,
        "spot": spot,
        "indicators": indicators,
        "kline": kline_records,
        "news": news,
        "reports": [_serialize_report(r) for r in reports],
    }


@router.post("/stocks/{symbol}/analyze")
def analyze_single_stock(
    symbol: str,
    req: AnalyzeStockRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    code = normalize_symbol(symbol)
    spot = market_data.get_stock_info(code)
    df = market_data.get_daily_kline(code, days=150)
    if df.empty:
        raise HTTPException(status_code=404, detail=f"无法获取 {code} 的日线数据")

    indicators = summarize_latest_indicators(df)
    news = market_data.get_stock_news(code, limit=6)
    name = spot.get("name", code)

    res = analyze_stock_with_agents(
        db=db,
        symbol=code,
        name=name,
        indicators=indicators,
        spot_info=spot,
        news=news,
    )

    report = DailyAnalysisReport(
        symbol=code,
        name=name,
        trade_date=indicators.get("trade_date", datetime.now().strftime("%Y-%m-%d")),
        latest_price=float(indicators.get("close", 0)),
        change_pct=float(indicators.get("pct_chg", 0)),
        rating=res["rating"],
        confidence=res["confidence"],
        score=res["score"],
        technical_summary=res["technical_summary"],
        fundamental_summary=res["fundamental_summary"],
        sentiment_summary=res["sentiment_summary"],
        bull_thesis=res["bull_thesis"],
        bear_thesis=res["bear_thesis"],
        final_verdict=res["final_verdict"],
        risk_warnings=res["risk_warnings"],
        suggested_action=res["suggested_action"],
        entry_price_low=res.get("entry_price_low"),
        entry_price_high=res.get("entry_price_high"),
        stop_loss_price=res.get("stop_loss_price"),
        take_profit_price=res.get("take_profit_price"),
        suggested_position_pct=res.get("suggested_position_pct", 0.0),
        model_used=res["model_used"],
        indicators_json=json.dumps(indicators, ensure_ascii=False),
    )
    db.add(report)
    db.commit()
    db.refresh(report)

    proposal_data = None
    if req.create_proposal and res["suggested_action"] in ("BUY", "SELL") and report.latest_price > 0:
        acc = db.get(AccountState, 1)
        base_cap = acc.initial_capital if acc else 500_000.0
        pos_pct = min(0.15, max(0.05, float(res.get("suggested_position_pct") or 0.08)))
        qty = max(100, int((base_cap * pos_pct) // (report.latest_price * 100)) * 100)
        risk = evaluate_trade_risk(
            db=db,
            symbol=code,
            name=name,
            side=res["suggested_action"],
            price=report.latest_price,
            quantity=qty,
            change_pct=report.change_pct,
        )
        prop = TradeProposal(
            symbol=code,
            name=name,
            side=res["suggested_action"],
            source="AI_AGENT",
            suggested_price=report.latest_price,
            suggested_quantity=qty,
            stop_loss_price=report.stop_loss_price,
            take_profit_price=report.take_profit_price,
            confidence=report.confidence,
            rationale=report.final_verdict,
            risk_passed=risk["risk_passed"],
            risk_level=risk["risk_level"],
            risk_checks_json=json.dumps(risk["checks"], ensure_ascii=False),
        )
        db.add(prop)
        db.commit()
        db.refresh(prop)
        proposal_data = _serialize_proposal(prop)

    return {"report": _serialize_report(report), "proposal": proposal_data}


# ---------- 3. Smart Screener & Recommendations ----------

@router.get("/screener/presets")
def list_screener_presets() -> dict[str, Any]:
    return {"presets": list(SCREENER_PRESETS.values())}


@router.post("/screener/run")
def run_screener(req: ScreenerRunRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    candidates = run_quantitative_screener(
        preset_id=req.preset_id,
        custom_filters=req.custom_filters,
        limit=req.limit,
    )
    preset_name = (
        SCREENER_PRESETS[req.preset_id]["name"]
        if req.preset_id and req.preset_id in SCREENER_PRESETS
        else "自定义条件选股"
    )
    ai_picks: list[dict[str, Any]] = []
    if req.use_ai_ranking and candidates:
        ai_picks = rank_screener_candidates_with_ai(
            db=db,
            candidates=candidates,
            strategy_tag=preset_name,
            top_n=req.top_n,
        )
        if req.save_recommendations:
            today = datetime.now().strftime("%Y-%m-%d")
            for pick in ai_picks:
                rec = RecommendationRecord(
                    symbol=pick["symbol"],
                    name=pick["name"],
                    strategy_tag=preset_name,
                    recommend_date=today,
                    recommend_price=float(pick["price"] or 0),
                    ai_score=int(pick["ai_score"]),
                    reason=pick["reason"],
                    risk_note=pick["risk_note"],
                    latest_price=float(pick["price"] or 0),
                    current_return_pct=0.0,
                )
                db.add(rec)
            db.commit()

    return {
        "preset_name": preset_name,
        "quant_candidates": candidates,
        "ai_picks": ai_picks,
    }


@router.get("/recommendations")
def list_recommendations(db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.query(RecommendationRecord).order_by(desc(RecommendationRecord.id)).limit(100).all()
    evaluated = [
        r.current_return_pct if r.current_return_pct is not None else r.return_t1
        for r in rows if r.return_t1 is not None
    ]
    wins = [ret for ret in evaluated if ret > 0]
    avg_ret = round(sum(evaluated) / len(evaluated), 2) if evaluated else 0.0
    win_rate = round(len(wins) / len(evaluated) * 100.0, 1) if evaluated else 0.0

    return {
        "stats": {
            "total_count": len(rows),
            "evaluated_after_t1": len(evaluated),
            "win_rate_pct": win_rate,
            "avg_return_pct": avg_ret,
        },
        "items": [
            {
                "id": r.id,
                "symbol": r.symbol,
                "name": r.name,
                "strategy_tag": r.strategy_tag,
                "recommend_date": r.recommend_date,
                "recommend_price": r.recommend_price,
                "latest_price": r.latest_price,
                "ai_score": r.ai_score,
                "reason": r.reason,
                "risk_note": r.risk_note,
                "return_t1": r.return_t1,
                "return_t5": r.return_t5,
                "return_t10": r.return_t10,
                "return_t20": r.return_t20,
                "current_return_pct": r.current_return_pct,
                "status": r.status,
            }
            for r in rows
        ],
    }


@router.post("/recommendations/refresh")
def refresh_recommendations(db: Session = Depends(get_db)) -> dict[str, Any]:
    count = refresh_recommendation_returns(db)
    return {"refreshed": count}


# ---------- 4. Strategy Lab & A-Share Backtester ----------

@router.get("/strategies/templates")
def list_strategy_templates() -> dict[str, Any]:
    return {"templates": STRATEGY_TEMPLATES}


@router.post("/strategies/backtest")
def execute_backtest(req: BacktestRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    code = normalize_symbol(req.symbol)
    spot = market_data.get_stock_info(code)
    name = spot.get("name", code)
    df = market_data.get_daily_kline(
        code, start_date=req.start_date, end_date=req.end_date, days=req.days
    )
    try:
        result = run_ashare_backtest(
            df=df,
            symbol=code,
            stock_name=name,
            strategy_id=req.strategy_id,
            params=req.params,
            initial_capital=req.initial_capital,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    diagnosis = diagnose_backtest_with_ai(db, result) if req.run_ai_diagnosis else ""
    tpl = next((t for t in STRATEGY_TEMPLATES if t["id"] == req.strategy_id), None)

    run = BacktestRun(
        strategy_id=req.strategy_id,
        strategy_name=tpl["name"] if tpl else req.strategy_id,
        symbol=code,
        stock_name=name,
        start_date=result["start_date"],
        end_date=result["end_date"],
        initial_capital=req.initial_capital,
        params_json=json.dumps(req.params, ensure_ascii=False),
        total_return_pct=result["total_return_pct"],
        annual_return_pct=result["annual_return_pct"],
        benchmark_return_pct=result["benchmark_return_pct"],
        max_drawdown_pct=result["max_drawdown_pct"],
        sharpe_ratio=result["sharpe_ratio"],
        win_rate_pct=result["win_rate_pct"],
        profit_loss_ratio=result["profit_loss_ratio"],
        total_trades=result["total_trades"],
        equity_curve_json=json.dumps(result["equity_curve"], ensure_ascii=False),
        trades_json=json.dumps(result["trades"], ensure_ascii=False),
        ai_diagnosis=diagnosis,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    return {
        "id": run.id,
        **result,
        "strategy_name": run.strategy_name,
        "params": req.params,
        "ai_diagnosis": diagnosis,
    }


def _backtest_run_summary(run: BacktestRun) -> dict[str, Any]:
    return {
        "strategy_id": run.strategy_id,
        "symbol": run.symbol,
        "stock_name": run.stock_name,
        "start_date": run.start_date,
        "end_date": run.end_date,
        "initial_capital": run.initial_capital,
        "total_return_pct": run.total_return_pct,
        "annual_return_pct": run.annual_return_pct,
        "benchmark_return_pct": run.benchmark_return_pct,
        "max_drawdown_pct": run.max_drawdown_pct,
        "sharpe_ratio": run.sharpe_ratio,
        "win_rate_pct": run.win_rate_pct,
        "profit_loss_ratio": run.profit_loss_ratio,
        "total_trades": run.total_trades,
        "trades": json.loads(run.trades_json or "[]"),
    }


@router.get("/strategies/runs")
def list_backtest_runs(db: Session = Depends(get_db)) -> dict[str, Any]:
    runs = db.query(BacktestRun).order_by(desc(BacktestRun.id)).limit(30).all()
    return {
        "items": [
            {
                "id": r.id,
                **_backtest_run_summary(r),
                "strategy_name": r.strategy_name,
                "params": json.loads(r.params_json or "{}"),
                "equity_curve": json.loads(r.equity_curve_json or "[]"),
                "ai_diagnosis": r.ai_diagnosis,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in runs
        ]
    }


@router.post("/strategies/runs/{run_id}/diagnose")
def diagnose_backtest_run(run_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    run = db.get(BacktestRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="回测记录不存在")
    diagnosis = diagnose_backtest_with_ai(db, _backtest_run_summary(run))
    run.ai_diagnosis = diagnosis
    db.commit()
    return {"id": run_id, "ai_diagnosis": diagnosis}


# ---------- 5. Trade Desk (Human-in-the-loop) ----------

@router.get("/trades/overview")
def get_trades_overview(db: Session = Depends(get_db)) -> dict[str, Any]:
    account = _build_account_summary(db)
    proposals = db.query(TradeProposal).order_by(desc(TradeProposal.id)).limit(50).all()
    orders = db.query(TradeOrder).order_by(desc(TradeOrder.id)).limit(50).all()
    return {
        "account": account,
        "proposals": [_serialize_proposal(p) for p in proposals],
        "orders": [
            {
                "id": o.id,
                "proposal_id": o.proposal_id,
                "symbol": o.symbol,
                "name": o.name,
                "side": o.side,
                "quantity": o.quantity,
                "fill_price": o.fill_price,
                "amount": o.amount,
                "commission": o.commission,
                "stamp_duty": o.stamp_duty,
                "broker_mode": o.broker_mode,
                "trade_date": o.trade_date,
                "note": o.note,
                "created_at": o.created_at.isoformat() if o.created_at else "",
            }
            for o in orders
        ],
    }


@router.post("/trades/direct")
def execute_direct_trade(req: DirectTradeRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    code = normalize_symbol(req.symbol)
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        raise HTTPException(status_code=400, detail="请输入有效的 A 股代码")
    spot = market_data.get_stock_info(code)
    name = spot.get("name")
    if not name or name == code:
        name = req.name or code
    with _trade_execution_lock:
        paper_broker.refresh_t1_availability(db)
        risk = evaluate_trade_risk(
            db, code, name, req.side, req.price, req.quantity, change_pct=spot.get("change_pct")
        )
        if not risk["risk_passed"]:
            return {"executed": False, "risk": risk}

        try:
            order = paper_broker.execute_order(
                db=db,
                symbol=code,
                name=name,
                side=req.side,
                quantity=req.quantity,
                price=req.price,
                note=req.rationale or "模拟盘手动下单",
            )
        except ValueError as exc:
            risk["risk_passed"] = False
            risk["risk_level"] = "BLOCK"
            risk["checks"].append({"rule": "成交校验", "status": "BLOCK", "detail": str(exc)})
            return {"executed": False, "risk": risk}

        return {"executed": True, "order_id": order.id, "risk": risk, "account": _build_account_summary(db)}


@router.post("/trades/proposals")
def create_trade_proposal(req: CreateProposalRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    code = normalize_symbol(req.symbol)
    spot = market_data.get_stock_info(code)
    name = req.name or spot.get("name", code)
    risk = evaluate_trade_risk(
        db=db,
        symbol=code,
        name=name,
        side=req.side.upper(),
        price=req.price,
        quantity=req.quantity,
        change_pct=spot.get("change_pct"),
    )
    prop = TradeProposal(
        symbol=code,
        name=name,
        side=req.side.upper(),
        source=req.source,
        suggested_price=req.price,
        suggested_quantity=req.quantity,
        stop_loss_price=req.stop_loss_price,
        take_profit_price=req.take_profit_price,
        confidence=75,
        rationale=req.rationale,
        risk_passed=risk["risk_passed"],
        risk_level=risk["risk_level"],
        risk_checks_json=json.dumps(risk["checks"], ensure_ascii=False),
    )
    db.add(prop)
    db.commit()
    db.refresh(prop)
    return _serialize_proposal(prop)


@router.post("/trades/proposals/{proposal_id}/confirm")
def confirm_trade_proposal(
    proposal_id: int,
    req: ConfirmProposalRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    with _trade_execution_lock:
        prop = db.get(TradeProposal, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="交易提案不存在")
        if prop.status != "PENDING":
            raise HTTPException(status_code=400, detail=f"该提案当前状态为 {prop.status}，无法重复执行")

        exec_price = float(req.price if req.price is not None else prop.suggested_price)
        exec_qty = int(req.quantity if req.quantity is not None else prop.suggested_quantity)
        if not math.isfinite(exec_price) or exec_price <= 0 or exec_qty <= 0:
            raise HTTPException(status_code=400, detail="成交价格和股数必须大于零")
        order_note = (req.note or "").strip() or prop.rationale or "人工确认执行"
        try:
            order = paper_broker.execute_order(
                db=db,
                symbol=prop.symbol,
                name=prop.name,
                side=prop.side,
                quantity=exec_qty,
                price=exec_price,
                proposal_id=prop.id,
                note=order_note,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        return {
            "ok": True,
            "order_id": order.id,
            "account": _build_account_summary(db),
        }


@router.post("/trades/proposals/{proposal_id}/reject")
def reject_trade_proposal(
    proposal_id: int,
    req: RejectProposalRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    with _trade_execution_lock:
        prop = db.get(TradeProposal, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="交易提案不存在")
        if prop.status not in ("PENDING", "REJECTED"):
            raise HTTPException(status_code=400, detail=f"该提案当前状态为 {prop.status}，无法忽略")
        if prop.status == "PENDING":
            prop.status = "REJECTED"
            prop.human_note = req.reason
            prop.resolved_at = datetime.now()
            db.commit()
    return {"ok": True}


@router.post("/trades/account/reset")
def reset_account(req: ResetAccountRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    with _trade_execution_lock:
        # The paper ledger is independent of proposals and Guardian accounts.
        db.query(Position).delete()
        db.query(TradeOrder).delete()
        acc = db.get(AccountState, 1)
        if acc:
            acc.initial_capital = req.initial_capital
            acc.cash = req.initial_capital
            acc.realized_pnl = 0.0
        else:
            db.add(AccountState(id=1, initial_capital=req.initial_capital, cash=req.initial_capital))
        db.commit()
        return {"ok": True, "account": _build_account_summary(db)}


@router.get("/guardian/accounts", response_model=list[GuardianAccountResponse])
def list_guardian_accounts_api(db: Session = Depends(get_db)) -> list[GuardianAccount]:
    return list_guardian_accounts(db)


@router.post("/guardian/accounts", status_code=201, response_model=GuardianAccountResponse)
def create_guardian_account_api(req: GuardianAccountCreate, db: Session = Depends(get_db)) -> GuardianAccount:
    try:
        account = create_guardian_account(db, **req.model_dump())
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="账户名称或券商账户标识已存在") from exc
    return account


# ---------- 6. Settings & DeepSeek Test ----------

@router.get("/settings")
def get_settings_api(db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = get_runtime_settings(db)
    return {
        **cfg,
        "llm_api_key_masked": mask_secret(cfg.get("llm_api_key", "")),
        "llm_configured": bool((cfg.get("llm_api_key") or "").strip()),
        "tushare_token_masked": mask_secret(cfg.get("tushare_token", "")),
        "llm_api_key": mask_secret(cfg.get("llm_api_key", "")),
        "tushare_token": mask_secret(cfg.get("tushare_token", "")),
    }


@router.put("/settings")
def update_settings_api(req: SettingsUpdateRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    payload = {k: v for k, v in req.model_dump().items() if v is not None}
    cfg = update_runtime_settings(db, payload)
    return {
        "ok": True,
        "llm_configured": bool((cfg.get("llm_api_key") or "").strip()),
        "llm_fast_model": cfg.get("llm_fast_model"),
        "llm_reasoning_model": cfg.get("llm_reasoning_model"),
    }


@router.post("/settings/test-llm")
def test_llm_connection(req: TestLlmRequest | None = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = get_runtime_settings(db)
    if req is not None:
        overrides = req.model_dump(exclude_none=True)
        if overrides.get("llm_api_key", "").startswith("***"):
            overrides.pop("llm_api_key")
        cfg.update(overrides)
    client = _build_client(cfg)
    if not client:
        raise HTTPException(status_code=400, detail="尚未配置 DeepSeek API Key")
    try:
        reply = _chat(
            client,
            cfg["llm_fast_model"] or "deepseek-chat",
            "你是连通性测试助手。",
            "请简短回复：DeepSeek 连接正常。",
        )
        return {"ok": True, "model": cfg["llm_fast_model"], "reply": reply[:120]}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"连接失败：{str(exc)}")


@router.get("/settings/models")
def list_available_llm_models(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Fetch live available models from the configured OpenAI-compatible provider (e.g. DeepSeek /v1/models)."""
    cfg = get_runtime_settings(db)
    fallback_models = ["deepseek-chat", "deepseek-reasoner"]
    client = _build_client(cfg)
    if not client:
        return {"source": "default", "models": fallback_models}

    try:
        resp = client.models.list()
        model_ids = sorted({m.id for m in (resp.data or []) if getattr(m, "id", None)})
        if model_ids:
            return {"source": "live", "models": model_ids}
    except Exception:
        pass
    return {"source": "default", "models": fallback_models}
