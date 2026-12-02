from __future__ import annotations

import json
import logging
import re
from typing import Any, TypedDict

from langgraph.graph import StateGraph, END
from openai import OpenAI
from sqlalchemy.orm import Session

from app.core.settings_store import get_runtime_settings

logger = logging.getLogger(__name__)


class ResearchState(TypedDict, total=False):
    symbol: str
    name: str
    indicators: dict[str, Any]
    spot_info: dict[str, Any]
    news: list[dict[str, Any]]
    technical_summary: str
    fundamental_summary: str
    sentiment_summary: str
    bull_thesis: str
    bear_thesis: str
    final_json: dict[str, Any]
    model_used: str


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    # Try fenced json block first
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    # Try raw braces
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except Exception:
            pass
    return {}


def _to_clean_text(val: Any, default: str = "") -> str:
    if isinstance(val, list):
        items = [item.strip() for item in val if isinstance(item, str) and item.strip()]
        return "\n".join(
            item if re.match(r"^\d+[.)、．）]", item) else f"{index}. {item}"
            for index, item in enumerate(items, start=1)
        ) or default
    return (val.strip() or default) if isinstance(val, str) else default


def _build_client(cfg: dict[str, Any]) -> OpenAI | None:
    api_key = (cfg.get("llm_api_key") or "").strip()
    if not api_key:
        return None
    base_url = (cfg.get("llm_base_url") or "https://api.deepseek.com/v1").strip()
    return OpenAI(api_key=api_key, base_url=base_url, timeout=90.0)


