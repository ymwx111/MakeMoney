from __future__ import annotations

import base64
import hashlib
import math
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from secrets import compare_digest
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AliasChoices, AwareDatetime, BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.api.platform_routes import _serialize
from app.core.database import get_db
from app.core.runtime_guard import get_local_session_token
from app.core.settings_store import session_token_is_required
from app.data.market_data import fetch_tencent_quotes
from app.data.risk_evidence import SHANGHAI, scan_holdings
from app.models.entities import AccountHolding, GuardianAccount, HoldingImportBatch, ManualTradeRecord
from app.portfolio.accounts import (
    PRICE_SCALE,
    RevisionConflictError,
    get_account_holding,
    get_guardian_account,
    list_account_holdings,
)
from app.portfolio.context import build_guardian_context, resolve_guardian_account
from app.portfolio.imports import (
    ImportNotFoundError,
    advance_manual_revision,
    confirm_import_batch,
    preview_import_batch,
)
from app.portfolio.ocr_adapter import OCRAdapter, RapidOCRAdapter, reconstruct_rows_from_boxes
from app.portfolio.statements import normalize_instrument, parse_statement, parse_statement_rows
from app.scheduler import jobs


guardian_router = APIRouter(prefix="/api", tags=["guardian"])
ShareCount = Annotated[int, Field(ge=0, le=2**63 - 1)]
HoldingPrice = Annotated[Decimal, Field(max_digits=22, decimal_places=4)]
RiskPrice = Annotated[Decimal, Field(ge=0, max_digits=22, decimal_places=4)]
Revision = Annotated[int, Field(ge=0, le=2**63 - 1)]
AccountId = Annotated[int, Field(gt=0, le=2**63 - 1)]
SourceKind = Literal["CSV", "EXCEL", "TEXT", "SCREENSHOT_OCR"]
Coverage = Literal["FULL", "PARTIAL"]


class HoldingValues(BaseModel):
    quantity: ShareCount | None = None
    sellable: ShareCount | None = None
    avg_cost: HoldingPrice | None = Field(None, validation_alias=AliasChoices("avg_cost", "cost"))
    stop_loss_price: RiskPrice | None = None
    take_profit_price: RiskPrice | None = None
    name: str = Field("", max_length=64)
    notes: str = ""


class HoldingEdit(HoldingValues):
    base_revision: Revision | None = Field(None, validation_alias=AliasChoices("base_revision", "revision"))


class HoldingItem(HoldingValues):
    symbol: str
    exchange: str | None = None
    quantity: ShareCount | None


class HoldingUpsert(HoldingItem):
    base_revision: Revision | None = Field(None, validation_alias=AliasChoices("base_revision", "revision"))


class HoldingBulkUpsert(BaseModel):
    holdings: list[HoldingItem] = Field(min_length=1)
    base_revision: Revision | None = Field(None, validation_alias=AliasChoices("base_revision", "revision"))


class ImportPreview(BaseModel):
    account_id: int = Field(gt=0, le=2**63 - 1)
    source_kind: SourceKind | None = None
    coverage: Coverage = "FULL"
    captured_at: AwareDatetime | None = None
    filename: str | None = None
    text: str | None = Field(None, validation_alias=AliasChoices("text", "content"))
    image_base64: str | None = None


class ImportConfirm(BaseModel):
    resolutions: dict[int, Literal["APPLY", "SKIP"]] | None = None


class RiskScanRequest(BaseModel):
    account_id: AccountId | None = None


