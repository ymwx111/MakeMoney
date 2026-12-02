from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.data.market_data import POPULAR_ASHARES
from app.data.stock_lookup import local_stock_matches


CAPABILITIES = [
    {"id": "daily_bars", "label": "A 股日线", "fields": ["OHLCV", "均线", "滚动高低点"], "frequency": "日", "coverage": "按标的和源实际返回"},
    {"id": "peer_compare", "label": "股票走势比较", "fields": ["同日起点收益", "区间表现"], "frequency": "日", "coverage": "有效公共日期"},
    {"id": "event_study", "label": "量价信号", "fields": ["信号明细", "后续收益", "同期参照"], "frequency": "日", "coverage": "单股与已知价量条件"},
    {"id": "strategy", "label": "历史交易模拟", "fields": ["信号", "净值", "回撤", "成交与费用"], "frequency": "日", "coverage": "单股日频，确定性价量规则"},
    {"id": "market", "label": "市场涨跌与板块", "fields": ["涨跌家数", "板块涨跌"], "frequency": "快照", "coverage": "按全市场或核心样本标注"},
    {"id": "portfolio", "label": "持仓快照", "fields": ["持仓", "可估值市值", "仓位占比", "风险证据"], "frequency": "快照", "coverage": "用户选定账户"},
    {"id": "events", "label": "证券新闻与公开资料", "fields": ["标题", "发布时间", "发布方"], "frequency": "事件", "coverage": "来源近期可查询记录"},
    {"id": "financials", "label": "上市公司财务摘要", "fields": ["报告期", "披露日期", "营收", "净利润", "每股收益"], "frequency": "报告期", "coverage": "沪深部分报告期，按实际来源覆盖"},
]

_CODE = re.compile(r"(?<![\d.])([034689]\d{5})(?!\d|\s*(?:元|万|股(?!票)|手))")
_DATE = re.compile(r"(?<!\d)(20\d{2})\s*(?:年|[-/.])\s*(\d{1,2})\s*(?:月|[-/.])\s*(\d{1,2})\s*(?:日|号)?(?!\d)")
_MONTH = re.compile(r"(?:(20\d{2})\s*年\s*)?(\d{1,2})\s*月(?!\s*\d{1,2}\s*(?:日|号))")
_TRAILING_DAYS = re.compile(r"(?:最近|近|过去|往前|向前)\s*([0-9]+)\s*(?:个)?\s*(?:交易日|根(?:(?:日)?[Kk]线?)?|天|日)")
_TECH = re.compile(r"日[Kk]|[KkＫｋ]线|蜡烛图|折线|走势|均线|成交量")
_STRATEGY = re.compile(r"策略|回测|开盘买|收盘买|持有\s*\d|上穿|金叉|下穿|突破|倍.*量|放量|"
                       r"(?:超过|低于|高于|跌破).{0,20}(?:最高|最低|均量|均线)")
_COMPARE = re.compile(r"比较|对比|相比|比一比|谁.*(?:强|涨|表现)|(?:比|相比)呢")
_MARKET = re.compile(r"(?:今天|今日|近期)?(?:的)?(?:A股|市场|大盘)(?:怎么样|如何|情绪|涨跌|表现|宽度|变化|有哪些变化)|板块雷达|涨跌家数|领涨板块")
_RANGE_WORDS = re.compile(r"刚才|那段|这段|同一时|原来|上一轮|区间不变|仍用")
_NAMES = {"茅台": "600519", "宁德": "300750", "比亚迪": "002594", "五粮液": "000858"}
_NAME_BY_CODE = {item["symbol"]: item["name"] for item in POPULAR_ASHARES}
_SIMULATION = re.compile(r"持有\s*\d|拿\s*\d|仓位|次日\S{0,5}买|开盘买|收盘卖|回测|模拟交易")
_UNSUPPORTED_SIGNAL = re.compile(
    r"分时|分钟|逐笔|盘口|盘中|开盘后|换手率|市盈率|净利润|财报|公告|MACD|RSI|布林|量价背离|"
    r"板块轮动|选出|股票池|加仓|减仓|分批|融券|做空|卖空|期权|港股|美股|融资融券|"
    r"股息率|分红|毛利率|筹码|资金流|市净率|流通市值|周[Kk]|月[Kk]|周线|月线|分钟|不复权|后复权",
    re.I,
)


