from __future__ import annotations

import csv
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO
from pathlib import Path
from typing import Literal
from unicodedata import normalize
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException


StatementKind = Literal["HOLDING", "TRADE"]
StatementValues = dict[str, str | int | None]


@dataclass(frozen=True)
class StatementRow:
    row_number: int
    raw: dict[str, str]
    normalized: StatementValues
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ParsedStatement:
    kind: StatementKind
    rows: list[StatementRow]


_ALIASES = {
    "symbol": ("code", "stock_code", "证券代码", "股票代码", "股份代码", "代码"),
    "name": ("stock_name", "证券名称", "股票名称", "证券简称", "股票简称", "股份名称", "名称"),
    "exchange": ("market", "市场", "交易市场", "市场名称", "交易所", "证券市场"),
    "quantity": ("qty", "股票余额", "股份余额", "当前持仓", "持仓", "持仓数量", "持仓股数", "证券数量",
                 "股票数量", "参考持股", "数量", "成交数量", "成交股数"),
    "sellable": ("available", "available_quantity", "可用余额", "可用数量", "可用股份", "可用股数", "可卖数量", "可卖余额", "可用"),
    "avg_cost": ("cost", "成本价", "成本价格", "成本单价", "摊薄成本价", "保本价", "持仓均价", "持仓成本价", "均价"),
    "current_price": ("current", "当前价", "现价", "市价", "最新价", "参考市价"),
    "market_value": ("市值", "参考市值", "证券市值", "股票市值"),
    "trade_date": ("date", "成交日期", "交易日期", "发生日期", "业务日期", "日期"),
    "trade_time": ("time", "成交时间", "交易时间", "发生时间", "时间"),
    "broker_trade_id": ("trade_id", "成交编号", "成交序号", "成交号码", "成交号", "成交合同号", "成交合同编号", "成交单号"),
    "side": ("direction", "买卖方向", "买卖标志", "操作", "业务名称", "业务类型", "买卖", "交易方向", "成交方向"),
    "price": ("trade_price", "成交价格", "成交价", "交易价格"),
    "amount": ("trade_amount", "成交金额", "发生金额", "交易金额"),
    "commission": ("佣金", "手续费", "交易佣金"),
    "stamp_duty": ("印花税",),
    "transfer_fee": ("过户费",),
    "fees": ("total_fees", "费用合计", "费用总计", "总费用", "交易费用"),
}
_HEADERS = {alias: key for key, aliases in _ALIASES.items() for alias in (key, *aliases)}
_EXCHANGES = {
    "SH": {"SH", "SSE", "XSHG", "沪", "上海", "沪市", "沪A", "上海A", "上海A股", "上海证券交易所"},
    "SZ": {"SZ", "SZSE", "XSHE", "深", "深圳", "深市", "深A", "深圳A", "深圳A股", "深圳证券交易所"},
    "BJ": {"BJ", "BSE", "XBEI", "京", "北京", "北交所", "京市", "北京证券交易所"},
}
_SYMBOL = re.compile(r"(?:(SH|SZ|BJ)\.?\s*)?([0-9]{1,6})(?:\.(SH|SZ|BJ)|\.0+)?")
_TRAILERS = {"合计", "总计", "小计", "汇总", "总金额", "全部合计"}
_EMPTY = {"", "-", "--", "—", "N/A"}


def _cell_text(value: object) -> str:
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, float):
        return format(Decimal(str(value)), "f")
    return "" if value is None else str(value).strip().lstrip("\ufeff")


def _unwrap_excel_text(text: str) -> str:
    excel_text = re.fullmatch(r'="([^"]*)"', text)
    return excel_text[1].strip() if excel_text else text


def _literal(value: object) -> str:
    return _unwrap_excel_text(normalize("NFKC", _cell_text(value)).strip())


def normalize_instrument(symbol: object, exchange: object = None) -> tuple[str, str]:
    match = _SYMBOL.fullmatch(_literal(symbol).upper())
    if match is None:
        raise ValueError("无效的证券代码")
    prefix, code, suffix = match.groups()
    code = code.zfill(6)
    market = _literal(exchange).upper()
    explicit = next((name for name, aliases in _EXCHANGES.items() if market in aliases), None)
    if market not in _EMPTY and explicit is None:
        raise ValueError("无法识别的交易所")
    exchanges = {value for value in (explicit, prefix, suffix) if value}
    if len(exchanges) > 1:
        raise ValueError("证券代码与交易所不一致")
    if exchanges:
        return exchanges.pop(), code
    if code.startswith(("4", "8", "92")):
        return "BJ", code
    if code.startswith(("5", "6", "9")):
        return "SH", code
    if code.startswith(("0", "1", "2", "3")):
        return "SZ", code
    raise ValueError("请填写证券代码对应的交易所")


