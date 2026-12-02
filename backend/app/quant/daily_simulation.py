"""Single-position daily simulation with explicit open and close phases."""
from __future__ import annotations

from bisect import bisect_right
from decimal import Decimal, ROUND_HALF_UP

from app.data.market_data import get_limit_pct


def money(value) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _band(symbol, day, previous):
    width = get_limit_pct(symbol)
    if symbol.startswith(("300", "301")) and day < "2020-08-24":
        width = 0.1
    return money(previous * (1 - width)), money(previous * (1 + width))


def _commission(gross, spec):
    return money(max(spec.min_commission, gross * spec.commission_rate))


def _position_size(budget, price, spec):
    # Size after reserving both proportional and minimum commission.
    available = min(budget - spec.min_commission, budget / (1 + spec.commission_rate))
    quantity = max(0, int(available / price) // 100 * 100)
    if spec.symbol.startswith(("688", "689")) and quantity < 200:
        return 0
    return quantity


def simulate(bars, entries, exits, spec, gaps):
    cash = spec.initial_capital
    shares = 0
    entry_i = -1
    buy_signal = None
    entry_signal = None
    exit_signal = None
    cost = 0.0
    trades, unfilled, curve = [], [], []
    peak, max_dd = cash, 0.0
    peak_date = bars[0]["date"] if bars else None
    drawdown_peak = drawdown_trough = None
    for i, bar in enumerate(bars):
        day = bar["date"]
        prev = bars[i - 1] if i else bar
        lower, upper = _band(spec.symbol, day, prev["close"])
        gap = bisect_right(gaps, prev["date"]) < bisect_right(gaps, day)

        # The buy decision reads only today's opening quote and prior observations.
        if buy_signal:
            quote = bar["open"]
            reason = None
            px = max(0.01, min(upper, money(quote * (1 + spec.slippage_pct))))
            qty = _position_size(cash * spec.position_pct / 100, px, spec)
            if gap:
                reason = "信号后首个市场交易日缺少有效行情，取消入场"
            elif money(quote) >= upper:
                reason = "开盘达到模拟涨停价，委托未成交"
            elif money(quote) < lower:
                reason = "开盘低于模拟跌停价，缺少当日可核对的限价"
            elif not qty:
                reason = "仓位预算不足最小买入量及手续费"
            if reason:
                unfilled.append({"date": day, "signal_date": buy_signal, "side": "BUY", "reason": reason})
            else:
                budget = money(cash * spec.position_pct / 100)
                gross = money(qty * px)
                fee = _commission(gross, spec)
                cost = money(gross + fee)
                cash = money(cash - cost)
                shares, entry_i, entry_signal = qty, i, buy_signal
                trades.append({"date": day, "signal_date": buy_signal, "side": "BUY", "phase": "open",
                               "reference_price": quote, "price": px, "quantity": qty, "amount": gross,
                               "fee": fee, "commission": fee, "stamp_duty": 0, "pnl": None,
                               "previous_close": prev["close"], "reference_date": prev["date"],
                               "limit_up": upper, "limit_down": lower, "budget": budget,
                               "reason": "前一交易日收盘入场条件命中"})
            buy_signal = None

        holding_days = i - entry_i + 1 if shares else 0
        timed = bool(shares and spec.hold_days and holding_days >= spec.hold_days)
        if shares and (exit_signal or timed):
            phase = "open" if exit_signal else spec.exit_at
            reason = "前一收盘退出条件命中" if exit_signal else f"已到持有期第 {spec.hold_days} 个交易日"
            quote = bar[phase]
            # After a gap the price-limit base may be stale. A deferred exit
            # is retried on the next observable session with a reference close.
            block = None
            if i == entry_i:
                block = "买入当天受 T+1 约束，顺延退出"
            elif gap:
                block = "缺少前一市场交易日报价，顺延退出"
            elif money(quote) <= lower:
                block = "达到模拟跌停价，顺延退出"
            elif money(quote) > upper:
                block = "报价超出模拟涨停价，无法核对成交，顺延退出"
            if block:
                unfilled.append({"date": day, "signal_date": exit_signal or entry_signal, "side": "SELL", "reason": block})
            else:
                px = max(0.01, lower, money(quote * (1 - spec.slippage_pct)))
                gross = money(shares * px)
                commission, duty = _commission(gross, spec), money(gross * spec.stamp_duty_rate)
                fee = money(commission + duty)
                proceeds = money(gross - fee)
                pnl = money(proceeds - cost)
                cash = money(cash + proceeds)
                trades.append({"date": day, "signal_date": entry_signal, "exit_signal_date": exit_signal,
                               "side": "SELL", "phase": phase, "reference_price": quote,
                               "price": px, "quantity": shares, "amount": gross, "fee": fee,
                               "commission": commission, "stamp_duty": duty, "pnl": pnl,
                               "previous_close": prev["close"], "reference_date": prev["date"],
                               "limit_up": upper, "limit_down": lower,
                               "pnl_pct": round(pnl * 100 / cost, 6), "holding_days": holding_days, "reason": reason})
                shares, entry_signal, exit_signal = 0, None, None

        equity = money(cash + shares * bar["close"])
        if equity >= peak:
            peak, peak_date = equity, day
        dd = 100 * (1 - equity / peak)
        if dd > max_dd:
            max_dd, drawdown_peak, drawdown_trough = dd, peak_date, day
        ratio = bar["close"] / bars[0]["close"]
        curve.append({"date": day, "cash": cash, "quantity": shares, "equity": equity,
                      "benchmark": money(spec.initial_capital * ratio),
                      "return_pct": round(100 * (equity / spec.initial_capital - 1), 6),
                      "benchmark_pct": round(100 * (ratio - 1), 6), "drawdown_pct": round(-dd, 6)})
        if shares and exits[i]["hit"] and exit_signal is None:
            exit_signal = day
        if entries[i]["hit"]:
            if shares:
                unfilled.append({"date": day, "signal_date": day, "side": "BUY", "reason": "收盘时已有持仓，忽略重复入场信号"})
            else:
                buy_signal = day

    if buy_signal:
        unfilled.append({"date": buy_signal, "signal_date": buy_signal, "side": "BUY", "reason": "区间结束，尚无下一交易日开盘"})
    if exit_signal:
        unfilled.append({"date": bars[-1]["date"], "signal_date": exit_signal, "side": "SELL", "reason": "区间结束，尚无可执行的后续开盘"})
    closed = [trade for trade in trades if trade["side"] == "SELL"]
    metrics = {"initial_capital": spec.initial_capital, "final_equity": curve[-1]["equity"] if curve else None,
               "total_return_pct": curve[-1]["return_pct"] if curve else None,
               "benchmark_return_pct": curve[-1]["benchmark_pct"] if curve else None,
               "max_drawdown_pct": round(max_dd, 6) if curve else None,
               "drawdown_peak": drawdown_peak, "drawdown_trough": drawdown_trough,
               "closed_trades": len(closed), "total_trades": len(trades),
               "win_rate_pct": round(100 * sum(t["pnl"] > 0 for t in closed) / len(closed), 6) if closed else None,
               "total_fees": money(sum(t["fee"] for t in trades)), "open_quantity": shares,
               "open_signal_date": entry_signal, "ending_cash": cash}
    return {"metrics": metrics, "equity_curve": curve, "trades": trades, "unfilled": unfilled,
            "assumptions": [
                "入场信号在收盘确认，下个交易日开盘模拟买入。缺少该日行情时取消入场。",
                "按现金预算含佣金取整百股，科创板最低 200 股。已有持仓时忽略重复买入。",
                "买入日计为第 1 日。条件退出取下一交易日开盘；固定持有期退出按指定开盘或收盘。T+1 或跌停受阻顺延。",
                "信号与成交均使用冻结前复权日线；缺少未复权成交价、历史风险警示、上市初期特殊限幅与盘口队列，仅做近似撮合。",
                "按普通板块涨跌幅和前收盘价估计限价。涨停开盘不买、跌停报价不卖；滑点价格受模拟限价约束。",
                "佣金双边计收，印花税仅卖出，费率固定采用本次参数。未建模过户费、分红现金、市场冲击及交易排队。",
                "期末未卖出的头寸按末日收盘估值。基准为同期首日收盘归一化的标的价格，不扣费用。"]}