def security_name(symbol: str) -> str:
    return _NAME_BY_CODE.get(symbol, next((name for name, code in _NAMES.items() if code == symbol), symbol))


def get_symbols(text: str) -> list[str]:
    matches = [(match.start(), match[1]) for match in _CODE.finditer(text)]
    for row in local_stock_matches(text):
        matches.append((text.casefold().index(row["name"].casefold()), row["symbol"]))
    for name, symbol in _NAMES.items():
        for match in re.finditer(re.escape(name), text):
            matches.append((match.start(), symbol))
    return list(dict.fromkeys(symbol for _, symbol in sorted(matches)))


def _last_day(year: int, month: int) -> date:
    return date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def parse_range(text: str, today: date) -> dict:
    exact_matches = list(_DATE.finditer(text))
    exact = [date(*map(int, match.groups())) for match in exact_matches]
    bars = next((match for match in _TRAILING_DAYS.finditer(text)
                 if not re.match(r"\s*(?:的)?\s*(?:均线|最高|最低|均量|涨幅|跌幅|收益率|的最高)", text[match.end():])),
                None)
    if len(exact) >= 2:
        return {"start_date": exact[0].isoformat(), "end_date": exact[1].isoformat()}
    if len(exact) == 1:
        anchor = exact[0]
        tail = text[exact_matches[0].end():]
        same_year = re.match(r"\s*(?:到|至|—|–|~|～)\s*(\d{1,2})\s*月\s*(\d{1,2})\s*(?:日|号)", tail)
        if same_year:
            month, day = map(int, same_year.groups())
            year = anchor.year + ((month, day) < (anchor.month, anchor.day))
            return {"start_date": anchor.isoformat(), "end_date": date(year, month, day).isoformat()}
        end = anchor.isoformat()
        if bars:
            return {"end_date": end, "recent_bars": int(bars[1])}
        if "截至" in text or "截止" in text:
            return {"end_date": end, "recent_bars": 120}
        if "从" in text or "起" in text:
            return {"start_date": end, "end_date": today.isoformat()}
        return {"start_date": end, "end_date": end}
    year_range = re.search(r"(20\d\d)\s*年?\s*(?:至|到|[-—~～])\s*(20\d\d)\s*年?(?!\s*\d)", text)
    if year_range:
        return {"start_date": f"{year_range[1]}-01-01", "end_date": f"{year_range[2]}-12-31"}
    years = re.findall(r"(?<!\d)(20\d\d)\s*年", text)
    if not years:
        years = re.findall(r"(?<![\d.])(20\d\d)(?=\s*(?:的(?:走势|行情|日[Kk]|策略|表现)|[,，：:]|期间|全年))", text)
    months = [m for m in _MONTH.finditer(text) if m[1] or years or re.search(r"到|至|上个月|去年|今年", text)]
    if months:
        first = months[0]
        last = months[-1]
        year = int(first[1] or (years or [today.year - ("去年" in text)])[0])
        end_year = int(last[1]) if last[1] else year + (int(last[2]) < int(first[2]))
        end = _last_day(end_year, int(last[2]))
        return {"start_date": date(year, int(first[2]), 1).isoformat(), "end_date": min(end, today).isoformat() if end_year == today.year else end.isoformat()}
    if years or "去年" in text or "今年" in text:
        year = int(years[0]) if years else today.year - ("去年" in text)
        end = today.isoformat() if year == today.year else f"{year}-12-31"
        return {"start_date": f"{year}-01-01", "end_date": end}
    if bars:
        return {"recent_bars": int(bars[1])}
    near = re.search(r"(?:最近|近|过去)\s*([一二两三四五六七八九十\d]+)\s*个?\s*(月|年|周)", text)
    if near:
        counts = dict(zip("一二两三四五六七八九十", [1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10]))
        count = int(near[1]) if near[1].isdigit() else counts.get(near[1])
        if count:
            if near[2] == "周":
                start = today - timedelta(weeks=count)
            else:
                offset = (today.year * 12 + today.month - 1) - count * (12 if near[2] == "年" else 1)
                year, month = divmod(offset, 12)
                start = date(year, month + 1, min(today.day, _last_day(year, month + 1).day))
            return {"start_date": start.isoformat(), "end_date": today.isoformat()}
    return {}


