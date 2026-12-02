import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import httpx

from app.data import stock_lookup
from app.data.market_data import _write_cache, fetch_tencent_quotes


class QuickLookupTests(TestCase):
    def setUp(self):
        from pathlib import Path
        cache = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("app.data.market_data.CACHE_DIR", Path(cache)))

    def test_exact_code_prefix_suffix_or_name_uses_local_directory(self):
        with patch.object(stock_lookup, "_suggest", side_effect=AssertionError):
            for value in ("600519", "sh.600519", "600519.SH", "贵州茅台"):
                with self.subTest(value=value):
                    self.assertEqual(stock_lookup.lookup_stocks(value)["items"][0]["name"], "贵州茅台")
            self.assertEqual(stock_lookup.lookup_stocks("sh.000001")["items"], [])

    def test_online_ambiguous_name_filters_indexes_and_remembers_new_stock(self):
        body = 'v_hint=' + json.dumps("sh~000501~中国1000~zg~ZS^sh~600206~有研新材~yy~GP-A") + ';'
        with patch("app.data.stock_lookup.httpx.get", return_value=Mock(text=body)):
            rows = stock_lookup.lookup_stocks("有研")["items"]
        self.assertEqual(rows, [{"symbol": "600206", "name": "有研新材"}])
        self.assertEqual(stock_lookup.local_stock_matches("先看有研新材，再看贵州茅台")[0], rows[0])

    def test_unavailable_directory_distinguished_from_no_match(self):
        with patch.object(stock_lookup, "_suggest", side_effect=httpx.ReadTimeout("offline")), patch.object(
                stock_lookup, "_suggest_eastmoney", side_effect=httpx.ReadTimeout("offline")):
            self.assertEqual(stock_lookup.lookup_stocks("不存在"), {"items": [], "partial": True})
        with patch.object(stock_lookup, "_suggest", return_value=[]), patch.object(stock_lookup, "_suggest_eastmoney", return_value=[]):
            self.assertEqual(stock_lookup.lookup_stocks("不存在"), {"items": [], "partial": False})

    def test_beijing_security_found_in_secondary_directory(self):
        data = {"Code": "920185", "Name": "贝特瑞", "SecurityTypeName": "京A"}
        response = Mock()
        response.json.return_value = {"QuotationCodeTable": {"Status": 0, "Data": [data]}}
        with patch.object(stock_lookup, "_suggest", return_value=[]), patch("app.data.stock_lookup.httpx.get", return_value=response):
            self.assertEqual(stock_lookup.lookup_stocks("贝特瑞")["items"][0]["symbol"], "920185")

    def test_company_info_keeps_source_and_listing_date(self):
        response = Mock()
        response.json.return_value = {"data": {"f57": "600206", "f58": "有研新材", "f189": 19990319, "f127": "半导体"}}
        with patch("app.data.stock_lookup.httpx.get", return_value=response):
            company = stock_lookup._company_info("600206")
        self.assertEqual(company["listing_date"], "1999-03-19")
        self.assertEqual(company["profile_source"], "东方财富")
        self.assertEqual(company["industry"], "半导体")
        self.assertTrue(company["profile_checked_at"])

    def test_no_quote_preserves_known_security_but_unknown_code_is_absent(self):
        with patch.object(stock_lookup, "_company_info", return_value={}), patch.object(stock_lookup, "fetch_tencent_quotes", return_value={}):
            data = stock_lookup.stock_profile("600519")
            self.assertIsNone(data["quote"])
            self.assertEqual(data["name"], "贵州茅台")
            self.assertEqual(data["industry"], "白酒")
            self.assertIsNone(stock_lookup.stock_profile("600999"))
            self.assertIsNone(stock_lookup.stock_profile("not-a-code"))

    def test_quote_time_is_provider_time_and_undated_sample_is_excluded(self):
        quote = {"symbol": "000001", "name": "平安银行", "price": 10, "as_of": "2025-01-02T15:00:00+08:00"}
        with patch.object(stock_lookup, "_company_info", return_value={}), patch.object(stock_lookup, "fetch_tencent_quotes", return_value={}):
            _write_cache("quote_000001", quote)
            profile = stock_lookup.stock_profile("000001")
            self.assertEqual(profile["quote"]["as_of"], quote["as_of"])
            self.assertEqual(profile["exchange"], "深交所")
            quote.pop("as_of")
            _write_cache("quote_000001", quote)
            self.assertIsNone(stock_lookup.stock_profile("000001")["quote"])

    def test_legacy_quote_is_refreshed_and_malformed_new_quotes_cannot_replace_it(self):
        previous = {"symbol": "600519", "price": 1900, "amount": 0, "change_pct": 0, "as_of": "2026-01-05T15:00:00+08:00"}
        _write_cache("quote_600519", previous)
        for invalid in ({**previous, "as_of": "2026-01-02T15:00:00+08:00"},
                        {**previous, "as_of": "not-a-time"}, {**previous, "symbol": "000001"}):
            with patch.object(stock_lookup, "fetch_tencent_quotes", return_value={"sh600519": invalid}):
                old, cached = stock_lookup._profile_quote("600519")
                self.assertTrue(cached)
                self.assertEqual(old["as_of"], previous["as_of"])
                self.assertIsNone(old["amount"])
        new = {**previous, "open": 1890}
        with patch.object(stock_lookup, "fetch_tencent_quotes", return_value={"sh600519": new}) as fetch:
            self.assertEqual(stock_lookup._profile_quote("600519"), (new, False))
            self.assertEqual(stock_lookup._profile_quote("600519"), (new, True))
            fetch.assert_called_once()

    def test_strict_quote_preserves_physical_units_zero_and_absence(self):
        parts = [""] * 50
        for idx, value in {1: "样本", 2: "600519", 3: "20", 4: "20", 5: "0", 30: "20260105150000",
                           32: "0", 36: "10", 37: "12.34", 45: "567.8"}.items():
            parts[idx] = value
        response = Mock(text='v_sh600519="' + "~".join(parts) + '";')
        with patch("httpx.get", return_value=response):
            item = fetch_tencent_quotes(["sh600519"], preserve_missing=True)["sh600519"]
            self.assertEqual((item["amount"], item["volume"], item["mv_billion"]), (123400, 1000, 567.8))
            self.assertEqual(item["change_pct"], 0.0)
            self.assertIsNone(item["open"])
            parts[32] = parts[37] = ""
            response.text = 'v_sh600519="' + "~".join(parts) + '";'
            missing = fetch_tencent_quotes(["sh600519"], preserve_missing=True)["sh600519"]
            self.assertIsNone(missing["change_pct"])
            self.assertIsNone(missing["amount"])
