"""Signal evidence at the close and forward outcomes kept on separate paths."""
from __future__ import annotations

from bisect import bisect_right
from operator import ge, gt, le, lt
from statistics import mean, median

import pandas as pd

from app.quant.daily_rules import Comparison, ConstantOperand, DailySpec, lookback


def _finite(value):
    return None if pd.isna(value) else float(value)


def _operand(frame, operand):
    if isinstance(operand, ConstantOperand):
        return pd.Series(operand.value, index=frame.index), str(operand.value)
    series = frame[operand.field].shift(operand.lag)
    if operand.aggregate != "value":
        series = series.rolling(operand.window).agg(operand.aggregate)
    labels = {"open": "开盘", "high": "最高", "low": "最低", "close": "收盘", "volume": "成交量"}
    text = labels[operand.field]
    if operand.aggregate != "value":
        stat = {"mean": "均值", "max": "最大值", "min": "最小值"}[operand.aggregate]
        text += f"{operand.window}日{stat}"
    if operand.lag:
        text += f"（滞后{operand.lag}日）"
    if operand.multiplier != 1:
        text += f"×{operand.multiplier:g}"
    return series * operand.multiplier, text


def _evaluate(frame, rule):
    close = frame["close"]
    kind = rule.kind
    op = "gt"
    if isinstance(rule, Comparison):
        left, llabel = _operand(frame, rule.left)
        right, rlabel = _operand(frame, rule.right)
        op = rule.op
        symbol = {"gt": ">", "gte": "≥", "lt": "<", "lte": "≤",
                  "cross_up": "上穿", "cross_down": "下穿"}[op]
        label = f"{llabel} {symbol} {rlabel}"
    elif kind in ("breakout", "breakdown"):
        left = close
        if kind == "breakout":
            right = frame["high"].shift(1).rolling(rule.window).max()
            label = f"收盘价 > 此前{rule.window}日最高价"
        else:
            right = frame["low"].shift(1).rolling(rule.window).min()
            label = f"收盘价 < 此前{rule.window}日最低价"
            op = "lt"
    elif kind == "volume_ratio":
        left = frame["volume"]
        right = left.shift(1).rolling(rule.window).mean() * rule.multiplier
        label = f"成交量 > 此前{rule.window}日均量 × {rule.multiplier:g}"
    elif kind.startswith("ma_cross"):
        left, right = close.rolling(rule.fast).mean(), close.rolling(rule.slow).mean()
        op = "cross_up" if kind.endswith("up") else "cross_down"
        label = f"MA{rule.fast} {'上穿' if op == 'cross_up' else '下穿'} MA{rule.slow}"
    elif kind in ("above_ma", "below_ma"):
        left, right = close, close.rolling(rule.window).mean()
        op = "gt" if kind == "above_ma" else "lt"
        label = f"收盘价 {'>' if op == 'gt' else '<'} MA{rule.window}"
    else:
        left = (close / close.shift(rule.window) - 1) * 100
        right = pd.Series(rule.threshold_pct, index=frame.index)
        op = "gt" if kind == "return_above" else "lt"
        label = f"{rule.window}日涨跌幅 {'>' if op == 'gt' else '<'} {rule.threshold_pct:g}%"
    valid = left.notna() & right.notna()
    if op in ("cross_up", "cross_down"):
        lprev, rprev = left.shift(1), right.shift(1)
        valid &= lprev.notna() & rprev.notna()
        hit = ((left > right) & (lprev <= rprev) if op == "cross_up"
               else (left < right) & (lprev >= rprev))
    else:
        hit = {"gt": gt, "gte": ge, "lt": lt, "lte": le}[op](left, right)
    evidence = []
    for i, (a, b, ok, match) in enumerate(zip(left, right, valid, hit)):
        row = {"kind": kind, "label": label, "left": _finite(a), "right": _finite(b),
               "hit": bool(match) if ok else None}
        if op in ("cross_up", "cross_down"):
            row.update(previous_left=_finite(lprev.iat[i]), previous_right=_finite(rprev.iat[i]))
        evidence.append(row)
    return evidence, label


def _gap_mask(frame, lookback_days, gaps):
    # Only gaps strictly after the oldest required bar and through this date matter.
    dates = frame["date"].tolist()
    if not gaps or not lookback_days:
        return [False] * len(dates)
    gap_counts = [bisect_right(gaps, day) for day in dates]
    return [gap_counts[i] != gap_counts[max(0, i - lookback_days)] for i in range(len(dates))]


