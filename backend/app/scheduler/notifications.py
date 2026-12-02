from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta
from html import unescape
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, literal, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.models.entities import NotificationOutbox


SHANGHAI = ZoneInfo("Asia/Shanghai")
CHANNELS = frozenset({"feishu", "wecom"})
DAILY_QUOTA = 10
MAX_ATTEMPTS = 3
_LOOPBACK = re.compile(r"localhost|127\.0\.0\.1|\[::1\]", re.I)
_URL = re.compile(r"(?:[a-z][a-z\d+.-]*:)?//[^\s<>]+", re.I)
_READY = ("PENDING", "RETRY")
_MAX_CONTENT_BYTES = 4096


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _decoded(text: str) -> str:
    while (decoded := unescape(unquote(text))) != text:
        text = decoded
    return text


def public_source_url(value: str) -> str | None:
    if not isinstance(value, str) or not value or re.search(r"[\s<>()\\]", value):
        return None
    if _LOOPBACK.search(_decoded(value)):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        if parts.scheme not in {"http", "https"} or parts.username is not None or not host:
            return None
        try:
            return value if ipaddress.ip_address(host).is_global else None
        except ValueError:
            if re.fullmatch(r"[\d.]+", host):
                return None
            return value if "." in host and not host.endswith((".local", ".internal", ".lan")) else None
    except ValueError:
        return None


def _text(value: str) -> str:
    value = " ".join(_decoded(value).split())
    value = _URL.sub("[链接见来源]", value)
    value = _LOOPBACK.sub("[本地地址已隐藏]", value)
    return value.replace("<", "＜").replace(">", "＞").replace("[", "［").replace("]", "］")


def _assert_safe_payload(payload: dict) -> None:
    if _LOOPBACK.search(_decoded(json.dumps(payload, ensure_ascii=False))):
        raise ValueError("通知卡片包含本机地址")


def _action_payload(
    channel: str,
    title: str,
    account_id: int | None,
    facts: Sequence[str],
    source_urls: Sequence[str],
    todo_code: str,
) -> dict:
    title = _text(title)[:100]
    account = f"守护账户 ***{account_id % 100:02d}" if account_id is not None else "守护账户 ***"
    footer = ["**人工待办** · 在守护台核对风险证据与持仓", f"**本机待办编号** · {todo_code}"]
    lines = [f"**账户** · {account}"]
    if channel == "wecom":
        lines.insert(0, f"### {title}")
    links = list(dict.fromkeys(url for value in source_urls if (url := public_source_url(value))))
    # Reserve room for links and the local todo when a multi-holding brief is long.
    remaining = _MAX_CONTENT_BYTES - len("\n".join([*lines, *footer]).encode()) - 160
    links_remaining = 1400
    link_lines = []
    for index, url in enumerate(links, 1):
        line = f"- [公开来源 {index}]({url})"
        size = len(line.encode()) + 1
        if size > min(remaining, links_remaining):
            continue
        link_lines.append(line)
        remaining -= size
        links_remaining -= size
    fact_lines = []
    for value in facts:
        line = f"- {_text(value)[:600]}"
        size = len(line.encode()) + 1
        if size > remaining:
            break
        fact_lines.append(line)
        remaining -= size
    lines.extend(fact_lines)
    if len(fact_lines) < len(facts) or len(link_lines) < len(links):
        lines.append("更多证据和覆盖状态可在守护台简报查看。")
    content = "\n".join([*lines, *link_lines, *footer])
    if channel == "feishu":
        payload = {
            "msg_type": "interactive",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": title}},
                "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": content}}],
            },
        }
    else:
        payload = {"msgtype": "markdown", "markdown": {"content": content}}
    _assert_safe_payload(payload)
    return payload