def _chat(client: OpenAI, model: str, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    # deepseek-reasoner ignores/rejects temperature in some versions
    if "reasoner" not in model.lower():
        kwargs["temperature"] = temperature
    resp = client.chat.completions.create(**kwargs)
    return (resp.choices[0].message.content or "").strip()


def _deterministic_rule_analysis(
    symbol: str,
    name: str,
    indicators: dict[str, Any],
    spot_info: dict[str, Any],
    news: list[dict[str, Any]],
) -> dict[str, Any]:
    """Fallback deterministic analysis when DeepSeek API Key is not yet configured."""
    close = float(indicators.get("close") or spot_info.get("price") or 0)
    trend = indicators.get("trend", "区间整理")
    macd_sig = indicators.get("macd_signal", "中性")
    rsi = float(indicators.get("rsi14") or 50)
    pe = spot_info.get("pe_ttm")
    pb = spot_info.get("pb")
    support = float(indicators.get("support_20d") or round(close * 0.93, 2))
    resistance = float(indicators.get("resistance_20d") or round(close * 1.12, 2))
    vol_ratio = float(indicators.get("vol_ratio5") or 1.0)

    score = 55
    if trend in ("强势多头排列", "震荡偏多"):
        score += 14
    elif trend in ("空头下跌趋势", "弱势震荡"):
        score -= 14
    if macd_sig in ("金叉", "多头区间"):
        score += 8
    elif macd_sig in ("死叉", "空头区间"):
        score -= 8
    if rsi < 35:
        score += 6
    elif rsi > 75:
        score -= 10
    if pe is not None and 5 <= pe <= 28:
        score += 7

    score = max(15, min(92, score))
    if score >= 75:
        rating, action, pos_pct = "BUY", "BUY", 0.12
    elif score >= 62:
        rating, action, pos_pct = "BUY", "BUY", 0.08
    elif score >= 45:
        rating, action, pos_pct = "HOLD", "HOLD", 0.0
    else:
        rating, action, pos_pct = "REDUCE", "SELL", 0.0

    news_titles = "；".join([n["title"] for n in news[:3]]) if news else "近期暂无显著异常公告或突发舆情"

    return {
        "technical_summary": (
            f"当前收盘价 ¥{close:.2f}，均线结构呈「{trend}」，MACD 处于「{macd_sig}」，"
            f"RSI(14)={rsi:.1f}，5日量比 {vol_ratio:.2f}。近20日支撑位 ¥{support:.2f}，压力位 ¥{resistance:.2f}。"
        ),
        "fundamental_summary": (
            f"动态市盈率 PE={pe if pe is not None else '暂无'}，市净率 PB={pb if pb is not None else '暂无'}，"
            f"换手率 {indicators.get('turnover', 0)}%。建议结合季报营收增速与现金流质量进一步核验。"
        ),
        "sentiment_summary": f"近期资讯焦点：{news_titles}。",
        "bull_thesis": (
            f"1) 技术面处于{trend}，MACD 为{macd_sig}；"
            f"2) 距20日支撑 ¥{support:.2f} 具备明确防守参考；"
            f"3) 若量能延续（量比 {vol_ratio:.2f}）有望向压力位 ¥{resistance:.2f} 推进。"
        ),
        "bear_thesis": (
            f"1) 若大盘情绪走弱或跌破支撑位 ¥{support:.2f}，短线趋势将被破坏；"
            f"2) 当前 RSI={rsi:.1f}，需警惕高位震荡或量能不济导致的假突破；"
            f"3) 未接入 DeepSeek API Key 时仅基于量化指标生成预览，尚未完成深度财报与舆情语义推理。"
        ),
        "final_verdict": (
            f"【量化规则引擎预览】综合评分 {score}/100，建议「{rating}」。"
            f"请在左侧「系统设置」中填入 DeepSeek API Key，即可解锁多智能体（基本面/技术面/舆情 + 多空辩论 + 投资组合经理）深度投研报告。"
        ),
        "risk_warnings": "A股实行 T+1 交易制度，单票建议严格遵守止损纪律；当前为规则引擎预览模式。",
        "rating": rating,
        "confidence": 65,
        "score": score,
        "suggested_action": action,
        "entry_price_low": round(close * 0.985, 2) if close > 0 else None,
        "entry_price_high": round(close * 1.015, 2) if close > 0 else None,
        "stop_loss_price": round(min(support * 0.98, close * 0.93), 2) if close > 0 else None,
        "take_profit_price": round(max(resistance, close * 1.12), 2) if close > 0 else None,
        "suggested_position_pct": pos_pct,
        "model_used": "rule-engine-preview",
    }


def analyze_stock_with_agents(
    db: Session,
    symbol: str,
    name: str,
    indicators: dict[str, Any],
    spot_info: dict[str, Any],
    news: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run LangGraph multi-agent A-share investment committee using DeepSeek."""
    cfg = get_runtime_settings(db)
    client = _build_client(cfg)
    if client is None:
        return _deterministic_rule_analysis(symbol, name, indicators, spot_info, news)

    fast_model = cfg["llm_fast_model"] or "deepseek-chat"
    reason_model = cfg["llm_reasoning_model"] or fast_model

    data_context = json.dumps(
        {
            "symbol": symbol,
            "name": name,
            "spot": {
                "price": spot_info.get("price"),
                "change_pct": spot_info.get("change_pct"),
                "pe_ttm": spot_info.get("pe_ttm"),
                "pb": spot_info.get("pb"),
                "total_mv_billion": round(float(spot_info.get("total_mv") or 0) / 1e8, 1),
                "turnover_rate": spot_info.get("turnover_rate"),
                "volume_ratio": spot_info.get("volume_ratio"),
            },
            "deterministic_indicators": indicators,
            "recent_news": news[:6],
        },
        ensure_ascii=False,
    )

    def analysts_node(state: ResearchState) -> ResearchState:
        sys_p = (
            "你是中国A股专业投研团队的三位分析师（技术面、基本面、资金与舆情）。"
            "严格基于提供的确定性计算指标和新闻事实分析，绝不编造未给出的财务数字。"
            "必须输出纯 JSON，包含字段：technical_summary, fundamental_summary, sentiment_summary（每项 80-150 字中文）。"
        )
        raw = _chat(client, fast_model, sys_p, f"请分析以下A股标的：\n{data_context}")
        parsed = _extract_json(raw)
        return {
            "technical_summary": _to_clean_text(parsed.get("technical_summary"), raw[:300]),
            "fundamental_summary": _to_clean_text(parsed.get("fundamental_summary"), "基于当前公开估值与市值快照评估。"),
            "sentiment_summary": _to_clean_text(parsed.get("sentiment_summary"), "基于近期资讯与换手活跃度评估。"),
        }

    def debate_node(state: ResearchState) -> ResearchState:
        sys_p = (
            "你是A股投委会的多空辩论主持人，请分别站在【多头研究员】和【空头风控研究员】角度展开对抗辩论。"
            "必须输出纯 JSON，包含字段：bull_thesis（3条核心看多论据）, bear_thesis（3条核心看空/风险论据）。"
        )
        prompt = (
            f"标的：{name}({symbol})\n"
            f"技术面：{state.get('technical_summary')}\n"
            f"基本面：{state.get('fundamental_summary')}\n"
            f"舆情面：{state.get('sentiment_summary')}\n"
            f"确定性指标：{json.dumps(indicators, ensure_ascii=False)}"
        )
        raw = _chat(client, fast_model, sys_p, prompt)
        parsed = _extract_json(raw)
        return {
            "bull_thesis": _to_clean_text(parsed.get("bull_thesis"), raw[:300]),
            "bear_thesis": _to_clean_text(parsed.get("bear_thesis"), "需防范大盘系统性回撤与量能衰减风险。"),
        }

    def verdict_node(state: ResearchState) -> ResearchState:
        sys_p = (
            "你是A股投资组合经理（PM），负责综合多空辩论和确定性指标做出最终投资决议。"
            "严格输出纯 JSON，字段如下：\n"
            "rating: STRONG_BUY | BUY | HOLD | REDUCE | SELL\n"
            "suggested_action: BUY | HOLD | SELL\n"
            "score: 0-100 整数\n"
            "confidence: 0-100 整数\n"
            "entry_price_low: 建议介入区间下沿数字\n"
            "entry_price_high: 建议介入区间上沿数字\n"
            "stop_loss_price: 止损价数字\n"
            "take_profit_price: 止盈目标价数字\n"
            "suggested_position_pct: 建议仓位比例(0.0 到 0.20 之间小数)\n"
            "final_verdict: 120-200字精炼结论\n"
            "risk_warnings: 50-100字核心风控提示"
        )
        prompt = (
            f"标的：{name}({symbol})，当前价：{indicators.get('close')}\n"
            f"多头论据：{state.get('bull_thesis')}\n"
            f"空头论据：{state.get('bear_thesis')}\n"
            f"支撑/压力：支撑 {indicators.get('support_20d')} / 压力 {indicators.get('resistance_20d')}"
        )
        try:
            raw = _chat(client, reason_model, sys_p, prompt)
            used = reason_model
        except Exception as exc:
            logger.warning("Reasoning model %s failed (%s), falling back to %s", reason_model, exc, fast_model)
            raw = _chat(client, fast_model, sys_p, prompt)
            used = fast_model

        parsed = _extract_json(raw)
        return {"final_json": parsed, "model_used": used}

    try:
        graph = StateGraph(ResearchState)
        graph.add_node("analysts", analysts_node)
        graph.add_node("debate", debate_node)
        graph.add_node("verdict", verdict_node)
        graph.set_entry_point("analysts")
        graph.add_edge("analysts", "debate")
        graph.add_edge("debate", "verdict")
        graph.add_edge("verdict", END)
        app_graph = graph.compile()

        result_state = app_graph.invoke(
            {
                "symbol": symbol,
                "name": name,
                "indicators": indicators,
                "spot_info": spot_info,
                "news": news,
            }
        )
        fj = result_state.get("final_json") or {}
        close = float(indicators.get("close") or spot_info.get("price") or 0)
        return {
            "technical_summary": result_state.get("technical_summary", ""),
            "fundamental_summary": result_state.get("fundamental_summary", ""),
            "sentiment_summary": result_state.get("sentiment_summary", ""),
            "bull_thesis": result_state.get("bull_thesis", ""),
            "bear_thesis": result_state.get("bear_thesis", ""),
            "final_verdict": _to_clean_text(fj.get("final_verdict"), "已完成多智能体投研分析。"),
            "risk_warnings": _to_clean_text(fj.get("risk_warnings"), "请结合自身风险承受能力审慎决策。"),
            "rating": str(fj.get("rating", "HOLD")).upper(),
            "confidence": int(fj.get("confidence", 70)),
            "score": int(fj.get("score", 60)),
            "suggested_action": str(fj.get("suggested_action", "HOLD")).upper(),
            "entry_price_low": float(fj["entry_price_low"]) if fj.get("entry_price_low") else round(close * 0.985, 2),
            "entry_price_high": float(fj["entry_price_high"]) if fj.get("entry_price_high") else round(close * 1.015, 2),
            "stop_loss_price": float(fj["stop_loss_price"]) if fj.get("stop_loss_price") else round(close * 0.93, 2),
            "take_profit_price": float(fj["take_profit_price"]) if fj.get("take_profit_price") else round(close * 1.12, 2),
            "suggested_position_pct": min(0.20, max(0.0, float(fj.get("suggested_position_pct", 0.0)))),
            "model_used": str(result_state.get("model_used", fast_model)),
        }
    except Exception as exc:
        logger.error("DeepSeek multi-agent failed for %s: %s", symbol, exc)
        fallback = _deterministic_rule_analysis(symbol, name, indicators, spot_info, news)
        fallback["risk_warnings"] = f"DeepSeek 调用异常({str(exc)[:80]})，已自动回退规则引擎预览。"
        return fallback


def rank_screener_candidates_with_ai(
    db: Session,
    candidates: list[dict[str, Any]],
    strategy_tag: str,
    top_n: int = 5,
) -> list[dict[str, Any]]:
    """Stage 2 AI red-flag filter & ranking on quant-screened candidates."""
    if not candidates:
        return []

    cfg = get_runtime_settings(db)
    client = _build_client(cfg)
    if client is None:
        return [
            {
                "symbol": c["symbol"],
                "name": c["name"],
                "price": c["price"],
                "ai_score": int(c.get("quant_score", 70)),
                "reason": "、".join(c.get("match_reasons", ["满足量化初筛条件"])),
                "risk_note": "规则初筛模式（配置 DeepSeek API Key 后将启用 AI 深度排雷与精选打分）",
            }
            for c in candidates[:top_n]
        ]

    fast_model = cfg["llm_fast_model"] or "deepseek-chat"
    compact = [
        {
            "symbol": c["symbol"],
            "name": c["name"],
            "price": c["price"],
            "change_pct": c.get("change_pct"),
            "pe_ttm": c.get("pe_ttm"),
            "pb": c.get("pb"),
            "mv_billion": c.get("mv_billion"),
            "turnover_rate": c.get("turnover_rate"),
            "volume_ratio": c.get("volume_ratio"),
            "quant_score": c.get("quant_score"),
        }
        for c in candidates[:15]
    ]
    sys_p = (
        f"你是A股量化精选专家。请从初筛候选池中选出最具性价比且风险可控的 Top {top_n} 标的（策略主题：{strategy_tag}）。"
        "严格输出 JSON：{\"picks\": [{\"symbol\": \"...\", \"ai_score\": 82, \"reason\": \"50字内推荐理由\", \"risk_note\": \"30字内风险提示\"}]}"
    )
    try:
        raw = _chat(client, fast_model, sys_p, json.dumps(compact, ensure_ascii=False))
        parsed = _extract_json(raw)
        picks = parsed.get("picks", [])
        by_sym = {c["symbol"]: c for c in candidates}
        out: list[dict[str, Any]] = []
        for p in picks[:top_n]:
            sym = str(p.get("symbol", ""))
            if sym in by_sym:
                c = by_sym[sym]
                out.append(
                    {
                        "symbol": sym,
                        "name": c["name"],
                        "price": c["price"],
                        "ai_score": int(p.get("ai_score", c.get("quant_score", 75))),
                        "reason": str(p.get("reason", "AI 综合精选")),
                        "risk_note": str(p.get("risk_note", "注意仓位与大盘波动")),
                    }
                )
        if out:
            return out
    except Exception as exc:
        logger.warning("AI screener ranking failed: %s", exc)

    return [
        {
            "symbol": c["symbol"],
            "name": c["name"],
            "price": c["price"],
            "ai_score": int(c.get("quant_score", 70)),
            "reason": "、".join(c.get("match_reasons", ["满足量化初筛条件"])),
            "risk_note": "自动降级为量化打分排序",
        }
        for c in candidates[:top_n]
    ]


def diagnose_backtest_with_ai(db: Session, backtest_result: dict[str, Any]) -> str:
    """AI strategy diagnosis & parameter optimization suggestions based on real backtest stats."""
    cfg = get_runtime_settings(db)
    client = _build_client(cfg)
    summary_payload = {
        "symbol": backtest_result["symbol"],
        "stock_name": backtest_result["stock_name"],
        "strategy_id": backtest_result["strategy_id"],
        "period": f"{backtest_result['start_date']} ~ {backtest_result['end_date']}",
        "total_return_pct": backtest_result["total_return_pct"],
        "annual_return_pct": backtest_result["annual_return_pct"],
        "benchmark_return_pct": backtest_result["benchmark_return_pct"],
        "max_drawdown_pct": backtest_result["max_drawdown_pct"],
        "sharpe_ratio": backtest_result["sharpe_ratio"],
        "win_rate_pct": backtest_result["win_rate_pct"],
        "profit_loss_ratio": backtest_result["profit_loss_ratio"],
        "total_trades": backtest_result["total_trades"],
        "recent_trades": backtest_result["trades"][-8:],
    }

    if client is None:
        alpha = round(backtest_result["total_return_pct"] - backtest_result["benchmark_return_pct"], 2)
        return (
            f"【策略规则诊断预览】\n"
            f"1. 收益归因：策略区间总收益 {backtest_result['total_return_pct']:+.2f}%，相对标的持有基准超额 {alpha:+.2f}%，"
            f"夏普比率 {backtest_result['sharpe_ratio']}，最大回撤 {backtest_result['max_drawdown_pct']}%。\n"
            f"2. 交易质量：共触发 {backtest_result['total_trades']} 笔成交，胜率 {backtest_result['win_rate_pct']}%，"
            f"盈亏比 {backtest_result['profit_loss_ratio']}。\n"
            f"3. 优化方向：{'回撤偏大，建议收紧止损或增加大盘均线过滤' if backtest_result['max_drawdown_pct'] > 15 else '回撤控制较好，可结合成交量过滤减少震荡市假信号'}。"
            f"（在「系统设置」配置 DeepSeek API Key 后，可生成深度策略归因与参数调优方案）"
        )

    model = cfg["llm_reasoning_model"] or cfg["llm_fast_model"] or "deepseek-chat"
    sys_p = (
        "你是资深A股量化策略研究员。请基于提供的真实回测数据（已含A股T+1、涨跌停、手续费与印花税），"
        "输出结构化中文策略诊断报告，包含：\n"
        "1. 核心绩效点评（收益/超额/夏普/回撤）\n"
        "2. 交易行为与失效行情归因\n"
        "3. 2-3条具体可执行的参数或过滤条件改进建议\n"
        "4. 实盘风险提示（过拟合/流动性）。控制在 350 字以内，条理清晰。"
    )
    try:
        return _chat(client, model, sys_p, json.dumps(summary_payload, ensure_ascii=False))
    except Exception as exc:
        logger.warning("AI strategy diagnosis failed: %s", exc)
        return f"DeepSeek 策略诊断暂不可用（{str(exc)[:80]}），请检查 API Key 或网络配置。"
