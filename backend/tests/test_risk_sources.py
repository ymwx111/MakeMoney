from __future__ import annotations

import json
import os
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

import akshare as ak
import pandas as pd
from akshare.utils import http
from requests import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.data import market_data as market, risk_evidence
from app.data.risk_evidence import (
    build_coverage_verdict,
    latest_risk_evidence,
    persist_risk_result,
    rate_limited_sources,
    risk_window,
)
from app.data.risk_sources import RiskResult, fetch_domain, normalize_unlock_shares
from app.models.entities import Base, RiskFetchRecord


SHANGHAI = ZoneInfo("Asia/Shanghai")
START = date(2025, 1, 13)
END = date(2025, 1, 14)
CODE = "600519"
ANNOUNCEMENT_URL = "http://www.cninfo.com.cn/new/disclosure/detail?announcementId=42"


def response(body, status=200):
    result = Response()
    result.status_code = status
    result.encoding = "utf-8"
    result.url = "https://www.cninfo.com.cn/"
    result._content = (body if isinstance(body, str) else json.dumps(body)).encode("utf-8")
    return result


def announcement(**overrides):
    return {
        "secCode": CODE, "secName": "贵州茅台", "announcementTitle": "风险提示公告",
        "announcementTime": int(datetime(2025, 1, 14, 9, tzinfo=SHANGHAI).timestamp() * 1000),
        "announcementId": "42", "orgId": "sample", **overrides,
    }


def notices(*rows):
    frame = pd.DataFrame(rows, columns=("代码", "公告标题", "公告时间", "公告链接", "股东名称", "计划编号"))
    frame.attrs["totalAnnouncement"] = len(frame.index)
    return frame


