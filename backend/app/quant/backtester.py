from __future__ import annotations

import math
from typing import Any
import numpy as np
import pandas as pd

from app.data.market_data import get_limit_pct
from app.quant.indicators import compute_indicators


STRATEGY_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "dual_ma",
        "name": "双均线趋势跟踪",
        "category": "趋势跟踪",
        "description": "短期均线上穿长期均线金叉买入，下穿死叉卖出，适合趋势性强的行业龙头。",
        "default_params": {"fast_window": 5, "slow_window": 20, "stop_loss_pct": 0.08},
    },
    {
        "id": "macd_volume",
        "name": "MACD 金叉量价共振",
        "category": "动量突破",
        "description": "MACD 金叉且成交量放大（量比>1.2）时介入，MACD 死叉或触发止损离场。",
        "default_params": {"vol_ratio_min": 1.2, "stop_loss_pct": 0.07, "take_profit_pct": 0.18},
    },
    {
        "id": "boll_reversion",
        "name": "布林带均值回归",
        "category": "波段反转",
        "description": "股价回踩布林带下轨且 RSI<35 时分批低吸，反弹至上轨或中轨上方获利了结。",
        "default_params": {"rsi_buy": 35, "rsi_sell": 70, "stop_loss_pct": 0.08},
    },
    {
        "id": "rsi_trend",
        "name": "多头趋势 + RSI 回踩",
        "category": "多因子波段",
        "description": "仅在股价站上60日牛熊线时，等待 RSI 回踩至低位介入，兼顾胜率与回撤控制。",
        "default_params": {"trend_ma": 60, "rsi_entry": 42, "rsi_exit": 72, "stop_loss_pct": 0.08},
    },
]


