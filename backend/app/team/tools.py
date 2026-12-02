from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.deepseek_engine import NEWS_COVERAGE_GAP, rank_screener_candidates_with_ai
from app.api.monitor_routes import MonitorRuleCreate, create_monitor_rule
from app.api.routes import _serialize_proposal
from app.data.market_data import market_data, normalize_symbol
from app.execution.broker import paper_broker
from app.models.entities import (
    AccountState,
    BacktestRun,
    Position,
    RecommendationRecord,
    TradeProposal,
    WatchlistItem,
)
from app.portfolio.context import build_guardian_context
from app.quant.backtester import STRATEGY_TEMPLATES, run_ashare_backtest
from app.quant.indicators import summarize_latest_indicators
from app.quant.risk import evaluate_trade_risk
from app.quant.screener import SCREENER_PRESETS, run_quantitative_screener


def _resolve_symbol(query: str) -> str:
    query = query.strip()
    if not query:
        raise ValueError("请提供股票代码或名称")
    code = normalize_symbol(query)
    if len(code) == 6 and code.isascii() and code.isdigit():
        return code

    matches = market_data.search_stocks(query)
    exact = next((item for item in matches if item.get("name") == query), None)
    if exact or len(matches) == 1:
        return normalize_symbol((exact or matches[0])["symbol"])
    if matches:
        raise ValueError(f"股票名称「{query}」对应多个标的，请提供股票代码")
    raise ValueError(f"未找到股票「{query}」")


def _json_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _result(
    summary: str,
    data: dict[str, Any],
    artifact_type: str = "",
    title: str = "",
    ref_id: str = "",
) -> dict[str, Any]:
    data = _json_value(data)
    card = artifact = None
    if artifact_type:
        card = {"type": artifact_type, "title": title, "data": data}
        artifact = {"artifact_type": artifact_type, "title": title, "ref_id": ref_id, "payload": data}
    return {"summary": summary, "data": data, "card": card, "artifact": artifact}


def tool_get_stock_snapshot(db: Session, query_or_symbol: str) -> dict[str, Any]:
    code = _resolve_symbol(query_or_symbol)
    quote = market_data.get_stock_info(code)
    indicators = summarize_latest_indicators(market_data.get_daily_kline(code, days=120))
    news = market_data.get_stock_news(code, limit=5)
    name = quote.get("name") or code
    title = f"{name}({code})"
    data = _json_value({
        "symbol": code,
        "name": name,
        **{key: quote.get(key) for key in ("price", "change_pct", "pe_ttm", "pb", "turnover_rate")},
        **{key: indicators.get(key) for key in ("trend", "macd_signal", "rsi14", "support_20d", "resistance_20d")},
        "news_titles": [item["title"] for item in news if item.get("title")],
    })
    price = data["price"]
    change_pct = data["change_pct"]
    quote_text = f"现价 {price:.2f} 元" if price and price > 0 else "暂无有效报价"
    if price and price > 0 and change_pct is not None:
        quote_text += f"，涨跌幅 {change_pct:+.2f}%"
    summary = f"{title} {quote_text}。技术趋势：{data['trend'] or '暂无指标'}。"
    metrics = []
    if data["macd_signal"]:
        metrics.append(f"MACD {data['macd_signal']}")
    if data["rsi14"] is not None:
        metrics.append(f"RSI(14) {data['rsi14']:.1f}")
    if data["support_20d"] is not None and data["resistance_20d"] is not None:
        metrics.append(f"20 日支撑 {data['support_20d']:.2f} 元、阻力 {data['resistance_20d']:.2f} 元")
    if metrics:
        summary += "，".join(metrics) + "。"
    if not data["news_titles"]:
        summary += NEWS_COVERAGE_GAP
    return _result(summary, data, "stock_snapshot", title, code)


def tool_get_market_radar(db: Session) -> dict[str, Any]:
    radar = market_data.get_market_radar()
    if not (radar["advancing"] or radar["declining"] or radar["flat"]):
        return _result("暂未取得个股涨跌和板块行情。", radar, "market_radar", "A 股市场情绪与板块雷达")
    summary = f"市场情绪 {radar['sentiment_score']}/100（{radar['sentiment_label']}）。"
    if radar["source"] == "tencent_core_fallback":
        summary = "腾讯核心样本：" + summary
    summary += (
        f"上涨 {radar['advancing']} 只，下跌 {radar['declining']} 只，平盘 {radar['flat']} 只，"
        f"涨停 {radar['limit_up']} 只，跌停 {radar['limit_down']} 只。"
    )
    for key, label in (("top_sectors", "领涨板块"), ("bottom_sectors", "领跌板块")):
        sectors = "、".join(
            f"{sector['name']} {sector['change_pct']:+.2f}%（领跑 {sector['leader']}）"
            for sector in radar[key][:3]
        )
        if sectors:
            summary += f"{label}：{sectors}。"
    return _result(summary, radar, "market_radar", "A 股市场情绪与板块雷达")


