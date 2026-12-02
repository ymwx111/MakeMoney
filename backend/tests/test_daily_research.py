from __future__ import annotations

import json
import tempfile
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pandas as pd

from app.data import daily_fetch
from app.data.daily_snapshot import snapshot_id, trading_calendar
from app.data.market_data import MarketDataService
from app.quant.backtester import run_ashare_backtest
from app.quant.daily_research import compare_daily_research, run_daily_research
from app.quant.daily_rules import DailySpec


DAYS = [d for d in trading_calendar() if d.startswith("2024-")][:50]
START = 25
CONDITIONS = [{"kind": "breakout", "window": 20}, {"kind": "volume_ratio", "window": 5, "multiplier": 1.5}]


def fixture():
    bars = [{"date": d, "open": 10, "close": 10, "high": 10.2, "low": 9.9, "volume": 100}
            for d in DAYS[:START + 10]]
    pattern = [
        (10, 10.4, 160), (10.5, 10.6, 230), (10.6, 10.7, 100),
        (10.7, 10.8, 100), (10.8, 10.9, 100), (10.9, 11, 100),
        (11, 11, 100), (11, 11, 100), (11, 11, 100), (11, 11.5, 300),
    ]
    for row, (opening, closing, volume) in zip(bars[START:], pattern):
        row.update(open=opening, close=closing, high=round(max(opening, closing) + 0.05, 2),
                   low=round(min(opening, closing) - 0.05, 2), volume=volume)
    snapshot = {"symbol": "600519", "as_of": "2024-04-01T16:00:00+08:00", "source": "test",
                "volume_unit": "股", "adjustment": "qfq", "requested_end": bars[-1]["date"],
                "fetched_start": bars[0]["date"], "fetched_end": bars[-1]["date"], "calendar_start": "1990-12-19",
                "calendar_end": "2024-12-31", "calendar_source": "fixture", "missing_dates": [],
                "invalid_dates": [], "bars": bars}
    return seal(snapshot)


def seal(snapshot):
    snapshot["snapshot_id"] = snapshot_id(snapshot)
    return snapshot


def plan(**fields):
    return {"symbol": "600519", "mode": "strategy", "start_date": DAYS[START], "end_date": DAYS[START + 9],
            "ma_windows": [20], "conditions": deepcopy(CONDITIONS), "hold_days": 5, "position_pct": 20,
            "slippage_pct": 0, **fields}