def condition_rows(frame, first, rules, combine, volume_unit, gaps):
    evidence = [_evaluate(frame, rule) for rule in rules]
    for rule, (column, _) in zip(rules, evidence):
        for cell, gap in zip(column, _gap_mask(frame, lookback(rule), gaps)):
            if gap:
                cell.update(hit=None, left=None, right=None, reason="滚动窗口跨越缺失的交易日")
    if volume_unit != "股":
        for rule, (column, _) in zip(rules, evidence):
            if not isinstance(rule, Comparison):
                continue
            operands = (rule.left, rule.right)
            if any(getattr(o, "field", None) == "volume" for o in operands) and any(isinstance(o, ConstantOperand) for o in operands):
                for cell in column:
                    cell.update(hit=None, reason="原始成交量单位未记录，无法核对绝对股数")
    rows, counts = [], []
    for column, label in evidence:
        visible = column[first:]
        counts.append({"label": label, "count": sum(row["hit"] is True for row in visible),
                       "evaluable": sum(row["hit"] is not None for row in visible)})
    for i in range(first, len(frame)):
        conditions = [items[i] for items, _ in evidence]
        hits = [entry["hit"] for entry in conditions]
        if not hits:
            hit = False
        elif combine == "all":
            hit = False if False in hits else (None if None in hits else True)
        else:
            hit = True if True in hits else (None if None in hits else False)
        rows.append({"date": frame["date"].iat[i], "hit": hit, "conditions": conditions})
    return rows, counts


def visible_bars(frame, first, spec: DailySpec, gaps):
    if first >= len(frame):
        return []
    visible = frame.copy()
    for window in spec.ma_windows:
        visible[f"ma{window}"] = frame["close"].rolling(window).mean().mask(_gap_mask(frame, window - 1, gaps))
    visible["pct_chg"] = frame["close"].pct_change(fill_method=None).mask(_gap_mask(frame, 1, gaps)) * 100
    return [{k: (v if k == "date" else _finite(v)) for k, v in row.items()}
            for row in visible.iloc[first:].to_dict(orient="records")]


def distribution(values):
    if not values:
        return dict(count=0, mean_pct=None, median_pct=None, min_pct=None, max_pct=None, win_rate_pct=None)
    return {"count": len(values), "mean_pct": round(mean(values), 6), "median_pct": round(median(values), 6),
            "min_pct": min(values), "max_pct": max(values), "win_rate_pct": round(100 * sum(v > 0 for v in values) / len(values), 6)}


def event_study(bars, checks, count, hold, gaps):
    samples, baseline = [], []
    complete_windows = []
    for i, row in enumerate(checks):
        if row["hit"] is None:
            continue
        exit_i = i + hold
        entry = bars[i + 1] if i + 1 < len(bars) else None
        exit_bar = bars[exit_i] if exit_i < len(bars) else None
        status, outcome = "incomplete", None
        if exit_bar:
            if bisect_right(gaps, row["date"]) < bisect_right(gaps, exit_bar["date"]):
                status = "gap"
            else:
                status = "complete"
                outcome = round((exit_bar["close"] / entry["open"] - 1) * 100, 6)
        sample = {"date": row["date"], "entry_date": entry["date"] if entry else None,
                  "exit_date": exit_bar["date"] if exit_bar else None, "return_pct": outcome,
                  "status": status, "overlap": False}
        if row["hit"]:
            samples.append(sample)
            if status == "complete":
                if complete_windows and complete_windows[-1][0] >= i + 1:
                    complete_windows[-1][1]["overlap"] = sample["overlap"] = True
                complete_windows.append((exit_i, sample))
        else:
            baseline.append(sample)
    observed = [s["return_pct"] for s in samples if s["return_pct"] is not None]
    return {"hold_days": hold, "signal_count": len(samples), "complete_count": len(observed),
            "incomplete_count": len(samples) - len(observed), "overlap_count": sum(s["overlap"] for s in samples),
            "gap_count": sum(s["status"] == "gap" for s in samples), "condition_counts": count,
            "samples": samples, "baseline_samples": baseline, "distribution": distribution(observed),
            "baseline_distribution": distribution([s["return_pct"] for s in baseline if s["status"] == "complete"]),
            "basis": "下一根开盘至第 N 根收盘，不含费用。普通日期为同区间内可判定且未命中的日期，缺数及未满期不计入分布。"}
