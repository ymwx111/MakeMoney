"""Versioned JSON-line messages for the inherited miniQMT bridge pipes."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from typing import Any, Literal, TypedDict, cast


PROTOCOL_VERSION = "1.0"
MessageKind = Literal["request", "response", "event"]


class Frame(TypedDict):
    version: str
    kind: MessageKind
    account_ref: str
    session_epoch: str
    seq: int
    ts: str
    request_id: str | None
    name: str
    payload: dict[str, Any]


class ProtocolError(ValueError):
    """An invalid or incompatible bridge message."""


class BrokerQueryError(RuntimeError):
    """Broker evidence is unavailable or ambiguous."""


def validate_token(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 20 or any(
        char < " " or char > "~" for char in value
    ):
        raise ProtocolError("short_remark_token must contain 1 to 20 printable ASCII characters")
    return value


def limit_terms(exchange: str, symbol: str, side: str, quantity: int, price: str) -> Decimal:
    if exchange not in ("SH", "SZ", "BJ") or not isinstance(symbol, str) or not (
        len(symbol) == 6 and symbol.isascii() and symbol.isdecimal()
    ):
        raise ProtocolError("invalid A-share exchange or symbol")
    if side not in ("BUY", "SELL") or type(quantity) is not int or quantity <= 0:
        raise ProtocolError("order requires a BUY or SELL side and positive integer quantity")
    return positive_price(price)


def positive_price(value: str) -> Decimal:
    if not isinstance(value, str):
        raise ProtocolError("price must be a decimal string")
    try:
        price = Decimal(value)
    except InvalidOperation as error:
        raise ProtocolError("invalid price") from error
    if not price.is_finite() or price <= 0:
        raise ProtocolError("price must be positive and finite")
    return price


def make_frame(
    kind: MessageKind,
    account_ref: str,
    session_epoch: str,
    seq: int,
    *,
    request_id: str | None = None,
    name: str,
    payload: dict[str, Any] | None = None,
) -> Frame:
    return {
        "version": PROTOCOL_VERSION,
        "kind": kind,
        "account_ref": account_ref,
        "session_epoch": session_epoch,
        "seq": seq,
        "ts": datetime.now(timezone.utc).isoformat(),
        "request_id": request_id,
        "name": name,
        "payload": payload if payload is not None else {},
    }


def _validate(frame: Any, *, validate_payload: bool) -> Frame:
    if not isinstance(frame, dict):
        raise ProtocolError("bridge message must be an object")
    if frame.get("version") != PROTOCOL_VERSION:
        raise ProtocolError("incompatible bridge protocol version")
    if frame.get("kind") not in ("request", "response", "event"):
        raise ProtocolError("invalid bridge message kind")
    for key in ("account_ref", "session_epoch", "name", "ts"):
        if not isinstance(frame.get(key), str) or not frame[key]:
            raise ProtocolError(f"missing or invalid {key}")
    try:
        if datetime.fromisoformat(frame["ts"]).utcoffset() is None:
            raise ValueError("timestamp needs a timezone")
    except ValueError as error:
        raise ProtocolError("invalid bridge timestamp") from error
    if type(frame.get("seq")) is not int or frame["seq"] < 1:
        raise ProtocolError("seq must be a positive integer")
    if not isinstance(frame.get("payload"), dict) or "request_id" not in frame:
        raise ProtocolError("missing request_id or invalid payload")
    request_id = frame["request_id"]
    if request_id is not None and (not isinstance(request_id, str) or not request_id):
        raise ProtocolError("invalid request_id")
    if frame["kind"] != "event" and request_id is None:
        raise ProtocolError("request and response messages require request_id")
    if validate_payload and frame["name"] == "PLACE_ORDER" and frame["kind"] == "request":
        validate_token(frame["payload"].get("short_remark_token"))
    return cast(Frame, frame)


def _reject_constant(value: str) -> None:
    raise ProtocolError(f"invalid JSON number {value}")


def encode(frame: Frame) -> str:
    try:
        return json.dumps(frame, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n"
    except (TypeError, ValueError) as error:
        raise ProtocolError("bridge message is not JSON serializable") from error


def decode(line: str, *, validate_payload: bool = True) -> Frame:
    try:
        frame = json.loads(line, parse_constant=_reject_constant)
    except json.JSONDecodeError as error:
        raise ProtocolError("invalid bridge JSON") from error
    return _validate(frame, validate_payload=validate_payload)
