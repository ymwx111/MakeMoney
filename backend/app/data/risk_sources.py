from __future__ import annotations

import html
import math
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from time import monotonic
from types import FunctionType
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pandas as pd

RISK_DOMAINS = ("DISCLOSURE", "REDUCTION", "UNLOCK", "FINANCIAL", "FUND_FLOW")
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_RATE_LIMIT = re.compile(
    r"too many requests|rate[ _-]?limit|throttl|(?:http\s*|\b)(?:403|429)\b|"
    r"限流|频率(?:过高|超限|限制)|(?:访问|请求)(?:过于|太|过)频繁|访问受限",
    re.IGNORECASE,
)
_DISCLOSURE_SIGNAL = re.compile(
    r"风险提示|特别处理|退市|立案|调查|处罚|监管函|问询函|冻结|违约|诉讼|"
    r"预亏|亏损|减持|债务逾期|无法表示意见|否定意见"
)
_DISCLOSURE_COLUMNS = ("代码", "公告标题", "公告时间", "公告链接")
_EM_NOTICE_COLUMNS = ("代码", "公告标题", "公告日期", "网址")
_PAGINATED_EASTMONEY = {
    "stock_ggcg_em", "stock_restricted_release_queue_em", "stock_financial_analysis_indicator_em",
}
_FINANCIAL_METRICS = (
    "TOTALOPERATEREVE", "PARENTNETPROFIT", "DEDUCTNP", "BASIC_EPS",
    "WEIGHTAVG_ROE", "DEBT_ASSET_RATIO", "YSTZ", "SJLTZ",
)


@dataclass
class RiskResult:
    status: str
    completeness: str = "UNKNOWN"
    as_of: date | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    detail: str = ""
    rate_limited_sources: tuple[str, ...] = ()


class _IncompleteResponse(ValueError):
    pass


class _RateLimited(ValueError):
    pass


