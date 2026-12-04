from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.data.market_data import market_data
from app.portfolio.context import build_guardian_context
from app.portfolio.statements import normalize_instrument
from app.team.research_plan import CAPABILITIES, explain_concept, security_name


def json_data(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: json_data(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_data(item) for item in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def result(kind: str, title: str, summary: str, **data: Any) -> dict:
    return json_data({**data, "kind": kind, "title": title, "summary": summary})


def missing(plan: dict, prior: dict | None = None) -> dict:
    return result("missing", "当前可验证范围",
                  plan.get("summary") or "需要一条可核对的研究条件。请给出标的、日期或指标定义，我会接着分析。",
                  spec=plan.get("spec") or (prior or {}).get("spec", {}),
                  missing=plan.get("missing", []), capabilities=CAPABILITIES)


def draft_strategy(plan: dict, prior: dict | None) -> dict:
    spec = plan["spec"]
    gaps = plan.get("missing", [])
    if spec.get("mode") == "strategy" and not spec.get("position_pct"):
        gaps = [*gaps, "仓位"]
    if spec.get("mode") == "strategy" and not spec.get("initial_capital"):
        gaps = [*gaps, "初始资金"]
    proposed = {**spec}
    for field, value in (("position_pct", 20), ("initial_capital", 1000000), ("exit_at", "open")):
        if proposed.get(field) is None:
            proposed[field] = value
    message = "按下运行前可核对或编辑规则。信号在收盘判定，下一交易日开盘尝试买入；研究结果包含实际模拟成交与费用。"
    if spec.get("mode") == "event":
        message = "核对事件条件与观察期后运行。看板会显示每次命中的条件值、后续收益与同期参照。"
    elif not spec.get("hold_days") and not spec.get("exit_conditions"):
        message = "入场条件已整理。请补充持有几个交易日或明确退出条件，再运行交易模拟。"
    return result("strategy_draft", f"{security_name(spec['symbol'])} · 策略确认", message,
                  spec=proposed, missing=gaps, variant_of=(prior or {}).get("run_artifact_id"),
                  bars=(prior or {}).get("bars", []), metadata=(prior or {}).get("metadata", {}),
                  assumptions={"position_pct": 20 if "仓位" in gaps else None,
                               "initial_capital": 1000000 if "初始资金" in gaps else None})


def run_daily(plan: dict, prior: dict | None) -> dict:
    from app.quant.daily_research import compare_daily_research, run_daily_research

    spec = plan["spec"]
    base = prior or {}
    snapshot = base.get("snapshot") if plan.get("use_snapshot") else None
    if base.get("kind") == "strategy_draft" and not snapshot:
        base = base.get("comparison_base") or base
        snapshot = base.get("snapshot") if plan.get("use_snapshot") else None
    keys = ("symbol", "start_date", "end_date", "recent_bars")
    matching = all(spec.get(key) == base.get("spec", {}).get(key) for key in keys)
    # Endpoint changes are an explicit request for a new sample.
    use_frozen = matching or (plan.get("allow_frozen_slice") and spec.get("symbol") == base.get("spec", {}).get("symbol"))
    data = run_daily_research(spec, frozen=snapshot if use_frozen else None)
    spec = data.get("spec") or spec
    symbol = spec["symbol"]
    label = security_name(symbol)
    metadata = data.get("metadata") or {}
    count = metadata.get("bar_count", len(data.get("bars", [])))
    actual_start = metadata.get("actual_start")
    actual_end = metadata.get("actual_end")
    dates = f"实取区间 {actual_start} 至 {actual_end}。" if actual_start and actual_end else ""
    if not count:
        return result("missing", f"{label} · 行情覆盖", "所选范围暂未取得有效日线。可调整日期或稍后重试。", missing=["日频 OHLCV"], **data)
    mode = spec.get("mode", "chart")
    if mode == "event":
        study = data.get("event_study") or {}
        n = study.get("signal_count", len(data.get("signals") or []))
        complete = study.get("complete_count", 0)
        conclusion = "样本较少，建议逐次核对。" if complete < 5 else "看板可逐次核对触发条件和后续变化。"
        return result("event_study", f"{label} · 信号研究",
                      f"{dates} 共有 {n} 次信号，其中 {complete} 次有完整的后续观察区间。{conclusion}",
                      **data)
    if mode == "strategy":
        metrics = (data.get("backtest") or {}).get("metrics") or {}
        closed = metrics.get("closed_trades", 0)
        ret = metrics.get("total_return_pct")
        return_text = f"区间模拟收益 {ret:+.2f}%。" if isinstance(ret, (int, float)) and math.isfinite(ret) else ""
        comparison = None
        if base.get("backtest") and matching and snapshot:
            comparison = compare_daily_research(base, data)
        detail = "样本只有少量完整平仓，查看逐笔结果有助于理解波动来源。" if closed < 5 else ""
        return result("strategy", f"{label} · 自定义策略回测",
                      f"{dates} 已完成模拟，平仓 {closed} 笔。{return_text}{detail}",
                      **{**data, "comparison": comparison, "variant_of": base.get("run_artifact_id")})
    bars = data["bars"]
    first_close, last_close = bars[0]["close"], bars[-1]["close"]
    change = (last_close / first_close - 1) * 100
    interval_summary = f"首日收盘 {first_close:.2f} 元，末日收盘 {last_close:.2f} 元，区间涨跌 {change:+.2f}%。" if count > 1 else f"该日收盘 {last_close:.2f} 元。"
    if plan.get("analyze_cause"):
        evidence = _news({"symbol": symbol, "range": {"start_date": actual_start, "end_date": actual_end}})
        data["events"] = evidence["events"]
        data["missing"] = evidence.get("missing", [])
        interval_summary += "同日新闻可提供核查线索。仅凭收盘价和新闻日期无法确定原因。"
    return result("kline", f"{label} · 日 K 与成交量",
                  f"{dates} 已取得 {count} 根日 K。{interval_summary}",
                  **data)


def compare_securities(plan: dict) -> dict:
    from app.quant.daily_research import run_daily_research

    symbols = plan["symbols"]

    def fetch(symbol: str) -> dict:
        try:
            return run_daily_research({"mode": "chart", "symbol": symbol, **plan["range"]})
        except ValueError:
            return {}

    with ThreadPoolExecutor(max_workers=min(3, len(symbols))) as pool:
        data = list(pool.map(fetch, symbols))
    indexed = [{row["date"]: row["close"] for row in item.get("bars", []) if (row.get("close") or 0) > 0} for item in data]
    metadata_rows = [item.get("metadata", {}) for item in data]
    detail = [{"symbol": symbol, "name": security_name(symbol), **meta, "bars": item.get("bars", [])}
              for symbol, item, meta in zip(symbols, data, metadata_rows)]
    all_present = all(indexed)
    common = sorted(set.intersection(*[set(series) for series in indexed])) if all_present else []
    adjustments = {meta.get("adjustment") for meta in metadata_rows if meta}
    comparable = len(common) >= 2 and len(adjustments) <= 1
    if not comparable:
        return result("compare", "股票走势对比", "当前样本缺少同口径的共同有效交易区间。可查看各标的已取得行情。",
                      specimens=detail, series=[], missing=[security_name(symbol) for symbol, series in zip(symbols, indexed) if not series],
                      spec={"symbol": symbols[0], **plan["range"]})
    left, right = common[0], common[-1]
    dates = sorted({value for index in indexed for value in index if left <= value <= right})
    series = []
    for symbol, index in zip(symbols, indexed):
        values = [{"date": time, "value": round(index[time] / index[left] * 100, 4) if time in index else None} for time in dates]
        series.append({"symbol": symbol, "name": security_name(symbol), "values": values,
                       "return_pct": round((index[right] / index[left] - 1) * 100, 2)})
    performance = "，".join(f"{item['name']} {item['return_pct']:+.2f}%" for item in series)
    return result("compare", "股票走势对比", f"共同区间 {left} 至 {right}，以同一天收盘价为基点。区间涨跌 {performance}。",
                  specimens=detail, series=series, metadata={"actual_start": left, "actual_end": right, "frequency": "日频", "adjustment": next(iter(adjustments), None)},
                  spec={"symbol": symbols[0], **plan["range"]})


def _news(plan: dict) -> dict:
    symbol = plan["symbol"]
    bounds = plan.get("range") or {}
    start, end = bounds.get("start_date"), bounds.get("end_date")
    events = []
    for item in market_data.get_stock_news(symbol, limit=20):
        time = item.get("time", "")[:10]
        if (start and (not time or time < start)) or (end and (not time or time > end)):
            continue
        events.append({**item, "date": time or None})
    label = security_name(symbol)
    summary = f"取得 {len(events)} 条来源记录。可按日期对照行情。"
    audit = _public_domain(symbol, "DISCLOSURE", bounds, days=45) if plan.get("disclosure") else None
    if audit:
        filings = [{**item, "date": json_data(item.get("event_date")), "url": item.get("source_url"), "record_type": "公开披露"}
                   for item in audit.events[:75]]
        events = sorted(filings + [{**item, "record_type": "新闻"} for item in events],
                        key=lambda item: item.get("date") or "", reverse=True)
        summary = f"找到 {len(filings)} 条公告记录，另有 {len(events) - len(filings)} 条新闻。公告覆盖 {audit.status} · {audit.completeness}。"
        if audit.detail:
            summary += audit.detail
    elif not events:
        summary = "近期新闻源在该区间暂未返回可核实的记录。需要历史公告或新闻档案才能继续验证。"
    return result("events", f"{label} · 事件时间线", summary, events=events,
                  metadata={"source": "个股新闻聚合（逐条标明发布方）", "requested_start": start, "requested_end": end},
                  spec={"symbol": symbol, **bounds}, missing=[] if events else ["该日期的历史新闻与公告"])


def _public_domain(symbol: str, domain: str, bounds: dict, *, days: int):
    from app.data.risk_sources import fetch_domain

    exchange, code = normalize_instrument(symbol)
    end = date.fromisoformat(bounds["end_date"]) if bounds.get("end_date") else datetime.now(ZoneInfo("Asia/Shanghai")).date()
    start = date.fromisoformat(bounds["start_date"]) if bounds.get("start_date") else end - timedelta(days=days)
    return fetch_domain(domain, code, exchange, start, end)


def _financials(plan: dict) -> dict:
    fields = {"TOTALOPERATEREVE": "营业收入（元）", "PARENTNETPROFIT": "归母净利润（元）",
              "BASIC_EPS": "每股收益（元）", "WEIGHTAVG_ROE": "加权净资产收益率（%）"}
    rows, evidence, gaps = [], [], []
    symbols = plan["symbols"][:3]
    bounds = plan.get("range") or {}
    report_slice = plan.get("period_basis") and bounds.get("start_date") and bounds.get("end_date")
    query_bounds = dict(bounds)
    if report_slice:
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        query_bounds["end_date"] = min(date.fromisoformat(bounds["end_date"]) + timedelta(days=185), today).isoformat()
    for symbol in symbols:
        response = _public_domain(symbol, "FINANCIAL", query_bounds, days=730)
        count = 0
        for item in response.events:
            details = item.get("details") or {}
            period = details.get("report_period")
            if report_slice and not (period and bounds["start_date"] <= period <= bounds["end_date"]):
                continue
            metrics = details.get("metrics") or {}
            values = {title: metrics.get(key) for key, title in fields.items()}
            rows.append({"股票": security_name(symbol), "报告期": period,
                         "披露日期": details.get("publish_date"), **values,
                         "来源": item.get("source_url") or item.get("source")})
            evidence.append({**item, "date": details.get("publish_date"), "url": item.get("source_url")})
            count += 1
        if response.status != "OK" or not count:
            gaps.append(f"{security_name(symbol)} {response.detail or '资料覆盖不完整'}")
    basis = "按报告期筛选" if report_slice else "按披露窗口查询"
    return result("explanation", "公司财务摘要", f"本次取得 {len(rows)} 条财务记录。按报告期和披露日期核对后可进一步比较。",
                  example=rows[:100], events=evidence[:100], missing=gaps,
                  metadata={"source": "东方财富或新浪（逐条列出）", "frequency": "报告期", "date_basis": basis,
                            "requested_start": bounds.get("start_date"), "requested_end": bounds.get("end_date")},
                  spec={"symbol": symbols[0], **bounds})


def _valuation(plan: dict) -> dict:
    symbols = plan["symbols"][:5]
    with ThreadPoolExecutor(max_workers=len(symbols)) as pool:
        quotes = list(pool.map(market_data.get_stock_info, symbols))
    rows = []
    for code, quote in zip(symbols, quotes):
        rows.append({"股票": quote.get("name") or security_name(code), "代码": code,
                     "市盈率TTM": quote.get("pe_ttm"), "市净率": quote.get("pb"),
                     "行情时间": quote.get("as_of")})
    dated = sum(1 for item in rows if item["行情时间"])
    message = f"已检查 {len(rows)} 只股票的估值快照。其中 {dated} 只记录了对应行情时间。"
    return result("explanation", "估值快照", message, example=rows, spec={"symbol": symbols[0]},
                  metadata={"source": "证券行情快照", "frequency": "单次快照"},
                  missing=[] if dated == len(rows) else ["缺少日期的快照不能作同期比较"])


def _portfolio(db: Session, account_id: int | None, *, include_paper: bool = False) -> dict:
    if account_id is None:
        return result("portfolio", "选择要分析的持仓账户", "选择你希望分析的账户，即可查看持仓、已取得报价的市值和已登记的风险证据。",
                      missing=["选定账户"], holdings=[])
    context = build_guardian_context(db, account_id, include_paper=include_paper)
    account = context.get("account")
    if not account:
        return result("portfolio", "账户暂不可用", "请重新选择一个账户。", missing=["选定账户"], holdings=[])
    context.pop("memories", None)
    holdings = context.get("holdings") or []
    values = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        quote_rows = list(pool.map(market_data.get_stock_info, [item["symbol"] for item in holdings[:30]]))
    for index, holding in enumerate(holdings):
        quote = quote_rows[index] if index < len(quote_rows) else {}
        price = quote.get("price")
        quantity = holding.get("quantity")
        value = round(price * quantity, 2) if isinstance(price, (int, float)) and math.isfinite(price) and price > 0 and quantity is not None else None
        values.append({**holding, "price": price if value is not None else None, "market_value": value,
                       "quote_time": quote.get("as_of") or quote.get("quote_date") or quote.get("quote_time")})
    known = sum(item["market_value"] or 0 for item in values)
    for item in values:
        item["weight_pct"] = round(item["market_value"] / known * 100, 2) if known and item["market_value"] is not None else None
    priced = sum(item["market_value"] is not None for item in values)
    return result("portfolio", f"{account['name']} · 持仓快照",
                  f"共 {len(values)} 条持仓，{priced} 条可估值。权重分母为可估值持仓总额。",
                  account=account, holdings=values, known_market_value=known,
                  metadata={"source": "本机持仓账本及证券报价", "as_of": account.get("as_of")})


def reminder_preview(text: str, symbol: str, prior: dict | None) -> dict:
    if re.search(r"只在|仅在|仅限|明天|到期|两次|每天|每次|自动买|自动卖", text):
        return result("missing", "确认提醒时效", "目前支持一次性的价格或涨跌幅提醒。请给出长期有效直至首次触发的条件。", spec={"symbol": symbol})
    pattern = re.compile(r"(跌\s*(?:到|破|至|了)?|低于|涨\s*(?:到|破|至|了)?|高于|超过)\s*([+-]?\d+(?:\.\d+)?)\s*([元%％])")
    threshold = pattern.search(text)
    previous = (prior or {}).get("reminder")
    if threshold is None and previous:
        changed = re.search(r"(?:改成|改为)\s*(\d+(?:\.\d+)?)\s*([元%％])", text)
        if changed:
            value, unit = changed.groups()
            old_type = previous["rule_type"]
            direction = "低于" if old_type.endswith("BELOW") else "高于"
            threshold = pattern.fullmatch(f"{direction}{value}{unit}")
    if not symbol or not threshold:
        return result("missing", "补充提醒条件", "请给出股票和阈值，例如“茅台比昨收跌 3% 时提醒我”或“茅台低于 1500 元时提醒我”。", spec={"symbol": symbol})
    direction, raw, unit = threshold.groups()
    below = direction.startswith(("跌", "低"))
    value = float(raw)
    pct = unit != "元"
    if pct and below and value > 0:
        value = -value
    if (not math.isfinite(value) or (not pct and value <= 0)
            or (pct and (not -100 <= value <= 100 or (not below and value < 0)))):
        return result("missing", "核对提醒阈值", "阈值需要有效的正价格或 −100% 到 100% 的涨跌幅。", spec={"symbol": symbol})
    mode = "CHANGE_PCT" if pct else "PRICE"
    rule = {"symbol": symbol, "rule_type": f"{mode}_{'BELOW' if below else 'ABOVE'}",
            "threshold": value, "action_side": "ALERT", "quantity": 0, "execution_mode": "NOTIFY_ONLY", "one_shot": True}
    return result("reminder", f"{security_name(symbol)} · 提醒草稿",
                  f"{'相对昨收涨跌幅' if pct else '价格'}{'低于' if below else '高于'} {value:g}{'%' if pct else ' 元'}时发一次提醒。",
                  reminder=rule, spec={"symbol": symbol}, scope="全局标的提醒 · 本机服务运行时检查")


def _holding_preview(db: Session, text: str, plan: dict, account_id: int | None) -> dict:
    symbol = plan.get("symbol", "")
    quantity = re.search(r"(\d+|一|两|二|三)\s*(手|股)", text)
    cost = re.search(r"(?:每股成本|成本价|成本|均价)\s*(?:为|是)?\s*(\d+(?:\.\d+)?)", text)
    number_names = {"一": 1, "两": 2, "二": 2, "三": 3}
    n = number_names.get(quantity[1], int(quantity[1]) if quantity[1].isdigit() else 0) if quantity else None
    shares = n * (100 if quantity[2] == "手" else 1) if quantity else None
    explicit = bool(re.search(r"记入|录入|记下|写入|添加|记到", text))
    account = build_guardian_context(db, account_id).get("account") if explicit and account_id is not None else None
    if not explicit:
        return result("explanation", "本轮涉及的持仓", "可以根据这条持仓信息继续讨论公开行情。补充每股成本后，可以计算账面盈亏。",
                      spec={"symbol": symbol}, example=[{"股票": security_name(symbol), "股数": shares, "成本": float(cost[1]) if cost else None}])
    if not account or not symbol or not shares:
        return result("holding", "补充持仓草稿", "选择账户，再提供股票及持股数量。每股成本可以稍后补充。",
                      spec={"symbol": symbol}, missing=["选定账户、有效股票和数量"])
    fields = {"symbol": symbol, "name": security_name(symbol), "quantity": shares, "avg_cost": float(cost[1]) if cost else None,
              "expected_revision": account["revision"]}
    return result("holding", f"{account['name']} · 持仓草稿", f"在所选账户中录入 {security_name(symbol)} {shares} 股。核对后确认。",
                  holding=fields, account=account, spec={"symbol": symbol})


def explain_prior(text: str, prior: dict) -> dict:
    label = prior.get("title", "上一轮研究")
    spec = prior.get("spec") or {}
    summary = prior.get("summary", "")
    if "基准" in text:
        summary = "该结果使用同一区间标的收盘价的持有表现作为参照。可查看净值曲线与行情原始行。"
    trades = (prior.get("backtest") or {}).get("trades", [])
    n = re.search(r"第\s*(\d+|[一二三四五六七八九十])\s*(?:次|笔)", text)
    selected = None
    if n:
        number = int(n[1]) if n[1].isdigit() else "一二三四五六七八九十".index(n[1]) + 1
        closed = [trade for trade in trades if trade.get("side") == "SELL"]
        if number <= len(closed) and number > 0:
            selected = closed[number - 1]
            summary = f"第 {number} 笔平仓发生在 {selected.get('date')}。原因、成交价和逐笔费用见右侧。"
        else:
            summary = f"这次运行有 {len(closed)} 笔平仓记录。"
    evidence = {key: value for key, value in prior.items() if key not in {"kind", "title", "summary", "turn_id"}}
    evidence.update(spec=spec, selected_trade=selected)
    return result(prior.get("kind", "explanation"), f"{label} · 依据", summary, **evidence)


def execute_research(bind, text: str, plan: dict, prior: dict | None, account_id: int | None) -> dict:
    action = plan["action"]
    if action == "daily":
        return run_daily(plan, prior)
    if action == "strategy_draft":
        draft = draft_strategy(plan, prior)
        base = (prior or {}).get("comparison_base") or prior or {}
        draft["comparison_base"] = {key: base[key] for key in (
            "spec", "snapshot", "metadata", "run_id", "backtest", "event_study", "signals", "run_artifact_id",
        ) if key in base}
        return draft
    if action == "compare":
        return compare_securities(plan)
    if action == "market":
        from app.team.tools import tool_get_market_radar

        with Session(bind=bind) as db:
            data = tool_get_market_radar(db)
        return result("market", "A 股市场宽度", data["summary"], **data["data"])
    if action == "events":
        return _news(plan)
    if action == "stock_profile":
        from app.data.stock_lookup import stock_profile

        symbol = plan["symbol"]
        profile = stock_profile(symbol)
        if not profile:
            return missing({"summary": f"暂未读取到 {symbol} 的证券资料。", "spec": {"symbol": symbol}})
        fields = {"代码": symbol, "名称": profile["name"], "交易所": profile["exchange"], "板块": profile["board"],
                  "所属行业": profile.get("industry"), "上市日期": profile.get("listing_date")}
        summary = f"{profile['name']}（{symbol}）在{profile['exchange']}{profile['board']}交易。"
        if fields["所属行业"]:
            summary += f"资料所列行业为{fields['所属行业']}。"
        if fields["上市日期"]:
            summary += f"上市日期为 {fields['上市日期']}。"
        return result("explanation", f"{profile['name']} · 证券资料", summary, example=[fields],
                      metadata={"source": profile["profile_source"], "as_of": profile.get("profile_checked_at")},
                      missing=[key for key, value in fields.items() if not value], spec={"symbol": symbol})
    if action == "valuation":
        return _valuation(plan)
    if action == "financials":
        return _financials(plan)
    if action == "needs_fundamentals":
        return missing({"summary": "这个问题涉及按报告期对齐的财务或经营数据。当前工具可查询现时估值快照。核对历史趋势需要对应报表、披露日期和指标口径。",
                        "spec": {"symbol": plan.get("symbol"), **(plan.get("range") or {})},
                        "missing": ["历史报告期数据与公开时间"]})
    if action in {"portfolio", "holding"}:
        with Session(bind=bind) as db:
            return _portfolio(db, account_id) if action == "portfolio" else _holding_preview(db, text, plan, account_id)
    if action == "reminder":
        return reminder_preview(text, plan.get("symbol", ""), prior)
    if action == "explain_reminder":
        return result("explanation", "如何设置提醒",
                      "输入股票和完整条件，例如“茅台低于 1500 元时提醒我”。核对草稿后再确认，提醒会出现在盯盘提醒。",
                      example=[{"条件": "股价或相对昨收涨跌幅", "方式": "首次触发时在本机通知"}])
    if action == "evidence" and prior:
        return explain_prior(text, prior)
    if action == "explain":
        example = explain_concept(text)
        if example:
            return result("explanation", **example)
    if action == "needs_symbol":
        return missing({"summary": "你想看哪只股票？输入名称或六位代码，我会沿用你指定的区间。",
                        "spec": plan.get("range", {}), "missing": ["股票代码"]})
    if action == "needs_rules":
        return missing({"summary": "请把想测试的入场条件说具体一些，例如均线上穿或突破前 N 日最高价，再说你希望怎样退出。",
                        "spec": {"symbol": plan.get("symbol"), **(plan.get("range") or {})},
                        "missing": ["可量化的入场或退出条件"]})
    return missing(plan, prior)