def tool_manage_watchlist(db: Session, action: str = "list", symbol: str = "") -> dict[str, Any]:
    if action == "list":
        items = [
            {
                **market_data.get_stock_info(item.symbol),
                "id": item.id,
                "symbol": item.symbol,
                "name": item.name,
                "industry": item.industry,
                "group_name": item.group_name,
                "notes": item.notes,
            }
            for item in db.query(WatchlistItem).order_by(WatchlistItem.id).all()
        ]
        lines = [f"自选股共 {len(items)} 只。"]
        for item in items[:8]:
            try:
                indicators = summarize_latest_indicators(market_data.get_daily_kline(item["symbol"], days=60))
            except Exception:
                indicators = {}
            item.update(_json_value({
                key: indicators.get(key) for key in ("trend", "rsi14", "support_20d", "resistance_20d")
            }))
        for item in items:
            price = _json_value(item.get("price"))
            change_pct = _json_value(item.get("change_pct"))
            quote_text = f"现价 {price:.2f} 元" if price and price > 0 else "暂无有效报价"
            if price and price > 0 and change_pct is not None:
                quote_text += f"，涨跌幅 {change_pct:+.2f}%"
            details = [quote_text]
            if "trend" in item:
                details.append(f"技术趋势：{item['trend'] or '暂无指标'}")
            if item.get("rsi14") is not None:
                details.append(f"RSI(14) {item['rsi14']:.1f}")
            if item.get("support_20d") is not None and item.get("resistance_20d") is not None:
                details.append(f"20 日支撑 {item['support_20d']:.2f} 元、阻力 {item['resistance_20d']:.2f} 元")
            lines.append(f"{item['symbol']} {item['name']}，{'，'.join(details)}。")
        return _result("\n".join(lines), {"action": action, "items": items})
    if action not in {"add", "remove"}:
        raise ValueError("自选股操作须为 list、add 或 remove")

    code = _resolve_symbol(symbol)
    query = db.query(WatchlistItem).filter_by(symbol=code)
    item = query.first()
    if action == "remove":
        if item is not None:
            db.delete(item)
            db.commit()
        summary = f"{code} 已从自选股移除。" if item is not None else f"{code} 当前不在自选股中。"
        return _result(summary, {"action": action, "symbol": code, "removed": item is not None})

    if item is None:
        quote = market_data.get_stock_info(code)
        item = WatchlistItem(symbol=code, name=quote.get("name") or code, industry=quote.get("industry") or "")
        db.add(item)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            item = query.first()
            if item is None:
                raise
    return _result(
        f"{item.name}({code}) 已在自选股中。",
        {"action": action, "id": item.id, "symbol": code, "name": item.name},
    )


def tool_screen_stocks(db: Session, preset_id: str = "value_quality", top_n: int = 5) -> dict[str, Any]:
    if preset_id not in SCREENER_PRESETS or top_n < 1:
        raise ValueError("请选择有效的选股预设和正数的推荐数量")
    preset_name = SCREENER_PRESETS[preset_id]["name"]
    candidates = run_quantitative_screener(preset_id=preset_id, limit=20)
    picks = _json_value(rank_screener_candidates_with_ai(db, candidates, strategy_tag=preset_name, top_n=top_n))
    today = datetime.now().strftime("%Y-%m-%d")
    for pick in picks:
        price = float(pick["price"] or 0)
        db.add(RecommendationRecord(
            symbol=pick["symbol"],
            name=pick["name"],
            strategy_tag=preset_name,
            recommend_date=today,
            recommend_price=price,
            ai_score=int(pick["ai_score"]),
            reason=pick["reason"],
            risk_note=pick["risk_note"],
            latest_price=price,
            current_return_pct=0.0,
        ))
    if picks:
        db.commit()
    data = {"preset_id": preset_id, "preset_name": preset_name, "picks": picks}
    names = "、".join(f"{pick['name']}({pick['symbol']})" for pick in picks[:5])
    summary = f"{preset_name}初筛 {len(candidates)} 只，精选 {len(picks)} 只。"
    if names:
        summary += f"入选标的（最多列出 5 只）：{names}。"
    return _result(summary, data, "screener_result", preset_name, preset_id)