class _SourceHTTP:
    """Validate the responses which AKShare 1.20.70 otherwise drops when building a DataFrame."""

    def __init__(self, http, symbol: str):
        self.http = http
        self.symbol = symbol
        self.deadline = monotonic() + 15
        self.total: int | None = None
        self.page_count: int | None = None
        self.pages: dict[int, list] = {}
        self.truncated = False

    def get(self, url, params=None, **kwargs):
        if isinstance(params, dict) and params.get("reportName") == "RPT_SHARE_HOLDER_INCREASE":
            # The public helper has no security argument. Use the upstream filter so
            # it does not paginate the entire market for each holding.
            params = {**params, "filter": f'{params["filter"]}(SECURITY_CODE="{self.symbol}")'}
        return self._request("get", url, params=params, **kwargs)

    def post(self, url, data=None, **kwargs):
        return self._request("post", url, data=data, **kwargs)

    def _request(self, method, url, **kwargs):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("risk source request deadline exceeded")
        kwargs["timeout"] = min(5, remaining)
        response = getattr(self.http, method)(url, **kwargs)
        if response.status_code in (403, 429):
            raise _RateLimited()
        if response.status_code >= 400 and _RATE_LIMIT.search(response.text[:2048]):
            raise _RateLimited()
        response.raise_for_status()

        # Only the Sina unlock adapter consumes HTML, and it still requires the
        # expected table schema. Every other source must return structured JSON.
        if "kind/xsjj/" in url:
            if _RATE_LIMIT.search(response.text[:2048]):
                raise _RateLimited()
            return response
        try:
            body = response.json()
        except ValueError:
            if _RATE_LIMIT.search(response.text[:2048]):
                raise _RateLimited() from None
            raise ValueError("upstream did not return JSON") from None
        if not isinstance(body, dict):
            raise ValueError("unexpected upstream response")
        if any(_RATE_LIMIT.search(str(body.get(key, ""))) for key in ("code", "message", "msg", "error")):
            raise _RateLimited()
        if body.get("success") is False:
            raise ValueError("upstream rejected the request")

        if "hisAnnouncement/query" in url:
            data = kwargs["data"]
            total = int(body["totalAnnouncement"])
            rows = body["announcements"] or []
            size = int(data["pageSize"])
            page = int(data["pageNum"])
            self._observe(page, math.ceil(total / size), total, rows)
            if len(rows) != min(size, max(total - (page - 1) * size, 0)):
                self.truncated = True
            if page >= (self.page_count or 0) and body.get("hasMore") is True:
                self.truncated = True
        elif urlsplit(url).hostname == "np-anotice-stock.eastmoney.com":
            data = body["data"]
            total = int(data["total_hits"])
            self._observe(int(kwargs["params"]["page_index"]), math.ceil(total / 100), total, data["list"])
        elif isinstance(body.get("result"), dict) and "pages" in body["result"]:
            result = body["result"]
            params = kwargs.get("params") or {}
            count = result.get("count")
            rows = result.get("data") or []
            if params.get("reportName") == "RPT_SHARE_HOLDER_INCREASE":
                if any("SECURITY_CODE" not in row for row in rows):
                    raise ValueError("upstream holding code column changed")
                if any(row["SECURITY_CODE"] != self.symbol for row in rows):
                    self.truncated = True
            self._observe(
                int(params.get("pageNumber") or params.get("p") or 1),
                int(result["pages"]), int(count) if count is not None else None, rows,
            )
        return response

    def _observe(self, page, page_count, total, rows):
        if not isinstance(rows, list) or page_count < 0 or (total is not None and total < 0):
            raise ValueError("invalid upstream pagination")
        if self.pages and (self.total != total or self.page_count != page_count):
            self.truncated = True
        if page > 1 and not rows:
            self.truncated = True
        if page in self.pages and self.pages[page] != rows:
            self.truncated = True
        self.total, self.page_count = total, page_count
        self.pages[page] = rows

    def complete(self, row_count: int) -> bool:
        if self.truncated or self.page_count is None:
            return False
        if self.page_count and (
            len(self.pages) != self.page_count or min(self.pages) != 1 or max(self.pages) != self.page_count
        ):
            return False
        observed = [row for page in self.pages.values() for row in page]
        if (
            row_count != len(observed)
            or (not self.page_count and row_count)
            or (self.total is not None and row_count != self.total)
        ):
            return False
        ids = [row.get("announcementId") for row in observed if isinstance(row, dict)]
        return not ids or all(item is None for item in ids) or (
            all(item is not None for item in ids) and len(set(ids)) == len(ids)
        )


def _with_http(function, transport, *helpers):
    # The locked AKShare adapters resolve http from their module globals. Give
    # only this call the validating transport so unrelated quote jobs can run
    # concurrently with their own HTTP defaults.
    namespace = {**function.__globals__, "http": transport}
    for name in helpers:
        helper = namespace[name]
        helper = getattr(helper, "__wrapped__", helper)
        namespace[name] = FunctionType(helper.__code__, namespace, argdefs=helper.__defaults__)
    return FunctionType(function.__code__, namespace, argdefs=function.__defaults__)


def _adapter(name, source, code, blocked_sources, **kwargs):
    if source in blocked_sources:
        return None, None, RiskResult("RATE_LIMITED", detail=f"{source} 限流退避中")
    try:
        import akshare as ak
        from akshare.utils import http

        function = getattr(ak, name)
        transport = None
        if isinstance(function, FunctionType) and function.__globals__.get("http") is http:
            transport = _SourceHTTP(http, code)
            helpers = {
                "stock_zh_a_disclosure_report_cninfo": ("__get_stock_json",),
                "stock_individual_notice_report": ("_stock_notice_report",),
            }.get(name, ())
            function = _with_http(function, transport, *helpers)
        try:
            frame = function(**kwargs)
        except (KeyError, ValueError):
            # Some AKShare adapters try to rename columns in a verified zero-row
            # response. The provider's validated count is the proof of emptiness.
            if transport is None or transport.total != 0 or not transport.complete(0):
                raise
            frame = pd.DataFrame()
        if not isinstance(frame, pd.DataFrame):
            raise ValueError("unexpected upstream data type")
        return frame, transport, None
    except Exception as exc:
        response = getattr(exc, "response", None)
        code = getattr(exc, "status_code", None) or getattr(response, "status_code", None)
        if (
            isinstance(exc, _RateLimited)
            or code in (403, 429, "403", "429")
            or type(exc).__name__.endswith("RateLimitError")
            or _RATE_LIMIT.search(str(exc))
        ):
            return None, None, RiskResult(
                "RATE_LIMITED", detail=f"{source} 上游限流", rate_limited_sources=(source,)
            )
        return None, None, RiskResult("ERROR", detail=f"{source} 数据请求失败（{type(exc).__name__}）")