def _canonical_header(cell: object) -> str | None:
    name = re.sub(r"\s+", "", _literal(cell).lower())
    name = re.sub(r"\((?:人民币|元/股|元|股|份)\)$", "", name)
    return _HEADERS.get(name)


def statement_kind_for_header(cells: Sequence[object]) -> StatementKind | None:
    names = {_canonical_header(cell) for cell in cells}
    if {"symbol", "quantity", "trade_date", "price"} <= names:
        return "TRADE"
    if {"symbol", "quantity"} <= names and not names.intersection({"trade_date", "price", "broker_trade_id", "side"}):
        return "HOLDING"
    return None


def _number(value: str, key: str, *, optional: bool = False) -> Decimal | None:
    value = _literal(value)
    if optional and value.upper() in _EMPTY:
        return None
    if not re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", value):
        raise ValueError(f"{key} 数值无效")
    try:
        return Decimal(value.replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError(f"{key} 数值无效") from exc


def _quantity(value: str, key: str, *, optional: bool = False) -> int | None:
    number = _number(value, key, optional=optional)
    if number is None:
        return None
    if number != number.to_integral_value() or abs(number) > 2**63 - 1:
        raise ValueError(f"{key} 必须为有效整数")
    return int(number)


def _decimal_text(value: str, key: str, *, optional: bool = False) -> str | None:
    number = _number(value, key, optional=optional)
    return format(number, "f") if number is not None else None


def _trade_date(value: str) -> str:
    value = re.split(r"[T ]", _literal(value), maxsplit=1)[0]
    if re.fullmatch(r"[0-9]{8}", value):
        return date.fromisoformat(value).isoformat()
    match = re.fullmatch(r"([0-9]{4})[-/.年]([0-9]{1,2})[-/.月]([0-9]{1,2})日?", value)
    if match is None:
        raise ValueError("成交日期无效")
    return date(*(int(part) for part in match.groups())).isoformat()


def _trade_time(value: str) -> str | None:
    value = _literal(value)
    if value.upper() in _EMPTY:
        return None
    if value.isdigit() and len(value) in {5, 6}:
        value = value.zfill(6)
        value = f"{value[:2]}:{value[2:4]}:{value[4:]}"
    if re.fullmatch(r"[0-9]:.*", value):
        value = f"0{value}"
    return time.fromisoformat(value).isoformat()


def _trade_side(value: str) -> str:
    value = _literal(value).upper()
    if value in {"BUY", "B", "买", "买入", "证券买入", "股票买入", "普通买入"}:
        return "BUY"
    if value in {"SELL", "S", "卖", "卖出", "证券卖出", "股票卖出", "普通卖出"}:
        return "SELL"
    raise ValueError("无法识别的买卖方向")


def _normalize_row(kind: StatementKind, cells: dict[str, str]) -> StatementValues:
    exchange, symbol = normalize_instrument(cells.get("symbol"), cells.get("exchange"))
    quantity = _quantity(cells.get("quantity", ""), "quantity")
    assert quantity is not None
    normalized: StatementValues = {"symbol": symbol, "exchange": exchange, "quantity": quantity}
    if cells.get("name"):
        normalized["name"] = cells["name"]

    if kind == "HOLDING":
        if quantity < 0:
            raise ValueError("持仓数量不能为负数")
        if "sellable" in cells:
            sellable = _quantity(cells["sellable"], "sellable", optional=True)
            if sellable is not None and not 0 <= sellable <= quantity:
                raise ValueError("可卖数量必须介于零和持仓数量之间")
            normalized["sellable"] = sellable
        for key in ("avg_cost", "current_price", "market_value"):
            if key in cells:
                normalized[key] = _decimal_text(cells[key], key, optional=True)
        return normalized

    trade_id = _unwrap_excel_text(cells.get("broker_trade_id", ""))
    if trade_id.upper() in _EMPTY:
        raise ValueError("缺少券商成交编号")
    side = _trade_side(cells.get("side", ""))
    price = _number(cells.get("price", ""), "price")
    if quantity == 0 or (quantity < 0 and side == "BUY") or price is None or price <= 0:
        raise ValueError("成交数量或价格无效")
    normalized.update(
        quantity=abs(quantity), broker_trade_id=trade_id, side=side,
        trade_date=_trade_date(cells.get("trade_date", "")), price=format(price, "f"),
    )
    if "trade_time" in cells:
        normalized["trade_time"] = _trade_time(cells["trade_time"])
    for key in ("amount", "commission", "stamp_duty", "transfer_fee", "fees"):
        if key in cells:
            normalized[key] = _decimal_text(cells[key], key, optional=True)
    return normalized


def parse_statement_rows(rows: Iterable[Sequence[object]]) -> ParsedStatement:
    numbered_rows = enumerate(rows, start=1)
    for _, row in numbered_rows:
        if (kind := statement_kind_for_header(row)) is not None:
            headers = [_cell_text(cell) for cell in row]
            canonical = [_canonical_header(cell) for cell in row]
            break
    else:
        raise ValueError("未找到有效的持仓或交割单表头")

    parsed = []
    for row_number, row in numbered_rows:
        values = [_cell_text(cell) for cell in row]
        first = next((cell for cell in values if cell), "")
        if not first or _literal(first).rstrip(":") in _TRAILERS:
            continue
        if statement_kind_for_header(row) == kind:
            headers = values
            canonical = [_canonical_header(cell) for cell in row]
            continue
        raw = {}
        cells = {}
        for index, value in enumerate(values):
            header = headers[index] if index < len(headers) else ""
            label = header or f"column_{index + 1}"
            if label in raw:
                label = f"{label}_{index + 1}"
            raw[label] = value
            key = canonical[index] if index < len(canonical) else None
            if key and not cells.get(key):
                cells[key] = value
        try:
            if any(values[len(headers):]):
                raise ValueError("数据列超出表头，请为含逗号的 CSV 字段加引号")
            normalized = _normalize_row(kind, cells)
        except ValueError as exc:
            parsed.append(StatementRow(row_number, raw, {}, [str(exc)]))
        else:
            parsed.append(StatementRow(row_number, raw, normalized))
    return ParsedStatement(kind, parsed)


def _parse_text(text: str) -> ParsedStatement:
    for delimiter in (",", "\t", ";", "|"):
        try:
            rows = list(csv.reader(StringIO(text, newline=""), delimiter=delimiter))
        except csv.Error as exc:
            raise ValueError("无法读取文本表格") from exc
        if any(statement_kind_for_header(row) for row in rows):
            return parse_statement_rows(rows)
    return parse_statement_rows(re.split(r"\s+", line.strip()) for line in text.splitlines())


def _parse_xlsx(content: bytes) -> ParsedStatement:
    try:
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            return parse_statement_rows(workbook.active.iter_rows(values_only=True))
        finally:
            workbook.close()
    except (BadZipFile, InvalidFileException, KeyError, OSError, ParseError, RuntimeError) as exc:
        raise ValueError("无法读取 XLSX 文件") from exc


def _parse_xls(content: bytes) -> ParsedStatement:
    try:
        import xlrd
    except ImportError as exc:
        raise ValueError("读取 XLS 需要 xlrd，请另存为 XLSX 或 CSV 后导入") from exc

    def cell_value(cell: xlrd.sheet.Cell, datemode: int) -> object:
        if cell.ctype == xlrd.XL_CELL_DATE:
            stamp = xlrd.xldate_as_datetime(cell.value, datemode)
            return stamp.time() if 0 <= cell.value < 1 else stamp
        if cell.ctype == xlrd.XL_CELL_NUMBER and cell.value.is_integer():
            return int(cell.value)
        return cell.value

    try:
        with xlrd.open_workbook(file_contents=content, on_demand=True) as workbook:
            sheet = workbook.sheet_by_index(0)
            return parse_statement_rows(
                [cell_value(cell, workbook.datemode) for cell in row] for row in sheet.get_rows()
            )
    except (xlrd.XLRDError, IndexError, OSError) as exc:
        raise ValueError("无法读取 XLS 文件") from exc


def parse_statement(content: bytes | str, filename: str | None = None) -> ParsedStatement:
    if isinstance(content, str):
        return _parse_text(content.lstrip("\ufeff"))
    suffix = Path(filename or "").suffix.lower()
    if suffix == ".xlsx" or content.startswith(b"PK\x03\x04"):
        return _parse_xlsx(content)
    if suffix == ".xls" or content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return _parse_xls(content)
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            decoded = content.decode("gb18030")
        except UnicodeDecodeError as exc:
            raise ValueError("文件编码无法识别，请使用 UTF-8 或 GB18030") from exc
    return _parse_text(decoded)