class RiskSourceTests(unittest.TestCase):
    def setUp(self):
        self.get = self.enterContext(patch.object(http, "get", side_effect=AssertionError("unexpected upstream GET")))
        self.post = self.enterContext(patch.object(http, "post", side_effect=AssertionError("unexpected upstream POST")))

    def assert_gap(self, result, status):
        self.assertEqual(result.status, status, result.detail)
        self.assertNotIn(
            "未检出", build_coverage_verdict(result.status, result.completeness, len(result.events))
        )

    def test_cninfo_uses_explicit_window_and_checks_real_pages(self):
        self.get.side_effect = None
        self.get.return_value = response({"stockList": [{"code": CODE, "orgId": "sample"}]})
        self.post.side_effect = lambda url, data, **kw: response({
            "totalAnnouncement": 31,
            "hasMore": int(data["pageNum"]) == 1,
            "announcements": [
                announcement(announcementId=str(i))
                for i in (range(30) if int(data["pageNum"]) == 1 else (30,))
            ],
        })
        result = fetch_domain("DISCLOSURE", CODE, "SH", START, END)
        self.assertEqual((result.status, result.completeness, len(result.events)), ("OK", "COMPLETE", 31))
        self.assertTrue(all(row["event_date"] == END for row in result.events))
        self.assertTrue(result.events[0]["details"]["risk_signal"])
        self.assertTrue(result.events[0]["source_url"].startswith("http://www.cninfo.com.cn/new/disclosure/detail?"))
        self.assertIn("announcementId=0", result.events[0]["source_url"])
        self.assertEqual(self.post.call_count, 3)
        self.assertTrue(all(
            call.kwargs["data"]["seDate"] == "2025-01-13~2025-01-14"
            and 0 < call.kwargs["timeout"] <= 5 for call in self.post.call_args_list
        ))

    def test_cninfo_truncated_pages_retain_positive_evidence_and_never_signal_clearance(self):
        self.get.side_effect = None
        self.get.return_value = response({"stockList": [{"code": CODE, "orgId": "sample"}]})
        self.post.side_effect = lambda url, data, **kw: response({
            "totalAnnouncement": 31,
            "announcements": [announcement(announcementId=str(i)) for i in range(30)]
            if int(data["pageNum"]) == 1 else [],
        })
        result = fetch_domain("DISCLOSURE", CODE, "SH", START, END, blocked_sources={"eastmoney"})
        self.assert_gap(result, "PARTIAL")
        self.assertEqual(len(result.events), 30)
        self.assertIn("分页", result.detail)

    def test_cninfo_verified_empty_vs_opaque_empty(self):
        self.get.side_effect = None
        self.get.return_value = response({"stockList": [{"code": CODE, "orgId": "sample"}]})
        self.post.side_effect = None
        self.post.return_value = response({"totalAnnouncement": 0, "announcements": [], "hasMore": False})
        result = fetch_domain("DISCLOSURE", CODE, "SH", START, END)
        self.assertEqual(build_coverage_verdict(result.status, result.completeness), "本窗口未检出")
        frame = notices()
        frame.attrs.clear()
        with patch.object(ak, "stock_zh_a_disclosure_report_cninfo", return_value=frame):
            self.assert_gap(
                fetch_domain("DISCLOSURE", CODE, "SH", START, END, blocked_sources={"eastmoney"}),
                "PARTIAL",
            )

    def test_reduction_dedup_preserves_public_notice_and_corroborates_shareholder_plan(self):
        frame = notices({
            "代码": CODE, "公告标题": "关于股东某集团减持计划实施完毕的公告", "公告时间": END,
            "公告链接": ANNOUNCEMENT_URL, "股东名称": "某集团", "计划编号": "PLAN-42",
        })
        changes = pd.DataFrame([
            {"代码": CODE, "股东名称": "某集团", "计划编号": "PLAN-42", "公告日": END},
            {"代码": CODE, "股东名称": "第二股东", "计划编号": "PLAN-43", "公告日": END},
        ])
        with patch.object(ak, "stock_zh_a_disclosure_report_cninfo", return_value=frame), \
                patch.object(ak, "stock_ggcg_em", return_value=changes) as fetch:
            result = fetch_domain("REDUCTION", CODE, "SH", START, END)
        fetch.assert_called_once_with(symbol="股东减持")
        self.assertEqual((result.status, len(result.events)), ("OK", 2))
        event = result.events[0]
        self.assertEqual(event["source_url"], ANNOUNCEMENT_URL)
        self.assertEqual(event["details"]["plan_stage"], "COMPLETE")
        self.assertEqual(event["details"]["shareholder"], "某集团")
        self.assertIn("eastmoney.com", event["details"]["corroborating_urls"][0])

    def test_reduction_links_plan_progress_and_completion_by_shareholder(self):
        dates = [START, END, END + timedelta(days=1)]
        frame = notices(*[
            {"代码": CODE, "公告标题": title, "公告时间": day, "公告链接": f"{ANNOUNCEMENT_URL}&n={index}"}
            for index, (title, day) in enumerate(zip((
                "关于股东某集团拟减持股份的预披露公告",
                "关于股东某集团减持股份进展的公告",
                "关于股东某集团减持计划实施完毕的公告",
            ), dates))
        ])
        changes = pd.DataFrame([{"代码": CODE, "股东名称": "某集团", "公告日": dates[-1]}])
        with patch.object(ak, "stock_zh_a_disclosure_report_cninfo", return_value=frame), \
                patch.object(ak, "stock_ggcg_em", return_value=changes):
            result = fetch_domain("REDUCTION", CODE, "SH", dates[0], dates[-1])
        self.assertEqual(result.status, "OK")
        self.assertEqual([event["details"]["plan_stage"] for event in result.events], ["PLAN", "PROGRESS", "COMPLETE"])
        self.assertEqual({event["details"]["plan_key"] for event in result.events}, {START.isoformat()})
        self.assertIn("eastmoney.com", result.events[-1]["details"]["corroborating_urls"][0])

    def test_unlock_sources_agree_on_exact_share_count(self):
        east = pd.DataFrame([{"解禁时间": END, "解禁数量": 3135699.0000000005, "限售股类型": "定向增发"}])
        sina = pd.DataFrame([{"代码": CODE, "解禁日期": END, "解禁数量": 313.5699}])
        with patch.object(ak, "stock_restricted_release_queue_em", return_value=east) as fetch_east, \
                patch.object(ak, "stock_restricted_release_queue_sina", return_value=sina) as fetch_sina:
            result = fetch_domain("UNLOCK", CODE, "SH", START, END)
        fetch_east.assert_called_once_with(symbol=CODE)
        fetch_sina.assert_called_once_with(symbol=f"sh{CODE}")
        self.assertEqual((result.status, len(result.events)), ("OK", 1))
        self.assertEqual(result.events[0]["details"]["shares"], 3_135_699)
        self.assertIn("sina.com.cn", result.events[0]["details"]["corroborating_urls"][0])
        self.assertEqual(normalize_unlock_shares("313.5699", "sina"), 3_135_699)
        self.assertEqual(normalize_unlock_shares("3,135,699", "eastmoney"), 3_135_699)
        with self.assertRaises(ValueError):
            normalize_unlock_shares("0.00005", "sina")

    def test_unlock_requires_verified_eastmoney_page_count_when_sina_fails(self):
        self.get.side_effect = None
        row = {
            "FREE_DATE": "2025-01-12", "CURRENT_FREE_SHARES": 3.5, "ABLE_FREE_SHARES": 3.5,
            "LIFT_MARKET_CAP": 3.5, "FREE_RATIO": 3.5, "NEW": 3.5, "B20_ADJCHRATE": 3.5,
            "A20_ADJCHRATE": 3.5, "FREE_SHARES_TYPE": "定向增发", "TOTAL_RATIO": 3.5,
            "NON_FREE_SHARES": 3.5, "BATCH_HOLDER_NUM": 2,
        }
        self.get.return_value = response({"result": {"data": [row]}})
        unknown = fetch_domain("UNLOCK", CODE, "SH", START, END, blocked_sources={"sina"})
        self.assert_gap(unknown, "PARTIAL")
        self.get.return_value = response({"result": {"data": [row], "pages": 1, "count": 1}})
        covered = fetch_domain("UNLOCK", CODE, "SH", START, END, blocked_sources={"sina"})
        self.assertEqual((covered.status, covered.completeness, covered.events), ("OK", "COMPLETE", []))
        self.assertIn("sina 限流退避", covered.detail)

    def test_financial_eastmoney_keeps_publication_date_and_excludes_later_reports(self):
        frame = pd.DataFrame([
            {"REPORT_DATE": "2024-12-31", "NOTICE_DATE": "2025-01-14", "PARENTNETPROFIT": 200},
            {"REPORT_DATE": "2024-12-31", "NOTICE_DATE": "2025-01-15", "PARENTNETPROFIT": 300},
        ])
        with patch.object(ak, "stock_financial_analysis_indicator_em", return_value=frame) as east, \
                patch.object(ak, "stock_financial_abstract") as sina:
            result = fetch_domain("FINANCIAL", "000001", "SZ", START, END)
        east.assert_called_once_with(symbol="000001.SZ", indicator="按报告期")
        sina.assert_not_called()
        self.assertEqual((result.status, len(result.events)), ("OK", 1))
        self.assertEqual(result.events[0]["event_date"], END)
        self.assertEqual(result.events[0]["details"]["report_period"], "2024-12-31")
        self.assertEqual(result.events[0]["details"]["publish_date"], END.isoformat())
        self.assertEqual(result.events[0]["details"]["metrics"]["PARENTNETPROFIT"], 200)

    def test_financial_sina_only_on_shanghai_with_unverified_publication_date(self):
        today = datetime.now(SHANGHAI).date()
        period = today - timedelta(days=30)
        frame = pd.DataFrame([{"选项": "常用指标", "指标": "每股收益", period.isoformat(): 3.2}])
        with patch.object(ak, "stock_financial_analysis_indicator_em", side_effect=TimeoutError), \
                patch.object(ak, "stock_financial_abstract", return_value=frame) as sina:
            sz = fetch_domain("FINANCIAL", "000001", "SZ", period, today)
            self.assert_gap(sz, "ERROR")
            self.assertIn("UNSUPPORTED", sz.detail)
            sina.assert_not_called()
            sh = fetch_domain("FINANCIAL", CODE, "SH", period, today)
        sina.assert_called_once_with(symbol=CODE)
        self.assert_gap(sh, "ERROR")
        self.assertEqual(sh.events[0]["details"]["metrics"]["每股收益"], 3.2)
        self.assertIsNone(sh.events[0]["details"]["publish_date"])
        self.assert_gap(fetch_domain("FINANCIAL", "430047", "BJ", START, END), "UNSUPPORTED")

    def test_financial_only_has_reports_published_before_window(self):
        frame = pd.DataFrame([{"REPORT_DATE": "2024-06-30", "NOTICE_DATE": "2024-08-10"}])
        with patch.object(ak, "stock_financial_analysis_indicator_em", return_value=frame):
            result = fetch_domain("FINANCIAL", "000001", "SZ", START, END)
        self.assert_gap(result, "STALE")
        self.assertEqual(result.as_of, date(2024, 8, 10))

    def test_fund_flow_labels_daily_data_and_as_of_and_detects_stale_close(self):
        frame = pd.DataFrame(
            [{"日期": START, "主力净流入-净额": 52}, {"日期": END, "主力净流入-净额": -26}]
        )
        with patch.object(ak, "stock_fund_flow_individual_hist_em", return_value=frame) as fetch:
            result = fetch_domain("FUND_FLOW", "000001", "SZ", START, END)
        fetch.assert_called_once_with(symbol="000001", market="sz")
        self.assertEqual((result.status, result.as_of), ("OK", END))
        self.assertEqual(result.events[1]["details"]["frequency"], "DAILY")
        self.assertEqual(result.events[1]["details"]["as_of"], END.isoformat())
        with patch.object(ak, "stock_fund_flow_individual_hist_em", return_value=frame.iloc[:1]):
            stale = fetch_domain("FUND_FLOW", "000001", "SZ", START, END)
        self.assert_gap(stale, "STALE")
        self.assertEqual(stale.as_of, START)

    def test_upstream_rate_limits_timeout_and_html_errors_for_all_domains(self):
        self.get.side_effect = None
        self.post.side_effect = None
        disclosure = RiskResult("OK", "COMPLETE", END)
        cases = (
            (response({"message": "unavailable"}, 403), None, "RATE_LIMITED"),
            (response({"message": "unavailable"}, 429), None, "RATE_LIMITED"),
            (response({"message": "Too many requests"}), None, "RATE_LIMITED"),
            (None, TimeoutError("timed out"), "ERROR"),
            (response("<html><body>Bad Gateway</body></html>"), None, "ERROR"),
        )
        for domain, source in (
            ("DISCLOSURE", "cninfo"), ("REDUCTION", "eastmoney"), ("UNLOCK", "eastmoney"),
            ("FINANCIAL", "eastmoney"), ("FUND_FLOW", "eastmoney"),
        ):
            for http_response, error, expected in cases:
                with self.subTest(domain=domain, expected=expected, response=http_response, error=error):
                    self.get.side_effect = error
                    self.get.return_value = http_response
                    blocked = {"eastmoney"} if domain == "DISCLOSURE" else {"sina"}
                    result = fetch_domain(
                        domain, CODE, "SH", START, END, blocked_sources=blocked, disclosure=disclosure,
                    )
                    self.assert_gap(result, expected)
                    self.assertEqual(result.rate_limited_sources, (source,) if expected == "RATE_LIMITED" else ())

    def test_renamed_vs_missing_columns_for_all_domains(self):
        for domain, function, field, sample in (
            ("DISCLOSURE", "stock_zh_a_disclosure_report_cninfo", "公告标题", "公告"),
            ("REDUCTION", "stock_ggcg_em", "股东名称", "股东"),
            ("UNLOCK", "stock_restricted_release_queue_em", "解禁数量", 123),
            ("FINANCIAL", "stock_financial_analysis_indicator_em", "REPORT_DATE", END),
            ("FUND_FLOW", "stock_fund_flow_individual_hist_em", "日期", END),
        ):
            for label, expected in ((field, "PARTIAL"), (f"changed_{field}", "ERROR")):
                with self.subTest(domain=domain, label=label), \
                        patch.object(ak, function, return_value=pd.DataFrame([{label: sample}])):
                    result = fetch_domain(
                        domain, CODE if domain != "FINANCIAL" else "000001",
                        "SH" if domain != "FINANCIAL" else "SZ", START, END,
                        disclosure=RiskResult("OK", "COMPLETE", END),
                        blocked_sources={"eastmoney"} if domain == "DISCLOSURE" else {"sina"},
                    )
                    self.assert_gap(result, expected)

    def test_blocked_sources_do_not_report_a_new_rate_limit(self):
        result = fetch_domain("UNLOCK", CODE, "SH", START, END, blocked_sources={"eastmoney", "sina"})
        self.assert_gap(result, "RATE_LIMITED")
        self.assertEqual(result.rate_limited_sources, ())
        self.get.assert_not_called()

    def test_stale_radar_cache_is_never_rewritten(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        cache = directory / "market_radar.json"
        old = {"source": "akshare", "updated_at": "2025-01-14T07:00:00Z"}
        cache.write_text(json.dumps(old), encoding="utf-8")
        stale_time = datetime.now().timestamp() - 900
        os.utime(cache, (stale_time, stale_time))
        original_mtime = cache.stat().st_mtime_ns
        with patch.object(market, "CACHE_DIR", directory), \
                patch.object(market, "_akshare_radar", return_value=None), \
                patch.object(market, "_tencent_radar", return_value=None), \
                patch.object(market, "_write_cache") as write:
            service = market.MarketDataService()
            self.assertEqual(service.get_market_radar(), old)
            self.assertEqual(service.get_market_radar(), old)
        self.assertEqual(cache.stat().st_mtime_ns, original_mtime)
        write.assert_not_called()


class RiskPersistenceTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = self.enterContext(Session(engine))
        self.now = datetime(2025, 1, 14, 16, tzinfo=SHANGHAI)

    def test_expired_fetch_and_failed_refresh_keep_original_evidence_and_as_of(self):
        start, end = risk_window("DISCLOSURE", self.now.date())
        event = dict(
            title="风险提示公告", event_date=END, source="cninfo", source_url=ANNOUNCEMENT_URL,
            details={"published_at": "2025-01-14 09:00:00"},
        )
        original = persist_risk_result(
            self.db, exchange="SH", symbol=CODE, domain="DISCLOSURE", window_start=start, window_end=end,
            result=RiskResult("OK", "COMPLETE", END, [event]), fetched_at=self.now,
        )
        self.db.commit()
        original_id, original_time, original_refs = original.id, original.fetched_at, original.evidence_refs
        expired = self.now + timedelta(minutes=16)
        view = latest_risk_evidence(self.db, "SH", CODE, now=expired)[0]
        self.assertEqual((view["status"], view["as_of"], view["evidence_refs"]), ("STALE", END.isoformat(), original_refs))
        self.assertNotIn("未检出", view["verdict"])
        failed = persist_risk_result(
            self.db, exchange="SH", symbol=CODE, domain="DISCLOSURE", window_start=start, window_end=end,
            result=RiskResult("ERROR", detail="timeout"), fetched_at=expired,
        )
        self.db.commit()
        self.assertEqual((failed.status, failed.as_of, failed.evidence_refs), ("STALE", END, original_refs))
        self.assertEqual(self.db.get(RiskFetchRecord, original_id).fetched_at, original_time)
        self.assertNotEqual(original_time, failed.fetched_at)

    def test_backoff_is_shared_across_domains_and_expires_after_observed_throttle(self):
        start, end = risk_window("DISCLOSURE", self.now.date())
        persist_risk_result(
            self.db, exchange="SH", symbol=CODE, domain="DISCLOSURE", window_start=start, window_end=end,
            result=RiskResult("RATE_LIMITED", rate_limited_sources=("eastmoney",)), fetched_at=self.now,
        )
        blocked = rate_limited_sources(self.db, self.now + timedelta(minutes=1))
        self.assertEqual(blocked, {"eastmoney"})
        with patch.object(ak, "stock_fund_flow_individual_hist_em") as fetch:
            result = fetch_domain("FUND_FLOW", "000001", "SZ", START, END, blocked_sources=blocked)
        fetch.assert_not_called()
        self.assertEqual((result.status, result.rate_limited_sources), ("RATE_LIMITED", ()))
        self.assertEqual(rate_limited_sources(self.db, self.now + timedelta(minutes=16)), set())

    def test_queued_scan_observes_rate_limit_persisted_while_waiting(self):
        queued_at = self.now
        observed_at = queued_at + timedelta(seconds=1)
        start, end = risk_window("DISCLOSURE", queued_at.date())

        @contextmanager
        def queued_lock():
            persist_risk_result(
                self.db, exchange="SH", symbol=CODE, domain="DISCLOSURE", window_start=start, window_end=end,
                result=RiskResult("RATE_LIMITED", rate_limited_sources=("eastmoney",)), fetched_at=observed_at,
            )
            self.db.commit()
            clock.now.return_value = observed_at + timedelta(seconds=1)
            yield

        with patch.object(risk_evidence, "datetime", wraps=datetime) as clock, \
                patch.object(risk_evidence, "_scan_lock", queued_lock()), \
                patch.object(risk_evidence, "fetch_domain", return_value=RiskResult("RATE_LIMITED")) as fetch:
            clock.now.return_value = queued_at
            risk_evidence.scan_holdings(self.db, [("SZ", "000001")], domains=("FINANCIAL",))
        self.assertEqual(fetch.call_args.kwargs["blocked_sources"], {"eastmoney"})