def tool_run_backtest(
    db: Session,
    symbol: str,
    strategy_id: str = "dual_ma",
    days: int = 180,
    stop_loss_pct: float | None = None,
    initial_capital: float = 200_000.0,
) -> dict[str, Any]:
    template = next((item for item in STRATEGY_TEMPLATES if item["id"] == strategy_id), None)
    if template is None:
        raise ValueError(f"未知回测策略：{strategy_id}")
    if (days < 1 or not math.isfinite(initial_capital) or initial_capital <= 0
            or (stop_loss_pct is not None and not 0 <= stop_loss_pct <= 1)):
        raise ValueError("请提供有效的回测天数、初始资金和止损比例")
    code = _resolve_symbol(symbol)
    name = market_data.get_stock_info(code).get("name") or code
    df = market_data.get_daily_kline(code, days=days)
    params = dict(template["default_params"])
    if stop_loss_pct is not None:
        params["stop_loss_pct"] = stop_loss_pct
    result = run_ashare_backtest(
        df=df, symbol=code, stock_name=name, strategy_id=strategy_id, params=params, initial_capital=initial_capital,
    )
    metrics = {key: result[key] for key in (
        "start_date", "end_date", "total_return_pct", "annual_return_pct", "benchmark_return_pct",
        "max_drawdown_pct", "sharpe_ratio", "win_rate_pct", "total_trades",
    )}
    run = BacktestRun(
        symbol=code,
        stock_name=name,
        strategy_id=strategy_id,
        strategy_name=template["name"],
        initial_capital=initial_capital,
        params_json=json.dumps(params, ensure_ascii=False),
        profit_loss_ratio=result["profit_loss_ratio"],
        equity_curve_json=json.dumps(result["equity_curve"], ensure_ascii=False),
        trades_json=json.dumps(result["trades"], ensure_ascii=False),
        **metrics,
    )
    db.add(run)
    db.commit()
    data = {
        "run_id": run.id,
        "symbol": code,
        "stock_name": name,
        "strategy_id": strategy_id,
        "strategy_name": run.strategy_name,
        **metrics,
    }
    title = f"{name} · {run.strategy_name}"
    summary = (
        f"{title}，总收益 {metrics['total_return_pct']:+.2f}%，"
        f"同期基准 {metrics['benchmark_return_pct']:+.2f}%，"
        f"最大回撤 {metrics['max_drawdown_pct']:.2f}%，交易 {metrics['total_trades']} 笔。"
    )
    return _result(summary, data, "backtest_run", title, str(run.id))


def tool_get_portfolio_status(
    db: Session, *, account_id: int | None = None, symbol: str | None = None, paper: bool = False,
) -> dict[str, Any]:
    if not paper or account_id is not None:
        context = build_guardian_context(db, account_id, symbol=symbol)
        guardian = context["account"]
        if guardian is not None:
            holdings = context["holdings"]
            lines = [f"守护账户 {guardian['name']}，当前范围内有 {len(holdings)} 条持仓记录。"]
            for holding in holdings:
                quantity = "未知" if holding["quantity"] is None else f"{holding['quantity']} 股"
                lines.append(f"{holding['symbol']} {holding['name']}，持仓 {quantity}。")
                for risk in holding["risk"]:
                    lines.append(f"{risk['domain']} [{risk['status']}] {risk['verdict']}")
            return _result("\n".join(lines), context)
        if account_id is not None:
            raise ValueError("未找到指定的守护账户")

    account = db.get(AccountState, 1)
    cash = account.cash if account else 500_000.0
    initial_capital = account.initial_capital if account else cash
    today = datetime.now().strftime("%Y-%m-%d")
    positions = []
    market_value = 0.0
    for position in db.query(Position).filter(Position.quantity > 0).order_by(Position.id).all():
        last_price = position.last_price or position.avg_cost
        value = last_price * position.quantity
        cost = position.avg_cost * position.quantity
        market_value += value
        positions.append({
            "id": position.id,
            "symbol": position.symbol,
            "name": position.name,
            "quantity": position.quantity,
            "available_quantity": (
                position.quantity if position.last_buy_date and position.last_buy_date < today
                else position.available_quantity
            ),
            "avg_cost": round(position.avg_cost, 3),
            "last_price": round(last_price, 2),
            "market_value": round(value, 2),
            "unrealized_pnl": round(value - cost, 2),
            "unrealized_pnl_pct": round((value / cost - 1) * 100, 2) if cost > 0 else 0.0,
            "last_buy_date": position.last_buy_date,
        })

    equity = cash + market_value
    total_pnl = equity - initial_capital
    pending_count = db.query(TradeProposal).filter_by(status="PENDING").count()
    broker_mode = account.broker_mode if account else "PAPER_MANUAL"
    data = {
        "account_name": account.account_name if account else "A股模拟与半自动账本",
        "broker_mode": "人工确认模拟账本" if broker_mode == "PAPER_MANUAL" else broker_mode,
        "initial_capital": round(initial_capital, 2),
        "cash": round(cash, 2),
        "market_value": round(market_value, 2),
        "total_equity": round(equity, 2),
        "total_pnl": round(total_pnl, 2),
        "total_pnl_pct": round(total_pnl / initial_capital * 100, 2) if initial_capital > 0 else 0.0,
        "realized_pnl": round(account.realized_pnl, 2) if account else 0.0,
        "position_ratio_pct": round(market_value / equity * 100, 1) if equity > 0 else 0.0,
        "positions": positions,
        "pending_proposals_count": pending_count,
    }
    lines = [f"账户权益 {equity:,.2f} 元，现金 {cash:,.2f} 元，持仓 {len(positions)} 只，待处理提案 {pending_count} 条。"]
    for position in positions:
        lines.append(
            f"{position['symbol']} {position['name']}，持仓 {position['quantity']} 股，"
            f"T+1 可卖 {position['available_quantity']} 股，均价 {position['avg_cost']:.3f} 元，"
            f"浮盈亏 {position['unrealized_pnl']:+.2f} 元（{position['unrealized_pnl_pct']:+.2f}%）。"
        )
    return _result("\n".join(lines), data)


