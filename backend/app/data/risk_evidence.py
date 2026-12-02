from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, time, timedelta
from threading import Lock
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.data.risk_sources import RISK_DOMAINS, RiskResult, fetch_domain
from app.models.entities import RiskEvent, RiskFetchRecord


SHANGHAI = ZoneInfo("Asia/Shanghai")
_RATE_LIMIT_BACKOFF = timedelta(minutes=15)
_MAX_AGE = {
    "DISCLOSURE": timedelta(minutes=15),
    "REDUCTION": timedelta(minutes=15),
    "UNLOCK": timedelta(days=1),
    "FINANCIAL": timedelta(days=1),
    "FUND_FLOW": timedelta(days=1),
}
_SHORT_SCAN_INTERVAL = timedelta(minutes=5)
_scan_lock = Lock()


def _timestamp(now: datetime) -> str:
    return now.astimezone(UTC).isoformat(timespec="microseconds")


def risk_window(domain: str, day: date) -> tuple[date, date]:
    if domain == "UNLOCK":
        return day, day + timedelta(days=30)
    lookback = {"DISCLOSURE": 30, "REDUCTION": 30, "FINANCIAL": 550, "FUND_FLOW": 14}
    return day - timedelta(days=lookback[domain]), day


def _expected_window(domain: str, now: datetime) -> tuple[date, date]:
    local_now = now.astimezone(SHANGHAI)
    day = local_now.date()
    if domain == "FUND_FLOW":
        if local_now.time() < time(15):
            day -= timedelta(days=1)
        while day.weekday() > 4:
            day -= timedelta(days=1)
    return risk_window(domain, day)


def build_coverage_verdict(status: str, completeness: str, event_count: int = 0) -> str:
    if status == "OK" and completeness == "COMPLETE":
        return f"本窗口有 {event_count} 条证据" if event_count else "本窗口未检出"
    return f"覆盖缺口（{status} / {completeness}），请核查来源及数据时间"


def rate_limited_sources(db: Session, now: datetime) -> set[str]:
    recent = db.scalars(select(RiskFetchRecord.rate_limited_sources).where(
        RiskFetchRecord.fetched_at > _timestamp(now - _RATE_LIMIT_BACKOFF),
        RiskFetchRecord.fetched_at <= _timestamp(now),
    ))
    return {source for sources in recent for source in sources}


def _latest_records(db: Session, exchange: str, symbol: str) -> dict[str, RiskFetchRecord]:
    newest = select(func.max(RiskFetchRecord.id)).filter_by(exchange=exchange, symbol=symbol).group_by(
        RiskFetchRecord.domain,
    )
    return {row.domain: row for row in db.scalars(select(RiskFetchRecord).where(RiskFetchRecord.id.in_(newest)))}


def _expired(row: RiskFetchRecord, now: datetime) -> bool:
    fetched_at = datetime.fromisoformat(row.fetched_at)
    return (
        (row.domain != "FUND_FLOW" and now >= fetched_at + _MAX_AGE[row.domain])
        or (row.window_start, row.window_end) != _expected_window(row.domain, now)
        or _crossed_close(row.domain, fetched_at, now)
    )


def _crossed_close(domain: str, fetched_at: datetime, now: datetime) -> bool:
    local_now = now.astimezone(SHANGHAI)
    close = datetime.combine(local_now.date(), time(15), SHANGHAI)
    return domain == "FINANCIAL" and local_now.weekday() < 5 and fetched_at < close <= now


def _evidence_view(
    db: Session, exchange: str, symbol: str, domain: str, row: RiskFetchRecord | None, now: datetime,
) -> dict:
    start, end = _expected_window(domain, now)
    status, completeness, detail = "ERROR", "UNKNOWN", "尚无抓取记录"
    events = []
    if row is not None:
        start, end = row.window_start, row.window_end
        status, completeness, detail = row.status, row.completeness, row.detail
        if status in {"OK", "PARTIAL"} and _expired(row, now):
            status, completeness, detail = "STALE", "UNKNOWN", "已超出刷新时限或当前覆盖窗口"
        if row.evidence_refs:
            for event in db.scalars(select(RiskEvent).where(RiskEvent.id.in_(row.evidence_refs)).order_by(
                RiskEvent.event_date.desc(), RiskEvent.id.desc(),
            )):
                events.append({
                    "id": event.id, "fetch_id": event.fetch_id, "event_date": event.event_date.isoformat(),
                    "title": event.title, "source": event.source, "source_url": event.source_url,
                    "details": event.details,
                })
    return {
        "exchange": exchange, "symbol": symbol, "domain": domain,
        "window_start": start.isoformat(), "window_end": end.isoformat(),
        "fetch_id": row.id if row else None, "fetched_at": row.fetched_at if row else None,
        "as_of": row.as_of.isoformat() if row and row.as_of else None,
        "status": status, "completeness": completeness, "detail": detail,
        "evidence_refs": [event["id"] for event in events], "events": events,
        "verdict": build_coverage_verdict(status, completeness, len(events)),
    }