def _overview_quotes(holdings: list[dict], now: datetime) -> dict[str, int]:
    codes = [f"{row['exchange'].lower()}{row['symbol']}" for row in holdings]
    try:
        quotes = fetch_tencent_quotes(codes, timeout=2.0) if codes else {}
    except Exception:
        quotes = {}
    local_now = now.astimezone(SHANGHAI)
    expected_day = local_now.date()
    if local_now.time() < time(9, 30):
        expected_day -= timedelta(days=1)
    while expected_day.weekday() > 4:
        expected_day -= timedelta(days=1)
    counts: dict[str, int] = {}
    for row, code in zip(holdings, codes, strict=True):
        quote = (quotes or {}).get(code) or {}
        price = quote.get("price")
        price = price if isinstance(price, (float, int)) and math.isfinite(price) and price > 0 else None
        change = quote.get("change_pct")
        change = change if isinstance(change, (float, int)) and math.isfinite(change) else None
        timestamp = None
        try:
            timestamp = datetime.fromisoformat(quote["as_of"]).astimezone(SHANGHAI) if quote.get("as_of") else None
        except (TypeError, ValueError):
            pass
        status = "ERROR" if price is None else "PARTIAL"
        if price is not None and timestamp is not None:
            intraday = local_now.weekday() < 5 and (
                time(9, 30) <= local_now.time() <= time(11, 30) or time(13) <= local_now.time() <= time(15)
            )
            stale = timestamp.date() < expected_day or (intraday and local_now - timestamp > timedelta(minutes=5))
            status = "STALE" if stale else "OK"
        as_of = timestamp.isoformat() if timestamp is not None else None
        row.update(
            current_price=price, current_change_pct=change, quote_status=status,
            quote_as_of=as_of, quote={"price": price, "change_pct": change, "status": status, "as_of": as_of},
            market_value=round(price * row["quantity"], 2) if price is not None and row["quantity"] is not None else None,
        )
        counts[status] = counts.get(status, 0) + 1
    return counts


@guardian_router.get("/guardian/overview")
def guardian_overview(
    account_id: Annotated[AccountId | None, Query()] = None, db: Session = Depends(get_db),
) -> dict:
    context = build_guardian_context(db, account_id)
    account = context["account"]
    if account_id is not None and account is None:
        raise HTTPException(status_code=404, detail="守护账户不存在")
    holdings = context["holdings"]
    briefing = None
    pending = 0
    if account is not None:
        latest = jobs.latest_guardian_briefing(db, account["id"])
        briefing = _serialize(latest) if latest is not None else None
        pending = db.scalar(select(func.count()).select_from(HoldingImportBatch).filter_by(
            account_id=account["id"], status="PREVIEWED",
        ))
    db.rollback()

    now = datetime.now(UTC)
    quote_counts = _overview_quotes(holdings, now)
    risk_counts: dict[str, int] = {}
    gaps = 0
    for entry in context["risk"]:
        status = entry["status"]
        risk_counts[status] = risk_counts.get(status, 0) + 1
        gaps += status != "OK" or entry["completeness"] != "COMPLETE"
    heartbeat = jobs.get_monitor_heartbeat()
    return {
        "account": account, "holdings": holdings, "latest_briefing": briefing, "pending_import_batches_count": pending,
        "monitor_host": {
            "heartbeat": heartbeat,
            "status": ("ERROR" if heartbeat is None else "STALE"
                       if now - datetime.fromisoformat(heartbeat) > timedelta(seconds=30) else "OK"),
        },
        "data_health": {"quotes": quote_counts, "risk": risk_counts, "risk_coverage_gaps": gaps},
    }


@guardian_router.post("/guardian/risk-scan")
def scan_guardian_risk(
    body: RiskScanRequest | None = None, account_id: Annotated[AccountId | None, Query()] = None,
    db: Session = Depends(get_db),
) -> dict:
    body_id = body.account_id if body is not None else None
    if body_id is not None and account_id is not None and body_id != account_id:
        raise HTTPException(status_code=422, detail="请求中的守护账户不一致")
    account = resolve_guardian_account(db, body_id or account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="守护账户不存在")
    selected_id = account.id
    holdings = list_account_holdings(db, selected_id)
    instruments = [(row.exchange, row.symbol) for row in holdings]
    db.rollback()
    return {"account_id": selected_id, "scans": scan_holdings(db, instruments)}


def _account_or_404(db: Session, account_id: int) -> GuardianAccount:
    account = get_guardian_account(db, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="守护账户不存在")
    return account


def _holding_or_404(db: Session, account_id: int, holding_id: int) -> AccountHolding:
    holding = db.get(AccountHolding, holding_id)
    if holding is None or holding.account_id != account_id:
        raise HTTPException(status_code=404, detail="持仓记录不存在")
    return holding


def _holding_dict(row: AccountHolding) -> dict[str, Any]:
    return {
        key: getattr(row, key) for key in (
            "id", "account_id", "exchange", "symbol", "name", "quantity", "sellable",
            "avg_cost", "stop_loss_price", "take_profit_price", "notes",
        )
    }


