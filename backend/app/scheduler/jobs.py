from __future__ import annotations

import json
import logging
from datetime import datetime
import httpx
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import Session

from app.agents.deepseek_engine import analyze_stock_with_agents
from app.core.database import SessionLocal
from app.core.settings_store import get_runtime_settings
from app.data.market_data import market_data
from app.models.entities import (
    DailyAnalysisReport,
    SchedulerLog,
    TradeProposal,
    WatchlistItem,
)
from app.quant.indicators import summarize_latest_indicators
from app.quant.risk import evaluate_trade_risk
from app.quant.screener import refresh_recommendation_returns

logger = logging.getLogger(__name__)

scheduler = BackgroundScheduler(timezone="Asia/Shanghai")


def send_webhook_notification(db: Session, title: str, content: str) -> bool:
    cfg = get_runtime_settings(db)
    url = (cfg.get("webhook_url") or "").strip()
    if not url:
        return False
    wtype = cfg.get("webhook_type", "feishu")
    try:
        if wtype == "feishu":
            payload = {
                "msg_type": "text",
                "content": {"text": f"【MakeMoney】{title}\n{content}"},
            }
        elif wtype == "wecom":
            payload = {
                "msgtype": "markdown",
                "markdown": {"content": f"### {title}\n{content}"},
            }
        else:
            payload = {"title": title, "content": content}
        httpx.post(url, json=payload, timeout=10.0)
        return True
    except Exception as exc:
        logger.warning("Webhook push failed: %s", exc)
        return False


def run_daily_watchlist_analysis(db: Session) -> dict:
    """Analyze all watchlist stocks, create reports & actionable trade proposals."""
    items = db.query(WatchlistItem).all()
    today = datetime.now().strftime("%Y-%m-%d")
    analyzed = 0
    proposals_created = 0
    lines: list[str] = []

    for item in items:
        try:
            df = market_data.get_daily_kline(item.symbol, days=120)
            if df.empty:
                continue
            indicators = summarize_latest_indicators(df)
            spot = market_data.get_stock_info(item.symbol)
            news = market_data.get_stock_news(item.symbol, limit=5)

            res = analyze_stock_with_agents(
                db=db,
                symbol=item.symbol,
                name=item.name or spot.get("name", item.symbol),
                indicators=indicators,
                spot_info=spot,
                news=news,
            )

            report = DailyAnalysisReport(
                symbol=item.symbol,
                name=item.name or spot.get("name", item.symbol),
                trade_date=indicators.get("trade_date", today),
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
            analyzed += 1
            lines.append(
                f"- {report.name}({report.symbol}): ¥{report.latest_price:.2f} ({report.change_pct:+.2f}%) | {report.rating} ({report.score}分)"
            )

            # Auto-create pending human-confirmation trade proposal if BUY/SELL
            if res["suggested_action"] in ("BUY", "SELL") and report.latest_price > 0:
                qty = 100
                if res["suggested_action"] == "BUY" and res.get("suggested_position_pct", 0) > 0:
                    target_val = 500_000.0 * min(0.15, float(res["suggested_position_pct"]))
                    qty = max(100, int(target_val // (report.latest_price * 100)) * 100)
                risk = evaluate_trade_risk(
                    db=db,
                    symbol=item.symbol,
                    name=report.name,
                    side=res["suggested_action"],
                    price=report.latest_price,
                    quantity=qty,
                    change_pct=report.change_pct,
                )
                proposal = TradeProposal(
                    symbol=item.symbol,
                    name=report.name,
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
                db.add(proposal)
                proposals_created += 1

        except Exception as exc:
            logger.error("Daily analysis failed for %s: %s", item.symbol, exc)

    refreshed = refresh_recommendation_returns(db)
    summary = f"完成 {analyzed} 只自选股分析，生成 {proposals_created} 条待确认交易信号，刷新 {refreshed} 条荐股收益追踪。"
    db.add(SchedulerLog(job_name="daily_post_market_analysis", status="SUCCESS", summary=summary))
    db.commit()

    if lines:
        send_webhook_notification(db, f"每日盘后复盘 ({today})", summary + "\n" + "\n".join(lines))

    return {
        "analyzed": analyzed,
        "proposals_created": proposals_created,
        "recommendations_refreshed": refreshed,
        "summary": summary,
    }


def _scheduled_job_wrapper() -> None:
    db = SessionLocal()
    try:
        run_daily_watchlist_analysis(db)
    finally:
        db.close()


def start_scheduler() -> None:
    if not scheduler.running:
        # China A-share post-market analysis at 15:35 Mon-Fri
        scheduler.add_job(
            _scheduled_job_wrapper,
            trigger="cron",
            day_of_week="mon-fri",
            hour=15,
            minute=35,
            id="daily_post_market_analysis",
            replace_existing=True,
        )
        scheduler.start()
        logger.info("APScheduler started (Mon-Fri 15:35 Asia/Shanghai).")
