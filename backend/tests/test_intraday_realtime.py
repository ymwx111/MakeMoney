import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.stock_chart import stock_chart_router
from app.data.daily_snapshot import snapshot_id
from app.data.intraday import SHANGHAI, fetch_intraday_series, fetch_live_quote_ticks
from app.quant.daily_research import run_daily_research


SESSION = "2026-12-03"
NOW = datetime(2026, 12, 3, 10, 2, tzinfo=SHANGHAI)


def quote_fields(symbol="600519", at="20261203100200"):
    fields = [""] * 38
    fields[1:7] = ["测试股票", symbol, "1480.09", "1481.78", "1477.02", "836"]
    fields[30:38] = [at, "-1.69", "-0.11", "1482.42", "1476.36", "1480.09/836/123563827.02", "836", "12356"]
    return fields


def quote_response(code, fields):
    return f'v_{code}="{"~".join(fields)}";'


def frozen_snapshot():
    days = [date(2026, 9, 1) + timedelta(days=index) for index in range(93)]
    bars = [{"date": day.isoformat(), "open": 1499.0, "high": 1501.0,
             "low": 1498.0, "close": 1500.0, "volume": 10000} for day in days if day.weekday() < 5]
    start, end = bars[0]["date"], bars[-1]["date"]
    frozen = {"symbol": "600519", "source": "固定已收盘行情", "adjustment": "qfq", "volume_unit": "股",
              "as_of": NOW.isoformat(), "requested_end": SESSION, "fetched_start": start, "fetched_end": end,
              "bars": bars, "missing_dates": [], "invalid_dates": [], "calendar_start": start,
              "calendar_end": SESSION, "calendar_source": "固定交易日历"}
    return {**frozen, "snapshot_id": snapshot_id(frozen)}


class IntradayRealtimeTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(stock_chart_router)
        self.client = TestClient(app)
        self.chart_clock = self.enterContext(patch("app.api.stock_chart.datetime", wraps=datetime))
        self.chart_clock.now.return_value = NOW
        quote_clock = self.enterContext(patch("app.data.intraday.datetime", wraps=datetime))
        quote_clock.now.return_value = NOW

    def upstream(self, handler):
        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(handler)))
        self.enterContext(patch("app.data.intraday._client", client))

    def test_one_day_vwap_timestamp_and_tail_filter(self):
        def handler(request):
            self.assertEqual(request.url.path, "/appstock/app/minute/query")
            self.assertEqual(request.url.params["code"], "sh600519")
            return httpx.Response(200, json={"code": 0, "data": {"sh600519": {
                "qt": {"sh600519": quote_fields()}, "data": {"date": "20261203", "data": [
                    "0929 1470 1 147000", "0930 1477.02 163 24075426.00", "0931 1478.42 836 123563827.02",
                    "1500 1480.09 1000 148009000", "1501 1480.09 1000 148009000", "1530 1480.09 1000 148009000",
                ]},
            }}})

        self.upstream(handler)
        response = self.client.get("/api/stocks/600519/intraday")
        self.assertEqual(response.status_code, 200)
        series = response.json()
        points = series["points"]
        self.assertEqual([point["time"] for point in points], ["09:30", "09:31", "15:00"])
        self.assertEqual(points[0]["timestamp"], int(datetime(2026, 12, 3, 9, 30, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(points[0]["avg_price"], 1477.02)
        self.assertEqual(points[1]["avg_price"], 123563827.02 / (836 * 100))
        self.assertEqual([point["volume"] for point in points], [163, 673, 164])
        self.assertAlmostEqual(points[0]["change_pct"], (1477.02 / 1481.78 - 1) * 100)
        self.assertEqual((series["quote"]["price"], series["quote"]["date"], series["quote"]["is_live"]), (1480.09, SESSION, True))
        self.assertEqual(self.client.get("/api/stocks/600519/intraday?span=2d").status_code, 422)
        self.assertEqual(self.client.get("/api/stocks/not-a-code/intraday").status_code, 422)

    def test_star_and_beijing_vwap_use_alternate_units_and_running_average(self):
        def handler(request):
            code = request.url.params["code"]
            self.assertIn(code, ("sh688981", "bj920002"))
            return httpx.Response(200, json={"code": 0, "data": {code: {
                "data": {"date": "20261203", "data": ["0930 10 200 2000", "0931 14 180 1", "0932 15 210"]},
            }}})

        self.upstream(handler)
        for symbol in ("688981", "920002"):
            with self.subTest(symbol=symbol):
                points = fetch_intraday_series(symbol)["points"]
                self.assertEqual([point["volume"] for point in points], [200, 0, 30])
                self.assertEqual([point["avg_price"] for point in points], [10, 12, 13])

    def test_five_days_sort_and_reset_cumulative_volume(self):
        def handler(request):
            self.assertEqual(request.url.path, "/appstock/app/day/query")
            return httpx.Response(200, json={"code": 0, "data": {"sz000001": {"data": [
                {"date": "20261203", "data": ["0930 12 5 6000", "0931 12 8 9600"]},
                {"date": "20261202", "data": ["0930 10 8 8000", "1500 10 20 20000", "1530 10 20 20000"]},
            ]}}})

        self.upstream(handler)
        points = self.client.get("/api/stocks/000001/intraday?span=5d").json()["points"]
        self.assertEqual([point["date"] for point in points], ["2026-12-02"] * 2 + [SESSION] * 2)
        self.assertEqual([point["volume"] for point in points], [8, 12, 5, 3])
        self.assertAlmostEqual(points[2]["change_pct"], 20)

    def test_batch_endpoint_normalizes_quotes_and_rejects_invalid_lists(self):
        def handler(request):
            self.assertEqual(request.url.path, "/q=sh600519,sz000001,bj920002")
            rows = [quote_response(code, quote_fields(code[2:])) for code in ("sh600519", "sz000001", "bj920002")]
            return httpx.Response(200, content=("\n".join(rows) + '\nv_sz000002="invalid";').encode("gbk"))

        self.upstream(handler)
        response = self.client.get("/api/stocks/quotes/live", params={"symbols": "600519, 000001,920002,600519"})
        self.assertEqual(response.status_code, 200)
        quotes = response.json()["quotes"]
        self.assertEqual(set(quotes), {"600519", "000001", "920002"})
        self.assertEqual(quotes["600519"], {"symbol": "600519", "name": "测试股票", "price": 1480.09,
                         "prev_close": 1481.78, "open": 1477.02, "high": 1482.42, "low": 1476.36,
                         "volume": 83600, "amount": 123563827.02, "change": -1.69, "change_pct": -0.11,
                         "date": SESSION, "as_of": NOW.isoformat(), "is_trading_time": True, "source": "腾讯行情"})
        self.assertEqual(self.client.get("/api/stocks/quotes/live").status_code, 422)
        for invalid in ("", "600519,", "sh600519", "60051A", "600５１９", "999999", ",".join(["600519"] * 51)):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.get("/api/stocks/quotes/live", params={"symbols": invalid}).status_code, 422)

    def test_batch_chunks_without_retry_and_preserves_successful_chunk(self):
        requests = []

        def handler(request):
            batch = request.url.path.removeprefix("/q=").split(",")
            requests.append(batch)
            if len(batch) == 40:
                raise httpx.ReadTimeout("offline", request=request)
            return httpx.Response(200, content=quote_response(batch[0], quote_fields(batch[0][2:])).encode("gbk"))

        self.upstream(handler)
        quotes = fetch_live_quote_ticks([f"600{index:03d}" for index in range(41)])
        self.assertEqual([len(batch) for batch in requests], [40, 1])
        self.assertEqual(set(quotes), {"600040"})

    def test_daily_chart_appends_live_bar_without_mutating_closed_research(self):
        self.upstream(lambda _: httpx.Response(200, content=quote_response("sh600519", quote_fields()).encode("gbk")))
        frozen = frozen_snapshot()
        research_spec = {"mode": "chart", "symbol": "600519", "recent_bars": 20, "ma_windows": [5, 20, 60]}
        before = run_daily_research(research_spec, frozen)
        with patch("app.quant.daily_research.load_snapshot", return_value=frozen):
            data = self.client.get("/api/stocks/600519/chart?days=20").json()
            closed = self.client.get("/api/stocks/600519/chart?days=20&include_intraday=false").json()
        self.assertEqual(closed["bars"], before["bars"])
        self.assertFalse(closed["metadata"]["has_intraday_bar"])
        self.assertEqual(data["bars"][:-1], before["bars"])
        self.assertEqual(data["metadata"]["actual_end"], before["metadata"]["actual_end"])
        self.assertTrue(data["metadata"]["has_intraday_bar"])
        self.assertEqual(data["metadata"]["intraday_as_of"], NOW.isoformat())
        self.assertEqual(data["metadata"]["intraday_source"], "腾讯行情")
        bar = data["bars"][-1]
        self.assertEqual((bar["date"], bar["close"], bar["volume"], bar["is_intraday"]), (SESSION, 1480.09, 83600, True))
        for window in (5, 20, 60):
            self.assertAlmostEqual(bar[f"ma{window}"], (1500 * (window - 1) + 1480.09) / window)
        self.assertIn("未收盘或未来日期无可用数据", "".join(closed["missing"]))
        self.assertNotIn("未收盘或未来日期无可用数据", "".join(data["missing"]))
        with patch("app.data.intraday._client.get", side_effect=AssertionError("research called a live source")):
            self.assertEqual(run_daily_research(research_spec, frozen), before)

    def test_confirmed_today_bar_takes_precedence_over_tencent(self):
        self.chart_clock.now.return_value = NOW.replace(hour=15, minute=5)
        frozen = frozen_snapshot()
        frozen["bars"].append({**frozen["bars"][-1], "date": SESSION})
        frozen["fetched_end"] = SESSION
        frozen["snapshot_id"] = snapshot_id(frozen)
        with patch("app.quant.daily_research.load_snapshot", return_value=frozen), \
                patch("app.api.stock_chart.fetch_live_quote_ticks") as fetch:
            response = self.client.get("/api/stocks/600519/chart?days=20")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["bars"][-1], {**frozen["bars"][-1], "ma5": 1500.0, "ma20": 1500.0,
                                                      "ma60": 1500.0, "pct_chg": 0.0})
        self.assertFalse(response.json()["metadata"]["has_intraday_bar"])
        fetch.assert_not_called()

    def test_daily_chart_keeps_closed_bars_for_old_partial_or_failed_quotes(self):
        frozen = frozen_snapshot()
        path = "/api/stocks/600519/chart?days=20"
        valid = {"date": SESSION, "open": 1477, "high": 1482, "low": 1476, "price": 1480,
                 "as_of": NOW.isoformat(), "volume": 83600}
        with patch("app.quant.daily_research.load_snapshot", return_value=frozen):
            closed = self.client.get(path + "&include_intraday=false").json()
            for quote in ({**valid, "date": frozen["fetched_end"]}, {**valid, "date": "2026-12-01"}, {**valid, "open": 0}):
                with patch("app.api.stock_chart.fetch_live_quote_ticks", return_value={"600519": quote}):
                    self.assertEqual(self.client.get(path).json(), closed)
            with patch("app.api.stock_chart.fetch_live_quote_ticks", side_effect=RuntimeError("offline")):
                self.assertEqual(self.client.get(path).json(), closed)


if __name__ == "__main__":
    unittest.main()