def _advance_revision(db: Session, account_id: int, expected: int) -> int:
    try:
        return advance_manual_revision(db, account_id, expected)
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ImportNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _apply_edits(row: AccountHolding, changes: dict[str, Any]) -> None:
    for key, value in changes.items():
        if isinstance(value, Decimal):
            value = format(value.quantize(PRICE_SCALE), "f")
        setattr(row, key, value)
    if row.quantity is not None and row.sellable is not None and row.sellable > row.quantity:
        if "sellable" in changes:
            raise HTTPException(status_code=422, detail="可卖数量不能超过持仓数量")
        if "quantity" in changes:
            row.sellable = None


@guardian_router.get("/guardian/accounts/{account_id}/holdings")
def list_guardian_holdings(account_id: int, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    account = _account_or_404(db, account_id)
    revision = account.revision
    holdings = [_holding_dict(row) for row in list_account_holdings(db, account_id)]
    db.rollback()
    codes = [f"{row['exchange'].lower()}{row['symbol']}" for row in holdings]
    quotes = fetch_tencent_quotes(codes) if codes else {}
    for row, code in zip(holdings, codes, strict=True):
        quote = quotes.get(code, {})
        price = quote.get("price")
        price = price if price is not None and math.isfinite(price) and price > 0 else None
        change = quote.get("change_pct")
        row.update(
            revision=revision,
            current_price=price,
            current_change_pct=change if change is not None and math.isfinite(change) else None,
            market_value=round(price * row["quantity"], 2)
            if price is not None and row["quantity"] is not None else None,
        )
    return holdings


@guardian_router.post("/guardian/accounts/{account_id}/holdings", status_code=201)
def upsert_guardian_holding(
    account_id: int, body: HoldingUpsert | HoldingBulkUpsert, db: Session = Depends(get_db),
) -> dict:
    account = _account_or_404(db, account_id)
    items = body.holdings if isinstance(body, HoldingBulkUpsert) else [body]
    try:
        instruments = [normalize_instrument(item.symbol, item.exchange) for item in items]
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if len(set(instruments)) != len(instruments):
        raise HTTPException(status_code=422, detail="同一批次不能重复更新同一证券")
    expected = account.revision if body.base_revision is None else body.base_revision
    revision = _advance_revision(db, account_id, expected)
    rows = []
    for (exchange, symbol), item in zip(instruments, items, strict=True):
        row = get_account_holding(db, account_id, exchange, symbol)
        if row is None:
            row = AccountHolding(account_id=account_id, exchange=exchange, symbol=symbol)
            db.add(row)
        _apply_edits(row, item.model_dump(exclude_unset=True, exclude={"base_revision", "exchange", "symbol"}))
        rows.append(row)
    db.flush()
    holdings = [{**_holding_dict(row), "revision": revision} for row in rows]
    db.commit()
    return {"holdings": holdings, "revision": revision} if isinstance(body, HoldingBulkUpsert) else holdings[0]


@guardian_router.patch("/guardian/accounts/{account_id}/holdings/{holding_id}")
def edit_guardian_holding(
    account_id: int, holding_id: int, body: HoldingEdit, db: Session = Depends(get_db),
) -> dict:
    account = _account_or_404(db, account_id)
    changes = body.model_dump(exclude_unset=True, exclude={"base_revision"})
    if not changes:
        raise HTTPException(status_code=422, detail="请提供要修改的持仓字段")
    expected = account.revision if body.base_revision is None else body.base_revision
    revision = _advance_revision(db, account_id, expected)
    row = _holding_or_404(db, account_id, holding_id)
    _apply_edits(row, changes)
    result = {**_holding_dict(row), "revision": revision}
    db.commit()
    return result


@guardian_router.delete("/guardian/accounts/{account_id}/holdings/{holding_id}")
def delete_guardian_holding(
    account_id: int, holding_id: int, base_revision: Annotated[Revision | None, Query()] = None,
    db: Session = Depends(get_db),
) -> dict:
    account = _account_or_404(db, account_id)
    expected = account.revision if base_revision is None else base_revision
    revision = _advance_revision(db, account_id, expected)
    db.delete(_holding_or_404(db, account_id, holding_id))
    db.commit()
    return {"ok": True, "revision": revision}


@lru_cache(maxsize=1)
def get_ocr_adapter() -> OCRAdapter:
    return RapidOCRAdapter()


def _require_import_token(request: Request) -> None:
    # Import routes live outside the /api/guardian path covered by the middleware.
    tokens = request.headers.getlist("X-MakeMoney-Token")
    if (session_token_is_required() or tokens) and not (
        len(tokens) == 1 and tokens[0].isascii() and compare_digest(tokens[0], get_local_session_token())
    ):
        raise HTTPException(status_code=403, detail="Invalid or missing local session token")


def _preview(
    db: Session, body: ImportPreview, content: bytes | str, source: SourceKind, adapter: OCRAdapter,
) -> dict:
    payload = content.encode("utf-8") if isinstance(content, str) else content
    coverage = body.coverage
    try:
        if source == "SCREENSHOT_OCR":
            result = adapter.recognize(payload)
            if result.status != "OK":
                raise HTTPException(status_code=422, detail={"status": result.status, "message": result.message})
            statement = parse_statement_rows(reconstruct_rows_from_boxes(result.boxes))
            coverage = "PARTIAL"
        else:
            statement = parse_statement(content, body.filename)
        preview = preview_import_batch(
            db, body.account_id, statement, source_kind=source, coverage=coverage,
            file_hash=hashlib.sha256(payload).hexdigest(),
            captured_at=body.captured_at.isoformat() if body.captured_at else None,
        )
        db.commit()
        return preview
    except ImportNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@guardian_router.post("/holding-imports/preview", dependencies=[Depends(_require_import_token)])
async def preview_guardian_import(
    request: Request, db: Session = Depends(get_db), adapter: OCRAdapter = Depends(get_ocr_adapter),
) -> dict:
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    file_content = None
    try:
        if media_type == "multipart/form-data":
            async with request.form() as form:
                values = dict(form)
                upload = values.pop("file", None)
                if isinstance(upload, UploadFile):
                    values["filename"] = upload.filename
                    file_content = await upload.read()
                elif upload is not None:
                    raise ValueError("file 必须是上传文件")
                body = ImportPreview.model_validate(values)
        elif media_type == "application/json":
            body = ImportPreview.model_validate(await request.json())
        else:
            raise HTTPException(status_code=415, detail="请提供 JSON 或 multipart/form-data")
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_input=False, include_context=False)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if sum(item is not None for item in (file_content, body.text, body.image_base64)) != 1:
        raise HTTPException(status_code=422, detail="请提供一个文件、一段文本或一张截图")
    suffix = (body.filename or "").lower().rsplit(".", 1)[-1]
    source = body.source_kind or (
        "SCREENSHOT_OCR" if body.image_base64 is not None or suffix in {"png", "jpg", "jpeg", "webp", "gif", "bmp"}
        else "EXCEL" if suffix in {"xlsx", "xls"} else "CSV" if suffix == "csv" else "TEXT"
    )
    if body.image_base64 is not None:
        if source != "SCREENSHOT_OCR":
            raise HTTPException(status_code=422, detail="截图来源须为 SCREENSHOT_OCR")
        image = body.image_base64
        try:
            content = base64.b64decode(image.partition(",")[2] if image.startswith("data:image/") else image, validate=True)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="图片 base64 编码无效") from exc
    else:
        content = file_content if file_content is not None else body.text
    if not content or (source == "SCREENSHOT_OCR" and not isinstance(content, bytes)):
        raise HTTPException(status_code=422, detail="请提供非空的导入内容或截图文件")
    return await run_in_threadpool(_preview, db, body, content, source, adapter)


@guardian_router.post("/holding-imports/{batch_id}/confirm", dependencies=[Depends(_require_import_token)])
def confirm_guardian_import(batch_id: int, body: ImportConfirm | None = None, db: Session = Depends(get_db)) -> dict:
    try:
        result = confirm_import_batch(db, batch_id, body.resolutions if body else None)
        db.commit()
        return result
    except ImportNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@guardian_router.get("/guardian/accounts/{account_id}/manual-trades")
def list_manual_trades(account_id: int, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    _account_or_404(db, account_id)
    rows = db.scalars(
        select(ManualTradeRecord).filter_by(account_id=account_id)
        .order_by(ManualTradeRecord.trade_date.desc(), ManualTradeRecord.trade_time.desc(), ManualTradeRecord.id.desc())
    )
    return [{column.name: getattr(row, column.name) for column in ManualTradeRecord.__table__.columns} for row in rows]