class DailyResearchTests(unittest.TestCase):
    def test_rule_validation(self):
        with self.assertRaisesRegex(ValueError, "未支持的策略编号"):
            run_ashare_backtest(pd.DataFrame(fixture()["bars"]), "600519", "", "unknown")
        for value in [plan(conditions=[{"kind": "unknown"}]), plan(recent_bars=10),
                      plan(hold_days=None), plan(conditions=[]), plan(position_pct=101),
                      plan(conditions=[{"kind": "ma_cross_up", "fast": 20, "slow": 5}]),
                      plan(start_date="2024-04-20"), plan(commission_rate=float("nan")),
                      plan(conditions=[{"kind": "compare", "left": {"value": 3},
                                        "op": "gt", "right": {"field": "close", "lag": -1}}]),
                      plan(ignore_order_rules=True)]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                DailySpec.model_validate(value)

    def test_hand_checked_signal_window_event_and_clipped_observation(self):
        r = run_daily_research(plan(), fixture())
        self.assertEqual(len(r["bars"]), 10)
        self.assertAlmostEqual(r["bars"][0]["ma20"], 10.02)
        checks = r["signals"][0]["conditions"]
        self.assertEqual([(c["left"], c["right"]) for c in checks], [(10.4, 10.2), (160, 150)])
        self.assertEqual([s["date"] for s in r["signals"]], [DAYS[START], DAYS[START + 1], DAYS[START + 9]])
        events = r["event_study"]
        self.assertEqual((events["signal_count"], events["complete_count"], events["overlap_count"]), (3, 2, 2))
        self.assertEqual(events["samples"][0]["entry_date"], DAYS[START + 1])
        self.assertEqual(events["samples"][0]["exit_date"], DAYS[START + 5])
        self.assertAlmostEqual(events["samples"][0]["return_pct"], (11 / 10.5 - 1) * 100, places=5)
        self.assertEqual(events["baseline_distribution"]["count"], 3)
        self.assertIsNone(events["samples"][-1]["return_pct"])

    def test_hand_calculated_cash_fees_realized_pnl_and_open_mark(self):
        r = run_daily_research(plan(), fixture())
        b = r["backtest"]
        buy, sell = b["trades"]
        self.assertEqual((buy["price"], buy["quantity"], buy["fee"]), (10.5, 1900, 5))
        self.assertEqual((sell["price"], sell["holding_days"], sell["commission"], sell["stamp_duty"]),
                         (11, 5, 5.23, 10.45))
        self.assertEqual(sell["pnl"], 929.32)
        self.assertEqual(b["metrics"]["final_equity"], 100929.32)
        self.assertEqual(b["equity_curve"][0]["benchmark"], 100000)
        self.assertEqual(b["metrics"]["win_rate_pct"], 100)
        self.assertEqual(len(b["unfilled"]), 2)
        cut = run_daily_research(plan(end_date=DAYS[START + 2]), fixture())["backtest"]
        self.assertEqual(cut["metrics"]["open_quantity"], 1900)
        self.assertEqual(cut["metrics"]["final_equity"], 100375)
        self.assertIsNone(cut["metrics"]["win_rate_pct"])

    def test_open_decision_does_not_use_later_high_low_and_prefix_signals_stable(self):
        s = fixture()
        base = run_daily_research(plan(), s)
        price = s["bars"][START + 1]
        price.update(high=100, low=0.5)
        changed = run_daily_research(plan(), seal(s))
        self.assertEqual(changed["backtest"]["trades"][0], base["backtest"]["trades"][0])
        cut = run_daily_research(plan(end_date=DAYS[START + 4]), fixture())
        self.assertEqual(base["condition_rows"][:5], cut["condition_rows"])
        self.assertEqual(base["backtest"]["equity_curve"][:5], cut["backtest"]["equity_curve"])

    def test_threshold_change_filters_actual_trade_and_replays_position_path(self):
        s = fixture()
        a = run_daily_research(plan(), s)
        new_spec = deepcopy(a["spec"])
        new_spec["conditions"][1]["multiplier"] = 2
        b = run_daily_research(new_spec, s)
        diff = compare_daily_research(a, b)
        self.assertEqual(diff["parameter_changes"], [{"field": "conditions[1].multiplier", "before": 1.5, "after": 2.0}])
        self.assertEqual(diff["removed_signals"][0]["date"], DAYS[START])
        self.assertEqual(diff["removed_signals"][0]["realized_pnl"], 929.32)
        self.assertEqual({t["cause"] for t in diff["trade_changes"]["added"]}, {"position_path"})
        self.assertEqual({t["cause"] for t in diff["trade_changes"]["removed"]}, {"signal_removed"})
        self.assertEqual(run_daily_research(b["spec"], s), b)
        self.assertNotEqual(a["run_id"], b["run_id"])

    def test_snapshot_integrity_and_range_mismatch(self):
        s = fixture()
        a = run_daily_research(plan(), s)
        clipped = run_daily_research(plan(end_date=DAYS[START]), s)
        with self.assertRaises(ValueError):
            compare_daily_research(a, clipped)
        s["bars"][0]["volume"] += 1
        with self.assertRaises(ValueError):
            run_daily_research(plan(), s)

    def test_blocked_open_repeat_and_T_plus_one(self):
        s = fixture()
        one = run_daily_research(plan(hold_days=1), s)["backtest"]
        self.assertEqual(one["trades"][1]["date"], DAYS[START + 2])
        self.assertTrue(any("T+1" in u["reason"] for u in one["unfilled"]))
        s["bars"][START + 1].update(open=11.44, high=11.6, low=10.5)
        blocked = run_daily_research(plan(), seal(s))["backtest"]
        self.assertTrue(any("涨停" in u["reason"] for u in blocked["unfilled"]))
        self.assertFalse(any(t["side"] == "BUY" and t["date"] == DAYS[START + 1] for t in blocked["trades"]))

    def test_general_comparisons_ma_and_next_open_rule_exit(self):
        rule = {"kind": "compare", "op": "gt", "left": {"field": "close"},
                "right": {"field": "high", "aggregate": "max", "window": 20, "lag": 1}}
        generic = run_daily_research(plan(conditions=[rule, CONDITIONS[1]]), fixture())
        base = run_daily_research(plan(), fixture())
        self.assertEqual([s["date"] for s in generic["signals"]], [s["date"] for s in base["signals"]])
        strategy = plan(hold_days=None, exit_conditions=[{"kind": "above_ma", "window": 3}])
        r = run_daily_research(strategy, fixture())
        sell = r["backtest"]["trades"][1]
        self.assertEqual((sell["date"], sell["phase"]), (DAYS[START + 2], "open"))
        self.assertEqual(sell["exit_signal_date"], DAYS[START + 1])
        timed = run_daily_research(plan(exit_at="open"), fixture())
        self.assertEqual(timed["backtest"]["trades"][1]["price"], 10.9)

    def test_calendar_gaps_and_empty_intervals(self):
        s = fixture()
        missing = s["bars"].pop(START + 1)["date"]
        s["missing_dates"] = [missing]
        r = run_daily_research(plan(), seal(s))
        self.assertEqual(r["metadata"]["coverage"], "partial")
        self.assertEqual(r["event_study"]["samples"][0]["status"], "gap")
        self.assertIn("缺少", r["backtest"]["unfilled"][0]["reason"])
        empty = run_daily_research(plan(start_date="2023-12-30", end_date="2024-01-01"), s)
        self.assertEqual(empty["metadata"]["coverage"], "empty")
        self.assertIsNone(empty["backtest"]["metrics"]["total_return_pct"])
        self.assertIsNone(empty["event_study"]["distribution"]["mean_pct"])
        strict = run_daily_research(plan(conditions=[{"kind": "volume_ratio", "window": 1, "multiplier": 100}]), s)
        self.assertEqual(strict["event_study"]["signal_count"], 0)

    def test_recent_n_as_of_and_preclose_exclusion(self):
        frame = pd.DataFrame(fixture()["bars"])
        now = datetime.fromisoformat(DAYS[START + 5] + "T14:59:00+08:00")
        with patch("app.data.daily_snapshot.fetch_daily", return_value=frame) as fetch, \
             patch("app.data.daily_snapshot.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            r = run_daily_research({"symbol": "600519", "mode": "chart", "recent_bars": 3, "ma_windows": [20]})
        self.assertLess(fetch.call_args.args[2], now.date().isoformat())
        self.assertEqual([row["date"] for row in r["bars"]], DAYS[START + 2:START + 5])

    def test_recent_n_reaches_back_across_multi_year_suspension(self):
        frame = pd.DataFrame(fixture()["bars"])
        ancient = frame.iloc[:5].copy()
        ancient["date"] = [day.replace("2024", "2018") for day in ancient["date"]]
        observed = pd.concat([ancient, frame.tail(2)], ignore_index=True)
        with patch("app.data.daily_snapshot.fetch_daily", side_effect=[frame.tail(2), observed]) as fetch:
            r = run_daily_research({"mode": "chart", "symbol": "600519", "recent_bars": 5, "end_date": DAYS[START + 9]})
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(r["bars"][0]["date"], ancient.iloc[2]["date"])
        self.assertEqual(r["metadata"]["bar_count"], 5)
        self.assertEqual(r["metadata"]["coverage"], "partial")

    def test_calendar_endpoint_and_unknown_volume_units(self):
        frame = pd.DataFrame(fixture()["bars"])
        with patch("app.data.daily_snapshot.fetch_daily", return_value=frame):
            r = run_daily_research({"mode": "chart", "symbol": "600519", "start_date": "2024-01-06",
                                    "end_date": "2024-01-14", "ma_windows": [2]})
        self.assertEqual(r["metadata"]["actual_start"], "2024-01-08")
        self.assertEqual(r["metadata"]["actual_end"], "2024-01-12")
        self.assertEqual((r["metadata"]["start_endpoint"], r["metadata"]["end_endpoint"]),
                         ("non_trading_day", "non_trading_day"))
        s = fixture()
        s["volume_unit"] = "未记录"
        absolute = {"kind": "compare", "left": {"field": "volume"}, "op": "gt", "right": {"value": 1000}}
        result = run_daily_research(plan(conditions=[absolute]), seal(s))
        self.assertIsNone(result["condition_rows"][0]["hit"])
        self.assertIsNone(result["event_study"]["baseline_distribution"]["mean_pct"])

    def test_provider_normalization_and_persisted_units(self):
        raw = pd.DataFrame([{"日期": DAYS[START], "开盘": 10, "收盘": 10, "最高": 11, "最低": 9,
                             "成交量": 30, "成交额": 30000, "涨跌幅": 0, "换手率": 1}])
        with patch("akshare.stock_zh_a_hist_em", return_value=raw), \
             patch("app.data.market_data._read_cache", return_value=None), patch("app.data.market_data._write_cache") as store:
            a = MarketDataService().get_daily_kline("600519", DAYS[0], DAYS[START])
        self.assertEqual(a.iloc[0]["volume"], 3000)
        with patch("app.data.market_data._read_cache", return_value=store.call_args.args[1]):
            b = MarketDataService().get_daily_kline("600519", DAYS[0], DAYS[START])
        self.assertEqual(a.attrs, b.attrs)
        self.assertEqual(b.attrs["volume_unit"], "股")

    def test_recent_covering_cache_avoids_provider_but_partial_range_still_fetches(self):
        rows = fixture()["bars"][:3]
        meta = {"as_of": datetime.now(timezone.utc).isoformat(), "source": "BaoStock",
                "volume_unit": "股", "adjustment": "qfq"}
        with tempfile.TemporaryDirectory() as tmp, patch.object(daily_fetch, "CACHE_DIR", Path(tmp)), \
             patch.object(daily_fetch.market_data, "get_daily_kline", return_value=pd.DataFrame(rows)) as fetch:
            path = Path(tmp, "kline_v2_600519_20240101_20240401.json")
            path.write_text(json.dumps({"rows": rows, "metadata": meta}), encoding="utf-8")
            frame = daily_fetch.fetch_daily("600519", DAYS[0], rows[-1]["date"])
            fetch.assert_not_called()
            self.assertEqual(frame.attrs, meta)
            daily_fetch.fetch_daily("600519", DAYS[0], DAYS[-1])
            fetch.assert_called_once()

    def test_provider_timeout_recovers_one_cache_with_original_asof(self):
        release = Event()
        meta = {"as_of": "2024-02-29T16:00:00+08:00", "source": "BaoStock", "volume_unit": "股", "adjustment": "qfq"}
        with tempfile.TemporaryDirectory() as tmp, patch.object(daily_fetch, "CACHE_DIR", Path(tmp)), \
             patch.object(daily_fetch, "FETCH_TIMEOUT", 0.01), \
             patch.object(daily_fetch.market_data, "get_daily_kline", side_effect=lambda *a, **k: release.wait(0.5)):
            cache = {"rows": fixture()["bars"], "metadata": meta}
            Path(tmp, "kline_v2_600519_20240101_20240401.json").write_text(json.dumps(cache), encoding="utf-8")
            try:
                frame = daily_fetch.fetch_daily("600519", DAYS[0], DAYS[-1])
                self.assertFalse(frame.empty)
                self.assertEqual(frame.attrs["as_of"], meta["as_of"])
                self.assertIn("缓存", frame.attrs["retrieval_note"])
            finally:
                release.set()


if __name__ == "__main__":
    unittest.main()