def tool_propose_trade(
    db: Session,
    symbol: str,
    side: str,
    price: float | None = None,
    quantity: int = 100,
    rationale: str = "",
) -> dict[str, Any]:
    side = side.strip().upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("交易方向须为 BUY 或 SELL")
    if type(quantity) is not int or quantity <= 0:
        raise ValueError("交易数量须为正整数")
    if side == "BUY":
        quantity = max(100, quantity // 100 * 100)
    if db.get(AccountState, 1) is None:
        raise ValueError("账户尚未初始化，无法评估交易风险")

    code = _resolve_symbol(symbol)
    quote = market_data.get_stock_info(code)
    name = (quote.get("name") or "").strip()
    if not name or name == code:
        raise ValueError(f"无法核验 {code} 的股票名称，暂不能评估交易风险")
    if price is None or price == 0:
        price = quote.get("price")
    if price is None or not math.isfinite(price) or price <= 0:
        raise ValueError("缺少有效的提案价格")

    if side == "SELL":
        paper_broker.refresh_t1_availability(db)
    risk = evaluate_trade_risk(db, code, name, side, price, quantity, change_pct=_json_value(quote.get("change_pct")))
    proposal = TradeProposal(
        symbol=code,
        name=name,
        side=side,
        source="AI_AGENT",
        suggested_price=price,
        suggested_quantity=quantity,
        rationale=rationale,
        risk_passed=risk["risk_passed"],
        risk_level=risk["risk_level"],
        risk_checks_json=json.dumps(risk["checks"], ensure_ascii=False),
        status="PENDING",
    )
    db.add(proposal)
    db.commit()
    data = _serialize_proposal(proposal)
    side_label = "买入" if side == "BUY" else "卖出"
    title = f"{name}({code}) · {side_label}提案"
    summary = f"{title}，{quantity} 股 × {price:.2f} 元，风控 {proposal.risk_level}，等待人工处理。"
    if proposal.risk_level != "PASS":
        risk_notes = [item["detail"] for item in risk["checks"] if item["status"] == proposal.risk_level]
        if risk_notes:
            summary += "；".join(risk_notes) + "。"
    return _result(summary, data, "trade_proposal", title, str(proposal.id))


def tool_create_monitor_rule(
    db: Session,
    symbol: str,
    rule_type: str,
    threshold: float,
    action_side: str = "BUY",
    quantity: int = 100,
    execution_mode: str = "NOTIFY_ONLY",
    note: str = "",
) -> dict[str, Any]:
    rule = create_monitor_rule(db, MonitorRuleCreate(
        symbol=symbol, rule_type=rule_type, threshold=threshold, action_side=action_side,
        quantity=quantity, execution_mode=execution_mode, note=note,
    ))
    title = f"{rule['name']}({rule['symbol']}) · 盘中条件单"
    if action_side == "ALERT":
        mode = "触发后发送提醒"
    elif execution_mode == "PAPER_AUTO":
        mode = "触发后通过硬风控才会模拟执行"
    else:
        mode = "触发后生成待确认提案并发送提醒"
    return _result(f"{title}已创建，{mode}。", rule, "monitor_rule", title, str(rule["id"]))


TOOL_REGISTRY = {
    "get_stock_snapshot": tool_get_stock_snapshot,
    "get_market_radar": tool_get_market_radar,
    "manage_watchlist": tool_manage_watchlist,
    "screen_stocks": tool_screen_stocks,
    "run_backtest": tool_run_backtest,
    "get_portfolio_status": tool_get_portfolio_status,
    "propose_trade": tool_propose_trade,
    "create_monitor_rule": tool_create_monitor_rule,
}
