import unittest
from datetime import datetime
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.platform_routes import platform_router
from app.api.stock_chart import stock_chart_router
from app.data.intraday import SHANGHAI, fetch_intraday_series


INDICES = (
    ("sh000001", "上证指数", "8886505779.12"),
    ("sz399001", "深证成指", "9123456789.34"),
    ("sz399006", "创业板指", "2345678912.34"),
    ("sh000688", "科创50", "345678912.34"),
)
NOW = datetime(2026, 12, 3, 10, 2, tzinfo=SHANGHAI)


def quote_fields(code, name, amount, at="20261203100200"):
    fields = [""] * 38
    fields[1:6] = [name, code[2:], "3685.62", "3664.02", "3664.01"]
    fields[30:38] = [at, "21.60", "0.59", "3690.10", "3660.00", f"3685.62/5365843/{amount}", "5365843", ""]
    return fields


class MarketOverviewTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(platform_router)
        app.include_router(stock_chart_router)
        self.client = self.enterContext(TestClient(app))
        clock = self.enterContext(patch("app.data.intraday.datetime", wraps=datetime))
        clock.now.return_value = NOW
        self.session = {"status": "TRADING", "label": "A股交易中"}
        self.enterContext(patch("app.api.platform_routes.get_market_session_status", return_value=self.session))
        self.radar = self.enterContext(patch("app.api.platform_routes.market_data.get_market_radar"))
        self.fallback = self.enterContext(patch("app.api.platform_routes.market_data.get_major_indices"))

    def upstream(self, handler):
        transport = self.enterContext(httpx.Client(transport=httpx.MockTransport(handler)))
        self.enterContext(patch("app.data.intraday._client", transport))

    def index_quotes(self, request, sh_amount=INDICES[0][2], omit_shenzhen=False):
        self.assertEqual(request.url.host, "qt.gtimg.cn")
        self.assertEqual(request.url.path, "/q=" + ",".join(code for code, _, _ in INDICES))
        rows = []
        for code, name, amount in reversed(INDICES):
            if code == "sz399001" and omit_shenzhen:
                continue
            at = "20261203100159" if code == "sh000001" else "20261203100200"
            fields = quote_fields(code, name, sh_amount if code == "sh000001" else amount, at)
            rows.append(f'v_{code}="{"~".join(fields)}";')
        bank = quote_fields("sz000001", "平安银行", "1000")
        rows.append(f'v_sz000001="{"~".join(bank)}";')
        return httpx.Response(200, content="\n".join(rows).encode("gb18030"))

    def test_overview_batches_uncached_indices_in_order_and_can_skip_radar(self):
        requests = []

        def handler(request):
            requests.append(request)
            return self.index_quotes(request)

        self.upstream(handler)
        self.radar.return_value = {"source": "akshare", "advancing": 4000}
        for include_radar in (True, False):
            with self.subTest(include_radar=include_radar):
                response = self.client.get("/api/market/overview", params={"include_radar": include_radar})
                self.assertEqual(response.status_code, 200)
                overview = response.json()
                self.assertEqual(overview["session"], self.session)
                self.assertEqual([(item["code"], item["name"]) for item in overview["indices"]],
                                 [(code, name) for code, name, _ in INDICES])
                sh = overview["indices"][0]
                self.assertEqual(sh["symbol"], "000001")
                self.assertEqual(sh["amount"], 8886505779.12)
                self.assertTrue(sh["is_trading_time"])
                self.assertEqual(overview["total_turnover_yuan"], 18009962568.46)
                self.assertEqual(overview["as_of"], NOW.isoformat())
                self.assertEqual(overview["source"], sh["source"])
                self.assertEqual(overview["radar"], self.radar.return_value if include_radar else None)
        self.assertEqual(len(requests), 2)
        self.radar.assert_called_once_with()
        self.fallback.assert_not_called()

    def test_overview_requires_two_positive_turnovers(self):
        for amount, omit_shenzhen in (("0", False), ("", False), ("NaN", False), (INDICES[0][2], True)):
            with self.subTest(amount=amount, omit_shenzhen=omit_shenzhen):
                self.upstream(lambda request: self.index_quotes(request, amount, omit_shenzhen))
                response = self.client.get("/api/market/overview?include_radar=false")
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(response.json()["total_turnover_yuan"])
        self.radar.assert_not_called()
        self.fallback.assert_not_called()

    def test_overview_falls_back_after_tencent_timeout(self):
        def timeout(request):
            raise httpx.ReadTimeout("offline", request=request)

        self.upstream(timeout)
        self.fallback.return_value = [
            {"symbol": code[2:], "name": name, "price": 3685.62, "change": 21.6, "change_pct": 0.59, "volume": float(amount)}
            for code, name, amount in (*INDICES, ("sh000300", "沪深300", "0"))
        ]
        response = self.client.get("/api/market/overview?include_radar=false")
        self.assertEqual(response.status_code, 200)
        overview = response.json()
        self.assertEqual([item["code"] for item in overview["indices"]], [*(code for code, _, _ in INDICES), "sh000300"])
        self.assertEqual(overview["total_turnover_yuan"], 18009962568.46)
        self.assertEqual(overview["source"], "缓存/回退行情")
        self.assertIsNone(overview["as_of"])
        self.assertIsNone(overview["indices"][-1]["amount"])
        self.assertFalse(overview["indices"][0]["is_trading_time"])
        self.fallback.assert_called_once_with()
        self.radar.assert_not_called()

    def test_index_intraday_uses_explicit_exchange_for_both_spans(self):
        requests = []

        def handler(request):
            code = request.url.params["code"]
            requests.append((request.url.path, code))
            block = {"date": "20261203", "data": ["0930 3664.01 10", "1002 3685.62 5365843"]}
            data = [block] if request.url.path.endswith("/day/query") else block
            return httpx.Response(200, json={"code": 0, "data": {code: {
                "qt": {code: quote_fields(code, "上证指数" if code == "sh000001" else "平安银行", INDICES[0][2])},
                "data": data,
            }}})

        self.upstream(handler)
        for span in ("1d", "5d"):
            with self.subTest(span=span):
                response = self.client.get(f"/api/market/indices/SH000001/intraday?span={span}")
                self.assertEqual(response.status_code, 200)
                series = response.json()
                self.assertEqual(set(series), {"code", "name", "symbol", "span", "points", "quote", "source"})
                self.assertEqual((series["code"], series["name"], series["symbol"], series["span"]),
                                 ("sh000001", "上证指数", "000001", span))
                self.assertEqual([point["time"] for point in series["points"]], ["09:30", "10:02"])
                self.assertEqual(series["quote"]["name"], "上证指数")
                self.assertEqual(series["quote"]["source"], series["source"])
        self.assertEqual(fetch_intraday_series("000001")["quote"]["name"], "平安银行")
        self.assertEqual(self.client.get("/api/stocks/000001/intraday").json()["quote"]["name"], "平安银行")
        self.assertEqual(requests, [
            ("/appstock/app/minute/query", "sh000001"), ("/appstock/app/day/query", "sh000001"),
            ("/appstock/app/minute/query", "sz000001"), ("/appstock/app/minute/query", "sz000001"),
        ])

    def test_index_intraday_averages_points_without_using_exchange_turnover(self):
        self.upstream(lambda _: httpx.Response(200, json={"code": 0, "data": {"sh000001": {
            "data": {"date": "20261203", "data": [
                "0930 3675.0 5000000 9300000000.0",
                "0931 3685.0 5100000 9486000000.0",
            ]},
        }}}))

        response = self.client.get("/api/market/indices/sh000001/intraday?span=1d")
        self.assertEqual(response.status_code, 200)
        points = response.json()["points"]
        self.assertEqual([point["avg_price"] for point in points], [3675.0, 3680.0])
        self.assertEqual([point["avg_price_basis"] for point in points], ["sample_mean", "sample_mean"])

    def test_invalid_index_codes_and_span_are_rejected_before_upstream(self):
        self.upstream(lambda request: self.fail(f"Unexpected upstream request: {request.url}"))
        for code in ("sz000001", "000001", "sh999999"):
            with self.subTest(code=code):
                response = self.client.get(f"/api/market/indices/{code}/intraday")
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json()["detail"], "不支持的大盘指数代码")
        self.assertEqual(self.client.get("/api/market/indices/sh000001/intraday?span=2d").status_code, 422)