def run_ashare_backtest(
    df: pd.DataFrame,
    symbol: str,
    stock_name: str,
    strategy_id: str,
    params: dict[str, Any] | None = None,
    initial_capital: float = 100_000.0,
    commission_rate: float = 0.00025,
    stamp_duty_rate: float = 0.0005,
    slippage_pct: float = 0.001,
) -> dict[str, Any]:
    """
    Event-driven China A-share compliant backtest engine:
    - Enforces T+1 settlement (cannot sell shares bought on the same day)
    - Enforces A-share daily price limits (blocks buying on limit-up, blocks selling on limit-down)
    - Enforces 100-share lot size
    - Applies commission (min 5 CNY) + stamp duty on sells + slippage
    - Zero look-ahead bias: signals computed on day t-1 close, executed on day t open/close
    """
    if strategy_id not in {strategy["id"] for strategy in STRATEGY_TEMPLATES}:
        raise ValueError(f"未支持的策略编号：{strategy_id}")
    if df.empty or len(df) < 30:
        raise ValueError("历史 K 线数据不足（至少需要 30 个交易日）")

    p = dict(params or {})
    ind = compute_indicators(df).reset_index(drop=True)

    # Custom MA windows for dual_ma
    fast_w = int(p.get("fast_window", 5))
    slow_w = int(p.get("slow_window", 20))
    ind["fast_ma"] = ind["close"].rolling(window=fast_w, min_periods=1).mean()
    ind["slow_ma"] = ind["close"].rolling(window=slow_w, min_periods=1).mean()

    limit_pct = get_limit_pct(symbol, stock_name)
    stop_loss_pct = float(p.get("stop_loss_pct", 0.08))
    take_profit_pct = float(p.get("take_profit_pct", 0.25))

    cash = float(initial_capital)
    shares = 0
    buy_date_str = ""
    avg_cost = 0.0
    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    daily_returns: list[float] = []

    first_close = float(ind.iloc[0]["close"])
    peak_equity = initial_capital
    max_drawdown = 0.0
    prev_equity = initial_capital

    for i in range(1, len(ind)):
        prev_row = ind.iloc[i - 1]
        row = ind.iloc[i]
        date_str = str(row["date"])
        open_px = float(row["open"])
        close_px = float(row["close"])
        high_px = float(row["high"])
        low_px = float(row["low"])
        prev_close = float(prev_row["close"])

        # Detect limit-up / limit-down lock (一字板)
        is_limit_up_locked = (low_px >= prev_close * (1.0 + limit_pct - 0.002)) and (high_px == low_px)
        is_limit_down_locked = (high_px <= prev_close * (1.0 - limit_pct + 0.002)) and (high_px == low_px)

        # Signal strictly from prev_row (no look-ahead bias)
        buy_signal = False
        sell_signal = False
        signal_reason = ""

        if strategy_id == "dual_ma":
            if i >= 2:
                prev2 = ind.iloc[i - 2]
                if prev2["fast_ma"] <= prev2["slow_ma"] and prev_row["fast_ma"] > prev_row["slow_ma"]:
                    buy_signal = True
                    signal_reason = f"MA{fast_w}上穿MA{slow_w}金叉"
                elif prev2["fast_ma"] >= prev2["slow_ma"] and prev_row["fast_ma"] < prev_row["slow_ma"]:
                    sell_signal = True
                    signal_reason = f"MA{fast_w}下穿MA{slow_w}死叉"

        elif strategy_id == "macd_volume":
            vol_min = float(p.get("vol_ratio_min", 1.2))
            if i >= 2:
                prev2 = ind.iloc[i - 2]
                macd_cross_up = prev2["macd_dif"] <= prev2["macd_dea"] and prev_row["macd_dif"] > prev_row["macd_dea"]
                macd_cross_down = prev2["macd_dif"] >= prev2["macd_dea"] and prev_row["macd_dif"] < prev_row["macd_dea"]
                if macd_cross_up and float(prev_row["vol_ratio5"]) >= vol_min:
                    buy_signal = True
                    signal_reason = f"MACD金叉+放量(量比{prev_row['vol_ratio5']:.2f})"
                elif macd_cross_down:
                    sell_signal = True
                    signal_reason = "MACD死叉离场"

        elif strategy_id == "boll_reversion":
            rsi_buy = float(p.get("rsi_buy", 35))
            rsi_sell = float(p.get("rsi_sell", 70))
            if float(prev_row["close"]) <= float(prev_row["boll_lower"]) * 1.01 and float(prev_row["rsi14"]) <= rsi_buy:
                buy_signal = True
                signal_reason = f"回踩布林下轨且RSI={prev_row['rsi14']:.1f}"
            elif float(prev_row["close"]) >= float(prev_row["boll_upper"]) * 0.99 or float(prev_row["rsi14"]) >= rsi_sell:
                sell_signal = True
                signal_reason = f"触及布林上轨或RSI={prev_row['rsi14']:.1f}"

        elif strategy_id == "rsi_trend":
            rsi_entry = float(p.get("rsi_entry", 42))
            rsi_exit = float(p.get("rsi_exit", 72))
            if float(prev_row["close"]) > float(prev_row["ma60"]) and float(prev_row["rsi14"]) <= rsi_entry:
                buy_signal = True
                signal_reason = f"站稳MA60且RSI回踩至{prev_row['rsi14']:.1f}"
            elif float(prev_row["rsi14"]) >= rsi_exit or float(prev_row["close"]) < float(prev_row["ma60"]) * 0.97:
                sell_signal = True
                signal_reason = "RSI高位止盈或跌破MA60趋势线"

        # Risk stop-loss / take-profit check on held position (A-share T+1 respected)
        can_sell_today = shares > 0 and buy_date_str != date_str and not is_limit_down_locked
        if can_sell_today and avg_cost > 0:
            unrealized = (open_px / avg_cost) - 1.0
            if unrealized <= -stop_loss_pct:
                sell_signal = True
                signal_reason = f"触发硬止损({unrealized*100:.1f}%)"
            elif unrealized >= take_profit_pct:
                sell_signal = True
                signal_reason = f"触发止盈({unrealized*100:.1f}%)"

        # Execute SELL
        if sell_signal and can_sell_today:
            exec_px = round(open_px * (1.0 - slippage_pct), 2)
            gross = shares * exec_px
            comm = max(5.0, round(gross * commission_rate, 2))
            stamp = round(gross * stamp_duty_rate, 2)
            net_proceeds = gross - comm - stamp
            pnl = net_proceeds - (shares * avg_cost)
            pnl_pct = (exec_px / avg_cost - 1.0) * 100.0 if avg_cost > 0 else 0.0

            cash += net_proceeds
            trades.append(
                {
                    "date": date_str,
                    "side": "SELL",
                    "price": exec_px,
                    "quantity": shares,
                    "amount": round(gross, 2),
                    "fee": round(comm + stamp, 2),
                    "pnl": round(pnl, 2),
                    "pnl_pct": round(pnl_pct, 2),
                    "reason": signal_reason,
                }
            )
            shares = 0
            avg_cost = 0.0
            buy_date_str = ""

        # Execute BUY (respect 100-share lot & not limit-up locked)
        elif buy_signal and shares == 0 and not is_limit_up_locked:
            exec_px = round(open_px * (1.0 + slippage_pct), 2)
            max_lots = int((cash * 0.98) // (exec_px * 100))
            qty = max_lots * 100
            if qty >= 100:
                gross = qty * exec_px
                comm = max(5.0, round(gross * commission_rate, 2))
                total_cost = gross + comm
                if total_cost <= cash:
                    cash -= total_cost
                    shares = qty
                    avg_cost = total_cost / qty
                    buy_date_str = date_str
                    trades.append(
                        {
                            "date": date_str,
                            "side": "BUY",
                            "price": exec_px,
                            "quantity": qty,
                            "amount": round(gross, 2),
                            "fee": round(comm, 2),
                            "pnl": None,
                            "pnl_pct": None,
                            "reason": signal_reason,
                        }
                    )

        # Daily mark-to-market
        equity = cash + shares * close_px
        peak_equity = max(peak_equity, equity)
        dd = (peak_equity - equity) / peak_equity if peak_equity > 0 else 0.0
        max_drawdown = max(max_drawdown, dd)

        daily_ret = (equity / prev_equity - 1.0) if prev_equity > 0 else 0.0
        daily_returns.append(daily_ret)
        prev_equity = equity

        bench_equity = initial_capital * (close_px / first_close)
        equity_curve.append(
            {
                "date": date_str,
                "equity": round(equity, 2),
                "benchmark": round(bench_equity, 2),
                "return_pct": round((equity / initial_capital - 1.0) * 100.0, 2),
                "benchmark_pct": round((close_px / first_close - 1.0) * 100.0, 2),
                "drawdown_pct": round(-dd * 100.0, 2),
            }
        )

    final_equity = equity_curve[-1]["equity"] if equity_curve else initial_capital
    total_return_pct = (final_equity / initial_capital - 1.0) * 100.0
    n_days = max(1, len(equity_curve))
    annual_return_pct = ((final_equity / initial_capital) ** (252.0 / n_days) - 1.0) * 100.0
    benchmark_return_pct = (float(ind.iloc[-1]["close"]) / first_close - 1.0) * 100.0

    # Sharpe ratio (rf = 2% annual)
    arr = np.array(daily_returns, dtype=float)
    std = float(np.std(arr))
    if std > 1e-9:
        sharpe = (float(np.mean(arr)) - 0.02 / 252.0) / std * math.sqrt(252.0)
    else:
        sharpe = 0.0

    sell_trades = [t for t in trades if t["side"] == "SELL"]
    wins = [t["pnl"] for t in sell_trades if (t["pnl"] or 0) > 0]
    losses = [abs(t["pnl"]) for t in sell_trades if (t["pnl"] or 0) <= 0]
    win_rate_pct = (len(wins) / len(sell_trades) * 100.0) if sell_trades else 0.0
    avg_win = float(np.mean(wins)) if wins else 0.0
    avg_loss = float(np.mean(losses)) if losses else 0.0
    profit_loss_ratio = (avg_win / avg_loss) if avg_loss > 0 else (avg_win if avg_win > 0 else 0.0)

    return {
        "symbol": symbol,
        "stock_name": stock_name,
        "strategy_id": strategy_id,
        "start_date": str(ind.iloc[0]["date"]),
        "end_date": str(ind.iloc[-1]["date"]),
        "initial_capital": initial_capital,
        "final_equity": round(final_equity, 2),
        "total_return_pct": round(total_return_pct, 2),
        "annual_return_pct": round(annual_return_pct, 2),
        "benchmark_return_pct": round(benchmark_return_pct, 2),
        "max_drawdown_pct": round(max_drawdown * 100.0, 2),
        "sharpe_ratio": round(sharpe, 2),
        "win_rate_pct": round(win_rate_pct, 1),
        "profit_loss_ratio": round(profit_loss_ratio, 2),
        "total_trades": len(trades),
        "equity_curve": equity_curve,
        "trades": trades,
    }
