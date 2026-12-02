"""Execute validated chart, event-study and simulation plans without a broker or LLM."""
from __future__ import annotations

import hashlib
import json

import pandas as pd

from app.data.daily_snapshot import load_snapshot, select_range
from app.quant.daily_rules import Comparison, ConstantOperand, DailySpec, RollingOperand
from app.quant.daily_signals import condition_rows, event_study, visible_bars
from app.quant.daily_simulation import simulate

ENGINE_VERSION = "daily-research/1"


def run_daily_research(spec: dict, frozen: dict | None = None) -> dict:
    rules = DailySpec.model_validate(spec)
    snapshot = load_snapshot(rules) if frozen is None else frozen
    history, first, metadata, warnings = select_range(rules, snapshot)
    frame = pd.DataFrame(history, columns=["date", "open", "high", "low", "close", "volume"])
    gaps = snapshot["missing_dates"]
    bars = visible_bars(frame, first, rules, gaps)
    entry, counts = condition_rows(frame, first, rules.conditions, rules.combine, metadata["volume_unit"], gaps)
    signals = [row for row in entry if row["hit"]]
    for rule in rules.conditions + rules.exit_conditions:
        if isinstance(rule, Comparison):
            operands = (rule.left, rule.right)
            if (any(isinstance(o, ConstantOperand) for o in operands)
                    and any(isinstance(o, RollingOperand) and o.field != "volume" for o in operands)):
                warnings.append("绝对价格门槛按当次冻结前复权价格比较，缺少历史未复权报价和除权记录，无法还原当时绝对价格。")
                break
    spec_dict = rules.model_dump(mode="json")
    encoded = json.dumps([ENGINE_VERSION, snapshot["snapshot_id"], spec_dict], sort_keys=True)
    result = {"engine_version": ENGINE_VERSION, "run_id": hashlib.sha256(encoded.encode()).hexdigest()[:20],
              "spec": spec_dict, "snapshot": snapshot, "metadata": metadata, "bars": bars, "signals": signals,
              "condition_rows": entry if rules.conditions else [], "condition_counts": counts,
              "event_study": None, "backtest": None, "warnings": warnings}
    if rules.mode != "chart":
        if not any(row["hit"] is not None for row in entry):
            warnings.append("区间内没有可完整判定的信号样本。")
        if rules.hold_days:
            result["event_study"] = event_study(bars, entry, counts, rules.hold_days, metadata["missing_dates"])
    if rules.mode == "strategy":
        exits, _ = condition_rows(frame, first, rules.exit_conditions, rules.exit_combine, metadata["volume_unit"], gaps)
        result["backtest"] = simulate(bars, entry, exits, rules, metadata["missing_dates"])
        result["backtest"]["exit_condition_rows"] = exits if rules.exit_conditions else []
        result["backtest"]["run_id"] = result["run_id"]
    return result


def _changes(before, after, field=""):
    if before == after:
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        return [change for key in sorted(before.keys() | after.keys())
                for change in _changes(before.get(key), after.get(key), f"{field}.{key}".lstrip("."))]
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        return [change for i, (a, b) in enumerate(zip(before, after))
                for change in _changes(a, b, f"{field}[{i}]")]
    return [{"field": field, "before": before, "after": after}]


def _signal_samples(run):
    samples = run["event_study"]["samples"] if run["event_study"] else [{"date": r["date"]} for r in run["signals"]]
    sells = {t["signal_date"]: t for t in (run["backtest"] or {}).get("trades", []) if t["side"] == "SELL"}
    return {r["date"]: {**r, "realized_pnl": sells.get(r["date"], {}).get("pnl")} for r in samples}


def compare_daily_research(before: dict, after: dict) -> dict:
    keys = ("snapshot_id", "symbol", "actual_start", "actual_end", "requested_start", "requested_end", "recent_bars")
    if any(before["metadata"][k] != after["metadata"][k] for k in keys):
        raise ValueError("策略版本比较需要同一冻结行情、标的和区间")
    left, right = _signal_samples(before), _signal_samples(after)
    a, b = before["backtest"] or {}, after["backtest"] or {}
    a_trades = {(t["signal_date"], t["side"]): t for t in a.get("trades", [])}
    b_trades = {(t["signal_date"], t["side"]): t for t in b.get("trades", [])}
    changed = [{"before": a_trades[k], "after": b_trades[k]} for k in sorted(a_trades.keys() & b_trades.keys())
               if a_trades[k] != b_trades[k]]
    removed = [{**a_trades[k], "cause": "signal_removed" if k[0] not in right else "position_path"}
               for k in sorted(a_trades.keys() - b_trades.keys())]
    added = [{**b_trades[k], "cause": "signal_added" if k[0] not in left else "position_path"}
             for k in sorted(b_trades.keys() - a_trades.keys())]
    return {"before_run_id": before["run_id"], "after_run_id": after["run_id"],
            "snapshot_id": before["metadata"]["snapshot_id"],
            "parameter_changes": _changes(before["spec"], after["spec"]),
            "common_signals": [{**left[d], "after_return_pct": right[d].get("return_pct"),
                                "after_realized_pnl": right[d]["realized_pnl"]} for d in sorted(left.keys() & right.keys())],
            "removed_signals": [left[d] for d in sorted(left.keys() - right.keys())],
            "added_signals": [right[d] for d in sorted(right.keys() - left.keys())],
            "trade_changes": {"added": added, "removed": removed, "changed": changed},
            "before_metrics": a.get("metrics"), "after_metrics": b.get("metrics")}