def _day(value: Any) -> date | None:
    if value is None or pd.isna(value):
        return None
    parsed = pd.to_datetime(str(value), errors="coerce")
    return None if pd.isna(parsed) else parsed.date()


def _text(value: Any) -> str:
    return "" if value is None or pd.isna(value) else str(value).strip()


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) else None


def _validate_columns(frame, required, known=()):
    missing = set(required) - set(frame.columns)
    if not missing:
        return
    if set(frame.columns) - set(required) - set(known):
        raise ValueError("upstream columns changed")
    raise _IncompleteResponse("上游缺少必需字段")


def _event(title, event_date, source, source_url, **details):
    parsed = urlsplit(source_url)
    if (
        not title or event_date is None or parsed.scheme not in {"http", "https"}
        or not parsed.hostname or parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise _IncompleteResponse("证据缺少标题、数据日期或公开链接")
    return dict(title=title, event_date=event_date, source=source, source_url=source_url, details=details)


def _mapped(frame, transport, source, window, mapper, *, require_pagination=False):
    start, end = window
    partial = None
    if transport is not None and transport.page_count is not None:
        if not transport.complete(len(frame)):
            partial = "上游分页未完整返回"
    elif require_pagination:
        expected = frame.attrs.get("totalAnnouncement", frame.attrs.get("total_announcement"))
        if expected != len(frame) or frame.attrs.get("hasMore") is True:
            partial = "上游分页总数未获验证"
    if frame.empty and not (transport is not None and transport.complete(0)):
        # An empty frame can be a swallowed provider error. A verified total of
        # zero is needed before it is allowed to imply a negative result.
        expected = frame.attrs.get("totalAnnouncement", frame.attrs.get("total_announcement"))
        if expected != 0:
            partial = partial or "上游空表缺少完整性证明"

    events = []
    for row in frame.to_dict("records"):
        try:
            event = mapper(row)
        except _IncompleteResponse as exc:
            partial = str(exc)
            continue
        if event is not None and start <= event["event_date"] <= end:
            events.append(event)
    as_of = min(end, datetime.now(_SHANGHAI).date())
    if partial:
        return RiskResult("PARTIAL", "PARTIAL", as_of, events, f"{source} {partial}")
    return RiskResult("OK", "COMPLETE", as_of, events)


def _read(name, source, code, blocked, window, required, mapper, *, known=(), paginated=False, **kwargs):
    frame, transport, failure = _adapter(name, source, code, blocked, **kwargs)
    if failure:
        return failure
    try:
        if not (frame.empty and transport is not None and transport.complete(0)):
            _validate_columns(frame, required, known)
        return _mapped(
            frame, transport, source, window, mapper,
            require_pagination=paginated or (transport is not None and name in _PAGINATED_EASTMONEY),
        )
    except _IncompleteResponse as exc:
        return RiskResult("PARTIAL", "PARTIAL", detail=f"{source} {exc}")
    except (TypeError, ValueError, KeyError):
        return RiskResult("ERROR", detail=f"{source} 上游数据结构异常")


def _with_supplement(primary: RiskResult, supplement: RiskResult, events, *, optional=False):
    limited = tuple(sorted(set(primary.rate_limited_sources + supplement.rate_limited_sources)))
    if primary.status == "OK" and (optional or supplement.status == "OK"):
        return RiskResult("OK", "COMPLETE", primary.as_of, events, supplement.detail, limited)
    statuses = {primary.status, supplement.status}
    if optional:
        status = primary.status
    elif "RATE_LIMITED" in statuses:
        status = "RATE_LIMITED"
    elif "ERROR" in statuses:
        status = "ERROR"
    elif "STALE" in statuses:
        status = "STALE"
    elif "PARTIAL" in statuses or events:
        status = "PARTIAL"
    else:
        status = "UNSUPPORTED"
    details = "；".join(result.detail for result in (primary, supplement) if result.detail)
    as_of = max((result.as_of for result in (primary, supplement) if result.as_of), default=None)
    return RiskResult(status, "PARTIAL" if events or "PARTIAL" in statuses else "UNKNOWN",
                      as_of, events, details, limited)


def _disclosure(code, window, blocked):
    def notice(row, source, date_key, url_key):
        if _text(row["代码"]).zfill(6) != code:
            raise _IncompleteResponse("公告标的与请求标的不一致")
        title = html.unescape(re.sub(r"<[^>]+>", "", _text(row["公告标题"])))
        published = _text(row[date_key])
        published_day = _day(row[date_key])
        if published_day is None or not window[0] <= published_day <= window[1]:
            raise _IncompleteResponse("公告日期不在请求窗口内")
        return _event(
            title, published_day, source, _text(row[url_key]),
            published_at=published, risk_signal=bool(_DISCLOSURE_SIGNAL.search(title)),
            shareholder=_text(row.get("股东名称")), plan_key=_text(row.get("计划编号")),
        )

    dates = {"start_date": window[0].strftime("%Y%m%d"), "end_date": window[1].strftime("%Y%m%d")}
    primary = _read(
        "stock_zh_a_disclosure_report_cninfo", "cninfo", code, blocked, window,
        _DISCLOSURE_COLUMNS, lambda row: notice(row, "cninfo", "公告时间", "公告链接"),
        known=("简称", "股东名称", "计划编号"), paginated=True, symbol=code, **dates,
    )
    if primary.status == "OK":
        return primary
    backup = _read(
        "stock_individual_notice_report", "eastmoney", code, blocked, window,
        _EM_NOTICE_COLUMNS, lambda row: notice(row, "eastmoney", "公告日期", "网址"),
        known=("名称", "公告类型", "股东名称", "计划编号"),
        paginated=True, symbol=code, **dates,
    )
    seen = {(event["title"], event["event_date"]) for event in primary.events}
    return _with_supplement(
        primary, backup, primary.events + [
            event for event in backup.events if (event["title"], event["event_date"]) not in seen
        ], optional=True,
    )


def _reduction(code, window, blocked, disclosure):
    def reduction_notice(event):
        details = dict(event["details"])
        title = event["title"]
        stages = (
            ("TERMINATED", "终止|取消|撤回|提前结束"),
            ("COMPLETE", "完毕|完成|届满|期满|结果"),
            ("PROGRESS", "进展|过半"),
            ("PLAN", "预披露|拟减持|减持计划"),
        )
        details["plan_stage"] = next((stage for stage, pattern in stages if re.search(pattern, title)), "CHANGE")
        holder = re.search(r"股东([^，、（）()\s]{2,40}?)(?:拟)?减持", title)
        details["shareholder"] = details.get("shareholder") or (holder[1] if holder else "")
        reference = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日(?:披露|发布)", title)
        details["plan_key"] = details.get("plan_key") or (
            f"{reference[1]}-{int(reference[2]):02d}-{int(reference[3]):02d}" if reference else ""
        )
        return {**event, "details": details}

    def change(row):
        if _text(row["代码"]).zfill(6) != code:
            return None
        holder = _text(row["股东名称"])
        if not holder:
            raise _IncompleteResponse("减持记录缺少股东")
        start = _day(row.get("变动开始日"))
        end = _day(row.get("变动截止日"))
        announced = _day(row["公告日"])
        corroborating = notice_keys.get((holder, announced), set())
        plan_key = _text(row.get("计划编号")) or (
            next(iter(corroborating)) if len(corroborating) == 1 else f"{start or '?'}/{end or '?'}"
        )
        return _event(
            f"{holder} 减持变动", announced, "eastmoney",
            "https://data.eastmoney.com/executive/gdzjc.html",
            shareholder=holder, plan_key=plan_key, plan_stage="CHANGE",
            start_date=start.isoformat() if start else None, end_date=end.isoformat() if end else None,
            shares=_number(row.get("持股变动信息-变动数量")), risk_signal=True,
        )

    reused_disclosure = disclosure is not None
    if disclosure is None:
        disclosure = _disclosure(code, window, blocked)
    notices = [reduction_notice(event) for event in disclosure.events if "减持" in event["title"]]
    active_plans: dict[str, set[str]] = {}
    notice_keys: dict[tuple[str, date], set[str]] = {}
    for event in sorted(notices, key=lambda row: (row["event_date"], row["details"]["plan_stage"] != "PLAN")):
        details = event["details"]
        holder, stage = details["shareholder"], details["plan_stage"]
        plan_key = details["plan_key"]
        if holder:
            plans = active_plans.setdefault(holder, set())
            if stage == "PLAN":
                plan_key = plan_key or event["event_date"].isoformat()
                plans.add(plan_key)
            elif not plan_key and len(plans) == 1:
                plan_key = next(iter(plans))
            if stage in {"COMPLETE", "TERMINATED"}:
                plans.discard(plan_key)
            if plan_key and stage != "PLAN":
                notice_keys.setdefault((holder, event["event_date"]), set()).add(plan_key)
        # Ambiguous reports retain their announcement ID as standalone evidence.
        details["plan_key"] = plan_key or event["source_url"]
    changes = _read(
        "stock_ggcg_em", "eastmoney", code, blocked, window,
        ("代码", "股东名称", "公告日"), change,
        known=("名称", "最新价", "涨跌幅", "变动开始日", "变动截止日", "计划编号",
               "持股变动信息-增减", "持股变动信息-变动数量"), symbol="股东减持",
    )
    unique = {}
    for event in notices + changes.events:
        details = event["details"]
        key = (details["shareholder"], details["plan_key"], event["event_date"])
        if key in unique:
            existing = unique[key]["details"]
            existing.setdefault("corroborating_urls", [])
            if event["source_url"] != unique[key]["source_url"] and event["source_url"] not in existing["corroborating_urls"]:
                existing["corroborating_urls"].append(event["source_url"])
        else:
            unique[key] = event
    combined = _with_supplement(disclosure, changes, list(unique.values()))
    # A reused disclosure has already reported its observed limit to the caller.
    if reused_disclosure:
        combined.rate_limited_sources = changes.rate_limited_sources
    return combined


def normalize_unlock_shares(raw_value: Any, source: str) -> int:
    """Return exact shares from an AKShare Eastmoney (share) or Sina (万股) value."""
    if source.lower() not in {"eastmoney", "sina"}:
        raise ValueError("unknown unlock source")
    try:
        shares = Decimal.from_float(raw_value) if isinstance(raw_value, float) else Decimal(str(raw_value).replace(",", ""))
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("invalid unlock quantity") from exc
    if not shares.is_finite() or shares < 0:
        raise ValueError("invalid unlock quantity")
    if source.lower() == "sina":
        shares *= 10_000
    rounded = shares.to_integral_value()
    # The Eastmoney AKShare adapter can accumulate floating-point error when it
    # multiplies by 10,000. Only absorb the binary representation error.
    tolerance = Decimal(0)
    if isinstance(raw_value, float):
        tolerance = Decimal.from_float(math.ulp(raw_value)) * (10_000 if source.lower() == "sina" else 1)
    if abs(shares - rounded) > tolerance:
        raise ValueError("unlock quantity is not a whole share count")
    return int(rounded)


def _unlock(code, exchange, window, blocked):
    def release(row, source, date_key, url):
        if source == "sina" and _text(row.get("代码")).zfill(6) not in {"000000", code}:
            raise _IncompleteResponse("解禁标的与请求标的不一致")
        try:
            shares = normalize_unlock_shares(row["解禁数量"], source)
        except ValueError as exc:
            raise _IncompleteResponse("解禁股数无效") from exc
        return _event(
            f"限售解禁 {shares:,} 股", _day(row[date_key]), source, url, shares=shares,
            release_type=_text(row.get("限售股类型")), batch=_text(row.get("上市批次")),
            risk_signal=True,
        )

    east_url = f"https://data.eastmoney.com/dxf/q/{code}.html"
    east = _read(
        "stock_restricted_release_queue_em", "eastmoney", code, blocked, window,
        ("解禁时间", "解禁数量"), lambda row: release(row, "eastmoney", "解禁时间", east_url),
        known=("序号", "解禁股东数", "实际解禁数量", "未解禁数量", "实际解禁数量市值",
               "占总市值比例", "占流通市值比例", "解禁前一交易日收盘价", "限售股类型",
               "解禁前20日涨跌幅", "解禁后20日涨跌幅"),
        symbol=code,
    )
    sina_code = f"{exchange.lower()}{code}"
    sina_url = f"https://vip.stock.finance.sina.com.cn/q/go.php/vInvestConsult/kind/xsjj/index.phtml?symbol={sina_code}"
    sina = _read(
        "stock_restricted_release_queue_sina", "sina", code, blocked, window,
        ("解禁日期", "解禁数量"), lambda row: release(row, "sina", "解禁日期", sina_url),
        known=("代码", "名称", "解禁股流通市值", "上市批次", "公告日期"), symbol=sina_code,
    )
    matched = {(event["event_date"], event["details"]["shares"]): event for event in east.events}
    events = list(east.events)
    for event in sina.events:
        peer = matched.get((event["event_date"], event["details"]["shares"]))
        if peer:
            peer["details"]["corroborating_urls"] = [event["source_url"]]
        else:
            events.append(event)
    return _with_supplement(east, sina, events, optional=True)


def _financial(code, exchange, window, blocked):
    published_days = []
    today = datetime.now(_SHANGHAI).date()

    def report(row):
        period, published = _day(row["REPORT_DATE"]), _day(row["NOTICE_DATE"])
        if period is None or published is None or published < period:
            raise _IncompleteResponse("财报缺少有效报告期或披露日期")
        if published > min(today, window[1]):
            return None
        published_days.append(published)
        return _event(
            f"财务摘要 {period}", published, "eastmoney",
            f"https://emweb.securities.eastmoney.com/pc_hsf10/pages/index.html?type=web&code={exchange}{code}#/cwfx",
            report_period=period.isoformat(), publish_date=published.isoformat(),
            metrics={name: _number(row[name]) for name in _FINANCIAL_METRICS if name in row},
        )

    if exchange not in {"SH", "SZ"}:
        return RiskResult("UNSUPPORTED", detail=f"{exchange} 财务摘要暂未覆盖")
    east = _read(
        "stock_financial_analysis_indicator_em", "eastmoney", code, blocked, window,
        ("REPORT_DATE", "NOTICE_DATE"), report, symbol=f"{code}.{exchange}", indicator="按报告期",
        known=(*_FINANCIAL_METRICS, "SECUCODE", "SECURITY_CODE", "SECURITY_NAME_ABBR",
               "REPORT_TYPE", "UPDATE_DATE"),
    )
    east.as_of = max(published_days, default=None)
    if east.status == "OK":
        if east.events:
            return east
        east.status = "STALE" if east.as_of else "PARTIAL"
        east.completeness = "PARTIAL"
        east.detail = "当前窗口没有可核实披露日期的财报"
    if exchange != "SH":
        east.detail += "；新浪备源 UNSUPPORTED，仅支持沪市"
        return east
    frame, _, failure = _adapter("stock_financial_abstract", "sina", code, blocked, symbol=code)
    if failure:
        east.rate_limited_sources += failure.rate_limited_sources
        east.detail += f"；{failure.detail}"
        return east
    if {"选项", "指标"} <= set(frame.columns):
        # Sina labels each snapshot with a report period only. Keep that
        # distinction explicit so it cannot establish point-in-time coverage.
        periods = {period: label for label in frame.columns[2:] if (period := _day(label))}
        if periods:
            period = max(periods)
            east.detail += f"；新浪备源最近报告期 {period}，缺少公开披露日期"
            if window[0] <= period <= today <= window[1]:
                metrics = {
                    _text(name): _number(value)
                    for name, value in zip(frame["指标"], frame[periods[period]])
                    if _text(name) and _number(value) is not None
                }
                east.events.append(_event(
                    f"财务摘要 {period}（披露日期未核实）", period, "sina",
                    f"https://vip.stock.finance.sina.com.cn/corp/go.php/vFD_FinanceSummary/stockid/{code}.phtml",
                    report_period=period.isoformat(), publish_date=None, date_kind="REPORT_PERIOD", metrics=metrics,
                ))
                east.completeness = "PARTIAL"
        else:
            east.detail += "；新浪备源缺少有效报告期"
    else:
        east.detail += "；新浪备源数据结构异常"
    return east


def _fund_flow(code, exchange, window, blocked):
    if exchange not in {"SH", "SZ", "BJ"}:
        return RiskResult("UNSUPPORTED", detail=f"{exchange} 日频资金流暂未覆盖")
    now = datetime.now(_SHANGHAI)
    last_day = now.date() if now.time() >= time(15, 0) else now.date() - timedelta(days=1)
    end = min(window[1], last_day)
    while end.weekday() >= 5:
        end -= timedelta(days=1)

    def flow(row):
        day, net = _day(row["日期"]), _number(row["主力净流入-净额"])
        if day is None or net is None:
            raise _IncompleteResponse("日频资金流缺少日期或主力净流入")
        observed.add(day)
        return _event(
            f"日频主力净流入 {net:,.2f} 元", day, "eastmoney",
            f"https://data.eastmoney.com/zjlx/{code}.html",
            frequency="DAILY", as_of=day.isoformat(), main_net_inflow=net,
            main_net_inflow_pct=_number(row.get("主力净流入-净占比")),
        )

    observed: set[date] = set()
    result = _read(
        "stock_fund_flow_individual_hist_em", "eastmoney", code, blocked, (window[0], end),
        ("日期", "主力净流入-净额"), flow, symbol=code, market=exchange.lower(),
        known=("收盘价", "涨跌幅", "主力净流入-净占比", "超大单净流入-净额", "超大单净流入-净占比",
               "大单净流入-净额", "大单净流入-净占比", "中单净流入-净额", "中单净流入-净占比",
               "小单净流入-净额", "小单净流入-净占比"),
    )
    result.as_of = max((day for day in observed if day <= end), default=None)
    if result.status != "OK":
        return result
    if result.as_of is None or result.as_of < end:
        result.status, result.completeness = "STALE", "PARTIAL"
        result.detail = "日频资金流缺少最新已结束交易日数据"
    else:
        expected_days = (window[0] + timedelta(days=i) for i in range((end - window[0]).days + 1))
        if any(day.weekday() < 5 and day not in observed for day in expected_days):
            result.status, result.completeness = "PARTIAL", "PARTIAL"
            result.detail = "日频资金流窗口存在缺失日期，可能包含休市或停牌"
    return result


def fetch_domain(
    domain: str,
    symbol: str,
    exchange: str,
    start_date: date,
    end_date: date,
    *,
    blocked_sources: Collection[str] = (),
    disclosure: RiskResult | None = None,
) -> RiskResult:
    """Fetch one A-share domain with explicit evidence coverage and upstream failures."""
    from app.data.market_data import normalize_symbol

    code, exchange = normalize_symbol(symbol), exchange.upper()
    if not re.fullmatch(r"[0-9]{6}", code) or exchange not in {"SH", "SZ", "BJ"}:
        return RiskResult("UNSUPPORTED", detail="仅支持有效的 A 股标的")
    if start_date > end_date:
        return RiskResult("ERROR", detail="风险证据窗口起止日期无效")
    window = (start_date, end_date)
    if domain == "DISCLOSURE":
        return _disclosure(code, window, blocked_sources)
    if domain == "REDUCTION":
        return _reduction(code, window, blocked_sources, disclosure)
    if domain == "UNLOCK":
        return _unlock(code, exchange, window, blocked_sources)
    if domain == "FINANCIAL":
        return _financial(code, exchange, window, blocked_sources)
    if domain == "FUND_FLOW":
        return _fund_flow(code, exchange, window, blocked_sources)
    return RiskResult("UNSUPPORTED", detail=f"未知风险域 {domain}")