def enqueue_notification(
    db: Session,
    *,
    event_key: str,
    account_id: int | None,
    trade_date: str,
    channel: str,
    title: str,
    facts: Sequence[str],
    source_urls: Sequence[str] = (),
    event_id: int | None = None,
    now: datetime | None = None,
    daily_quota: int = DAILY_QUOTA,
) -> NotificationOutbox | None:
    """Enqueue with the caller's transaction and a global Shanghai-day quota."""
    if channel not in CHANNELS:
        raise ValueError(f"不支持的通知渠道: {channel}")
    if not 0 <= daily_quota <= 999:
        raise ValueError("每日通知配额必须在 0 至 999 之间")
    now = now or datetime.now(UTC)
    local_day = now.astimezone(SHANGHAI).date()
    day_begin = datetime.combine(local_day, time.min, SHANGHAI)
    day_end = day_begin + timedelta(days=1)
    timestamp = _timestamp(now)
    # Use one write statement for quota, sequence allocation, and event deduplication.
    used = (
        select(func.count())
        .select_from(NotificationOutbox)
        .where(NotificationOutbox.created_at >= _timestamp(day_begin),
               NotificationOutbox.created_at < _timestamp(day_end))
        .scalar_subquery()
    )
    todo_code = literal(f"MM-{local_day:%Y%m%d}-") + func.printf("%03d", used + 1)
    row = db.scalars(
        insert(NotificationOutbox)
        .from_select(
            ["event_key", "account_id", "event_id", "trade_date", "channel", "todo_code", "payload",
             "delivery_state", "attempts", "next_attempt_at", "created_at", "updated_at"],
            select(literal(event_key), literal(account_id), literal(event_id), literal(trade_date),
                   literal(channel), todo_code, literal("{}"), literal("PENDING"), literal(0),
                   literal(timestamp), literal(timestamp), literal(timestamp)).where(used < daily_quota),
        )
        .on_conflict_do_nothing(index_elements=["event_key"])
        .returning(NotificationOutbox)
    ).one_or_none()
    if row is None:
        return db.scalar(select(NotificationOutbox).where(NotificationOutbox.event_key == event_key))
    row.payload = _action_payload(channel, title, account_id, facts, source_urls, row.todo_code)
    db.flush()
    return row


def post_webhook(url: str, channel: str, payload: dict) -> str | None:
    """Send a checked payload and return a safe error message if delivery failed."""
    try:
        _assert_safe_payload(payload)
        response = httpx.post(url, json=payload, timeout=10.0)
        if not 200 <= response.status_code < 300:
            return f"HTTP {response.status_code}"
        if channel not in CHANNELS:
            return None  # Legacy generic webhooks have no shared business response schema.
        body = response.json()
        key = "code" if channel == "feishu" else "errcode"
        code = body.get(key) if isinstance(body, dict) else None
        if type(code) is not int:
            return f"响应缺少数字业务码 {key}"
        return None if code == 0 else f"业务拒绝 {key}={code}"
    except httpx.TimeoutException:
        return "请求超时"
    except httpx.RequestError:
        return "网络请求失败"
    except (ValueError, httpx.InvalidURL):
        return "通知载荷或响应格式无效"


def deliver_notifications(
    db: Session, *, channel: str, url: str, now: datetime | None = None, limit: int = DAILY_QUOTA,
) -> int:
    """Claim due outbox rows, release SQLite before HTTP, and persist each outcome."""
    if channel not in CHANNELS or not url:
        return 0
    started = now or datetime.now(UTC)
    timestamp = _timestamp(started)
    db.execute(update(NotificationOutbox).where(
        NotificationOutbox.delivery_state == "SENDING",
        NotificationOutbox.updated_at < _timestamp(started - timedelta(minutes=5)),
    ).values(delivery_state="FAILED", last_error="上次投递结果未知，请人工核对", updated_at=timestamp,
             next_attempt_at=None))
    db.commit()
    due = (
        NotificationOutbox.channel == channel,
        NotificationOutbox.delivery_state.in_(_READY),
        NotificationOutbox.next_attempt_at <= timestamp,
        NotificationOutbox.attempts < MAX_ATTEMPTS,
    )
    ids = list(db.scalars(select(NotificationOutbox.id).where(*due).order_by(NotificationOutbox.id).limit(limit)))
    db.rollback()
    attempted = 0
    for row_id in ids:
        claim = db.execute(
            update(NotificationOutbox).where(NotificationOutbox.id == row_id, *due)
            .values(delivery_state="SENDING", attempts=NotificationOutbox.attempts + 1, updated_at=timestamp)
            .returning(NotificationOutbox.payload, NotificationOutbox.attempts)
        ).one_or_none()
        db.commit()
        if claim is None:
            continue
        attempted += 1

        error = post_webhook(url, channel, claim.payload)
        finished = now or datetime.now(UTC)
        next_attempt = finished + timedelta(seconds=30 * (2 ** (claim.attempts - 1)))
        state = "SENT" if error is None else "RETRY" if claim.attempts < MAX_ATTEMPTS else "FAILED"
        db.execute(update(NotificationOutbox).where(
            NotificationOutbox.id == row_id, NotificationOutbox.delivery_state == "SENDING",
            NotificationOutbox.attempts == claim.attempts,
        ).values(delivery_state=state, last_error=error, updated_at=_timestamp(finished),
                 next_attempt_at=_timestamp(next_attempt) if state == "RETRY" else None))
        db.commit()
    return attempted