def latest_risk_evidence(
    db: Session, exchange: str, symbol: str, *, now: datetime | None = None,
) -> list[dict]:
    now = now or datetime.now(UTC)
    records = _latest_records(db, exchange, symbol)
    return [_evidence_view(db, exchange, symbol, domain, records.get(domain), now) for domain in RISK_DOMAINS]


def persist_risk_result(
    db: Session, *, exchange: str, symbol: str, domain: str, window_start: date, window_end: date,
    result: RiskResult, fetched_at: datetime,
) -> RiskFetchRecord:
    status, completeness, as_of, detail = result.status, result.completeness, result.as_of, result.detail
    carried_refs = []
    if status == "ERROR" and not result.events:
        cached = db.scalar(select(RiskFetchRecord).filter_by(
            exchange=exchange, symbol=symbol, domain=domain, status="OK", completeness="COMPLETE",
        ).order_by(RiskFetchRecord.id.desc()).limit(1))
        if cached is not None and _expired(cached, fetched_at):
            status, completeness, as_of = "STALE", "UNKNOWN", cached.as_of
            detail = f"刷新失败（ERROR）：{detail}。沿用抓取记录 #{cached.id} 的过期证据"
            carried_refs = cached.evidence_refs
    row = RiskFetchRecord(
        exchange=exchange, symbol=symbol, domain=domain, window_start=window_start, window_end=window_end,
        status=status, completeness=completeness, as_of=as_of, fetched_at=_timestamp(fetched_at), detail=detail,
        rate_limited_sources=sorted(set(result.rate_limited_sources)),
    )
    db.add(row)
    db.flush()
    events = [RiskEvent(fetch_id=row.id, **event) for event in result.events]
    db.add_all(events)
    db.flush()
    row.evidence_refs = [event.id for event in events] or carried_refs
    return row


def scan_holdings(
    db: Session, instruments: Iterable[tuple[str, str]], *, domains: Iterable[str] = RISK_DOMAINS,
    now: datetime | None = None, reuse_recent: bool = False,
    on_persisted: Callable[[Session, dict], None] | None = None,
) -> list[dict]:
    """Fetch each instrument once per domain. Call with a read-only session state."""
    domains = tuple(dict.fromkeys(domains))
    scans = []
    with _scan_lock:
        requested_at = now or datetime.now(UTC)
        windows = {domain: _expected_window(domain, requested_at) for domain in domains}
        blocked_sources = rate_limited_sources(db, requested_at)
        db.rollback()
        for exchange, symbol in dict.fromkeys(instruments):
            results = []
            cached_views = {}
            if reuse_recent:
                for domain, row in _latest_records(db, exchange, symbol).items():
                    if domain not in windows or (row.window_start, row.window_end) != windows[domain]:
                        continue
                    interval = _SHORT_SCAN_INTERVAL if _MAX_AGE[domain] < timedelta(days=1) else _MAX_AGE[domain]
                    fetched_at = datetime.fromisoformat(row.fetched_at)
                    if requested_at < fetched_at + interval and not _crossed_close(domain, fetched_at, requested_at):
                        cached_views[domain] = _evidence_view(db, exchange, symbol, domain, row, requested_at)
                db.rollback()
            disclosure: RiskResult | None = None
            for domain, (start, end) in windows.items():
                if domain in cached_views:
                    continue
                options = {"disclosure": disclosure} if domain == "REDUCTION" and disclosure is not None else {}
                result = fetch_domain(domain, symbol, exchange, start, end, blocked_sources=blocked_sources, **options)
                blocked_sources.update(result.rate_limited_sources)
                if domain == "DISCLOSURE":
                    disclosure = result
                results.append((domain, start, end, result, now or datetime.now(UTC)))
            for domain, start, end, result, fetched_at in results:
                row = persist_risk_result(
                    db, exchange=exchange, symbol=symbol, domain=domain, window_start=start, window_end=end,
                    result=result, fetched_at=fetched_at,
                )
                cached_views[domain] = _evidence_view(db, exchange, symbol, domain, row, fetched_at)
                if on_persisted is not None:
                    on_persisted(db, cached_views[domain])
            db.commit()
            scans.extend(cached_views[domain] for domain in domains)
    return scans