def _range_in(spec: dict) -> dict:
    return {key: spec[key] for key in ("start_date", "end_date", "recent_bars") if spec.get(key) is not None}


def _number_words(text: str) -> str:
    digits = {"一": "1", "二": "2", "两": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9", "十": "10", "二十": "20", "三十": "30", "六十": "60"}
    def convert(match: re.Match[str]) -> str:
        word = match[0]
        if word in digits:
            return digits[word]
        if word.count("十") == 1:
            tens, units = word.split("十")
            if tens in ("", *"二三四五六七八九") and units in ("", *"一二三四五六七八九"):
                return str(int(digits[tens] if tens else 1) * 10 + int(digits[units] if units else 0))
        return word

    return re.sub(r"[一二两三四五六七八九十]+(?=\s*(?:个?交易日|天|日|倍|根))", convert, text)


def _conditions(text: str) -> tuple[list[dict], set[str]]:
    conditions: list[dict] = []
    understood: set[str] = set()
    breakout = re.search(r"(超过|高于|突破|上破|越过|低于|跌破)\s*(?:此前|过去|前|最近|近)\s*(\d+)\s*(?:个)?(?:交易日|日|天)\s*(?:的)?\s*(最高价|最高点|最高|新高|最低价|最低点|最低|新低)", text)
    if breakout:
        low = "低" in breakout[3]
        below = breakout[1] in {"低于", "跌破"}
        if low == below:
            conditions.append({"kind": "breakdown" if low else "breakout", "window": int(breakout[2])})
            understood.add("breakout")
    volume = re.search(r"(?:前|过去|近|此前)?\s*(\d+)\s*(?:个)?(?:交易日|日|天)\s*(?:的\s*)?(?:平均成交量|均量|成交量均值)\s*(?:的\s*)?(\d+(?:\.\d+)?)\s*倍", text)
    if volume:
        conditions.append({"kind": "volume_ratio", "window": int(volume[1]), "multiplier": float(volume[2])})
        understood.add("volume")
    cross = re.search(r"(\d+)\s*(?:日(?:均)?线|\s*MA)\s*(上穿|下穿)\s*(\d+)\s*(?:日(?:均)?线|\s*MA)", text, re.I)
    if cross:
        conditions.append({"kind": "ma_cross_up" if cross[2] == "上穿" else "ma_cross_down", "fast": int(cross[1]), "slow": int(cross[3])})
        understood.add("cross")
    level = re.search(r"(?:收盘|价格|股价)(?:价)?\s*(高于|低于|站上|跌破)\s*(?:此前|前)?\s*(\d+)\s*日均?线(?:\s*(\d+(?:\.\d+)?)\s*%)?", text)
    if level:
        relation, window, pct = level.groups()
        above = relation in {"高于", "站上"}
        if pct:
            factor = 1 + float(pct) / 100 * (1 if above else -1)
            conditions.append({"kind": "compare", "op": "gt" if above else "lt", "left": {"field": "close"},
                               "right": {"field": "close", "aggregate": "mean", "window": int(window), "multiplier": factor}})
        else:
            conditions.append({"kind": "above_ma" if above else "below_ma", "window": int(window)})
        understood.add("level")
    change = re.search(r"(?:过去|连续|近|最近)?\s*(\d+)\s*(?:个)?(?:交易日|日|天)(?:的)?\s*(?:收盘)?(涨幅|跌幅|涨跌幅|收益率)\s*(?:超过|大于|高于|达到)\s*(\d+(?:\.\d+)?)\s*%", text)
    if change:
        conditions.append({"kind": "return_below" if change[2] == "跌幅" else "return_above",
                           "window": int(change[1]), "threshold_pct": float(change[3]) * (-1 if change[2] == "跌幅" else 1)})
        understood.add("change")
    return conditions, understood


def plan_research(
    text: str, *, prior: dict | None = None, run_spec: dict | None = None,
    chart_context: dict | None = None, today: date | None = None,
    focus_symbol: str | None = None, focus_range: dict | None = None,
) -> dict:
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    old = (prior or {}).get("spec") or {}
    text = text.strip().translate(str.maketrans("％Ｋｋ", "%Kk"))
    normalized = _number_words(text)
    if run_spec is not None:
        return {"action": "daily", "spec": run_spec, "use_snapshot": bool(prior), "rules_confirmed": True}
    symbols = get_symbols(text)
    main_symbol = symbols[0] if symbols else focus_symbol or old.get("symbol", "")
    date_range = parse_range(normalized, today)
    previous_range = _range_in(old)
    if focus_symbol and (main_symbol == focus_symbol or _COMPARE.search(text)):
        previous_range = focus_range or {}
    selected_range = False
    if chart_context and (not symbols or main_symbol == old.get("symbol")):
        selected = chart_context.get("date")
        start = chart_context.get("start_date") or selected
        end = chart_context.get("end_date") or selected
        if isinstance(start, str) and isinstance(end, str) and not date_range:
            date_range = {"start_date": start, "end_date": end}
            selected_range = True
    if re.search(r"市盈率|市净率|估值", text) and main_symbol and not _STRATEGY.search(text):
        if date_range:
            return {"action": "needs_fundamentals", "symbol": main_symbol, "range": date_range}
        if not _TECH.search(text):
            return {"action": "valuation", "symbols": symbols or [main_symbol]}
    if re.search(r"(?:提醒|通知)(?:我)?", text) and re.search(r"跌|涨|低于|高于|价格", text):
        if re.search(r"不要|不想|别(?:再|发|设置|提醒)|只想知道|怎么设置|如何设置|不提醒", text):
            return {"action": "explain_reminder"}
        if re.search(r"\d+\s*分钟|小时内|盘中从高点|过去.*跌|从开盘|较开盘", normalized):
            return {"action": "missing", "summary": "这个条件需要区间内涨跌数据。当前可设置股价阈值或相对上一交易日收盘的涨跌幅提醒。",
                    "spec": {"symbol": main_symbol}, "missing": ["所请求的盘中变化口径"]}
        return {"action": "reminder", "symbol": main_symbol}
    if re.search(r"(?:记入|录入|记下|添加)(?:.{0,15})(?:持仓|账本)|(?:我)?(?:有|持有)(?:.{0,12})(?:一手|\d+\s*(?:股|手))", text):
        return {"action": "holding", "symbol": main_symbol}
    if re.search(r"我(?:的|账户|有哪些).{0,15}(?:持仓|仓位|账本|集中|风险)|^(?:看|查看|分析)?(?:持仓|仓位)(?:.{0,6})$", text):
        return {"action": "portfolio"}
    if _MARKET.search(text) and not symbols:
        return {"action": "market"}
    if _COMPARE.search(text) and main_symbol and not _STRATEGY.search(text):
        previous = focus_symbol or old.get("symbol")
        if len(symbols) == 1 and previous and symbols[0] != previous:
            symbols.insert(0, previous)
        if len(symbols) >= 2:
            return {"action": "compare", "symbols": symbols[:5], "range": date_range or previous_range or {"recent_bars": 120}}
        return {"action": "missing", "summary": "还想比较哪只股票？给出名称或代码，我会使用同一日期区间。",
                "spec": {"symbol": main_symbol, **(date_range or previous_range)}, "missing": ["比较标的"]}
    if prior and (not symbols or main_symbol == old.get("symbol")) and (
        not date_range or selected_range
    ) and re.search(r"(?:为什么|为何|依据|怎么算|怎么计算|第\s*[一二两三四五六七八九十\d]+\s*(?:笔|次)|基准指)", text) and not _STRATEGY.search(text) and not re.search(r"新闻|公告", text):
        return {"action": "evidence"}
    if re.search(r"新闻|公告|发生了什么|消息", text) and main_symbol and not _STRATEGY.search(text):
        return {"action": "events", "symbol": main_symbol, "range": date_range or previous_range,
                "disclosure": "公告" in text}
    if main_symbol and re.search(r"基本(?:信息|资料|情况)|公司(?:简介|概况)|哪个(?:行业|交易所)|什么行业|所属行业|上市(?:日期|时间|地点)|(?:何时|什么时候|哪年|哪天|在哪(?:里)?|哪儿)上市", text):
        return {"action": "stock_profile", "symbol": main_symbol}
    if re.search(r"是什么|什么意思|什么是|怎么理解|怎么计算|怎么算", text) and not symbols and not date_range:
        return {"action": "explain"}
    if (_STRATEGY.search(normalized)
            or (old.get("conditions") and re.search(r"改成|换成|按这个|就按|跑一下|执行|开盘|收盘卖", text))):
        if len(symbols) > 1:
            return {"action": "missing", "summary": "当前策略模拟逐只股票运行。请选一只开始。两只股票的实际走势仍可用同一日期区间比较。",
                    "spec": {**(date_range or previous_range)}, "missing": ["同时对多个标的运行策略"]}
        if not main_symbol:
            return {"action": "missing", "summary": "想在哪只股票上检验这个想法？给我股票名或六位代码，我会继续整理信号。"}
        gaps = _UNSUPPORTED_SIGNAL.search(text)
        if gaps:
            return {"action": "missing", "summary": f"这个想法需要「{gaps[0]}」相关数据或计算。当前可验证的是单只 A 股日频价量条件。", "missing": [gaps[0]], "spec": old}
        if re.search(r"(?:第\s*[2-9]|第\s*\d{2,})\s*(?:个)?(?:交易日|天|日)(?:的)?\s*(?:开盘|收盘)?\s*(?:才|再)?买", normalized):
            return {"action": "missing", "summary": "当前模拟在信号后的下一交易日开盘尝试入场。你指定了延后入场，可以先查看信号分布。",
                    "spec": {"symbol": main_symbol, **(date_range or previous_range)}, "missing": ["延迟多日的入场时点"]}
        split = re.split(r"(?:买入|开仓|入场)[，,。；;]\s*(?:在|若|如果|当)?", normalized, maxsplit=1)
        conditions, understood = _conditions(split[0])
        exits, _ = _conditions(split[1]) if len(split) > 1 and re.search(r"离场|卖出|退出|清仓", split[1]) else ([], set())
        if re.search(r"放量|量能", text) and "volume" not in understood and not old.get("conditions"):
            return {"action": "missing", "summary": "你怎样定义放量和突破？例如收盘超过此前 20 个交易日最高价，成交量超过此前 5 日均量的 1.5 倍。", "missing": ["放量阈值与回看窗口", "突破条件"], "spec": {"symbol": main_symbol, **(date_range or previous_range)}}
        if re.search(r"止损|止盈|涨停|跌停|收盘前|当天|当日|连续\s*\d+|【", text) or (
            len(split) > 1 and re.search(r"卖出|离场|退出|清仓", split[1])
            and not exits and not re.search(r"持有|持满|第\s*\d|止损|止盈", split[1])
        ):
            return {"action": "needs_rules", "symbol": main_symbol, "range": date_range or previous_range, "spec": old}
        if exits and re.search(r"或|并且|且|再加", split[1]):
            return {"action": "needs_rules", "symbol": main_symbol, "range": date_range or previous_range, "spec": old}
        linked = re.split(r"并且|而且|同时|以及|(?<!而)且", split[0])
        if len(linked) > 1 and any(not _conditions(clause)[0] for clause in linked):
            return {"action": "needs_rules", "symbol": main_symbol, "range": date_range or previous_range, "spec": old}
        if combined := re.search(r"或者|(?<!\d)或(?!者)", split[0]):
            if len(conditions) < 2 or re.search(r"并且|同时|且", split[0]):
                return {"action": "needs_rules", "symbol": main_symbol, "range": date_range or previous_range, "spec": old}
        if not conditions and not old.get("conditions"):
            return {"action": "needs_rules", "symbol": main_symbol, "range": date_range or previous_range, "spec": old}
        spec = {**old, "symbol": main_symbol, "conditions": conditions or old["conditions"]}
        if conditions:
            spec["combine"] = "any" if combined else "all"
        if exits:
            spec["exit_conditions"] = exits
            spec["hold_days"] = None
        if date_range:
            spec = {key: value for key, value in spec.items() if key not in ("start_date", "end_date", "recent_bars")}
        spec.update(date_range or previous_range or {"recent_bars": 240})
        hold = re.search(r"(?:持有|持满|拿|持仓)\s*(\d+)\s*(?:个)?(?:交易日|日|天)", normalized)
        position = re.search(r"(?:仓位|本金的?)\s*(?:为|改成|用|只用)?\s*(\d+(?:\.\d+)?)\s*%|(\d+(?:\.\d+)?)\s*%\s*(?:的)?仓位", normalized)
        capital = re.search(r"(?:初始资金|本金)\s*(?:为|是|用|设为)?\s*(\d+(?:\.\d+)?)\s*(万)?", normalized)
        variant = re.search(r"(?:量能|放量|门槛|倍数).{0,9}改(?:成|为)\s*(\d+(?:\.\d+)?)\s*倍", normalized)
        if variant:
            if not any(item["kind"] == "volume_ratio" for item in spec["conditions"]):
                return {"action": "missing", "summary": "上一条策略没有量能倍数。请指定想改哪条条件。", "spec": old}
            spec["conditions"] = [{**item, "multiplier": float(variant[1])} if item["kind"] == "volume_ratio" else item for item in spec["conditions"]]
        if hold:
            spec["hold_days"] = int(hold[1])
        observe = re.search(r"(?:之后|以后|随后|后|接下来)\s*(\d+)\s*(?:个)?(?:交易日|天|日)", normalized)
        if observe and not hold:
            spec["hold_days"] = int(observe[1])
        if position:
            spec["position_pct"] = float(position[1] or position[2])
        if capital:
            spec["initial_capital"] = float(capital[1]) * (10000 if capital[2] else 1)
        if "收盘卖" in text:
            spec["exit_at"] = "close"
        if "开盘卖" in text:
            spec["exit_at"] = "open"
        if re.search(r"同日买|当天买|收盘买", text):
            return {"action": "missing", "summary": "用当日收盘确定信号时，下一交易日开盘才可模拟进场。请选择这个成交时点。", "spec": spec}
        if _SIMULATION.search(normalized) or old.get("mode") == "strategy":
            if old.get("mode") != "strategy":
                # The event engine normalizes a superset of fields. Its unused
                # trading defaults never become previously agreed strategy rules.
                for key, explicit in (("position_pct", position), ("initial_capital", capital), ("hold_days", hold or exits),
                                      ("exit_at", re.search(r"收盘卖|开盘卖", text))):
                    if not explicit:
                        spec.pop(key, None)
            spec["mode"] = "strategy"
            if not spec.get("hold_days") and not spec.get("exit_conditions"):
                return {"action": "strategy_draft", "spec": spec, "missing": ["持有期或退出条件"]}
            return {"action": "strategy_draft", "spec": spec, "use_snapshot": bool(prior and not date_range)}
        spec["mode"] = "event"
        return {"action": "daily", "spec": spec, "use_snapshot": bool(prior and (not date_range or selected_range)),
                "allow_frozen_slice": selected_range}
    if re.search(r"\d+\s*分钟|分时|逐笔|周[Kk]|月[Kk]|周线|月线|不复权|后复权|港股|美股|沪深\s*300|上证指数", text) and (_TECH.search(text) or symbols):
        return {"action": "missing", "summary": "当前区间看板使用单只 A 股的前复权日 K。这次请求的粒度、复权或标的需要相应数据。",
                "spec": {"symbol": main_symbol, **date_range}, "missing": ["对应市场、频率或复权的行情"]}
    if re.search(r"毛利率|净利润|营收|销量|季报|财报|资产负债|市盈率|市净率|估值", text) and not _TECH.search(text):
        if main_symbol and not re.search(r"毛利率|销量|资产负债|市盈率|市净率|估值", text):
            return {"action": "financials", "symbols": symbols or [main_symbol], "range": date_range,
                    "period_basis": not bool(re.search(r"披露|公布|发布日期", text))}
        return {"action": "needs_fundamentals", "symbol": main_symbol, "range": date_range}
    if main_symbol and (bool(symbols) or _TECH.search(text) or date_range or _RANGE_WORDS.search(text) or re.search(r"怎么样|表现|分析|技术面|看看|查一下|股价|行情|涨跌|涨幅|跌幅|涨了|跌了", text)):
        windows = [int(value) for value in re.findall(r"(\d+)\s*日均线", normalized)]
        spec = {"mode": "chart", "symbol": main_symbol, "ma_windows": windows or old.get("ma_windows") or [5, 20, 60]}
        return {"action": "daily", "spec": {**spec, **(date_range or previous_range or {"recent_bars": 120})},
                "use_snapshot": selected_range, "allow_frozen_slice": selected_range,
                "analyze_cause": bool(re.search(r"为什么|为何|原因", text))}
    if _TECH.search(text) or date_range:
        return {"action": "needs_symbol", "range": date_range}
    return {"action": "open", "symbol": main_symbol, "range": previous_range} if main_symbol else {"action": "open"}


def explain_concept(text: str) -> dict[str, Any]:
    if "回撤" in text:
        return {"title": "回撤", "summary": "回撤衡量净值从此前峰值下跌了多少。示例从峰值 110 降到 99，回撤为 10%。",
                "example": [{"date": "第 1 日", "value": 100}, {"date": "第 2 日", "value": 110}, {"date": "第 3 日", "value": 99}, {"date": "第 4 日", "value": 105}],
                "formula": "回撤 = 当前净值 ÷ 此前最高净值 − 1", "source": "假设数据"}
    if any(word in text for word in ("市盈率", "PE", "估值", "利润")):
        return {"title": "市盈率与盈利", "summary": "市盈率用股价除以每股收益。每股收益为负时，算出的负值很难用于比较估值。利润和股价也可能分别反映已发生的经营结果和市场对未来的预期。",
                "example": [{"项目": "假设股价", "数值": 20}, {"项目": "假设每股收益", "数值": 2}, {"项目": "对应市盈率", "数值": 10}],
                "formula": "市盈率 = 股价 ÷ 每股收益", "source": "假设数据"}
    if re.search(r"均线|K线|成交量", text, re.I):
        return {"title": "价格与成交量", "summary": "日 K 用开盘、最高、最低、收盘四个价格记录一天的行情。均线取截至当日的 N 个收盘价的平均值。",
                "example": [{"项目": k, "数值": v} for k, v in zip(("开盘", "最高", "最低", "收盘"), (10, 12, 9, 11))],
                "formula": "N 日均线 = 最近 N 个有效收盘价之和 ÷ N", "source": "假设数据"}
    return {}
