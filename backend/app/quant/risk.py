from __future__ import annotations

from typing import Any
from sqlalchemy.orm import Session

from app.core.settings_store import get_runtime_settings
from app.data.market_data import get_limit_pct
from app.models.entities import AccountState, Position


def evaluate_trade_risk(
    db: Session,
    symbol: str,
    name: str,
    side: str,
    price: float,
    quantity: int,
    change_pct: float | None = None,
) -> dict[str, Any]:
    """
    Deterministic Hard Risk Guard.
    AI models can ONLY propose trades; this code-enforced guard decides PASS / WARN / BLOCK.
    """
    cfg = get_runtime_settings(db)
    account = db.get(AccountState, 1)
    if not account:
        account = AccountState(id=1)
        db.add(account)
        db.commit()
        db.refresh(account)

    positions = db.query(Position).filter(Position.quantity > 0).all()
    market_val_total = sum(p.quantity * (p.last_price or p.avg_cost) for p in positions)
    total_equity = max(1.0, account.cash + market_val_total)
    order_value = max(0.0, price * quantity)

    checks: list[dict[str, str]] = []
    has_block = False
    has_warn = False

    def add_check(rule: str, status: str, detail: str) -> None:
        nonlocal has_block, has_warn
        checks.append({"rule": rule, "status": status, "detail": detail})
        if status == "BLOCK":
            has_block = True
        elif status == "WARN":
            has_warn = True

    # 1. Lot size rule (A-share 100-share lots for BUY)
    if side == "BUY":
        if quantity < 100 or quantity % 100 != 0:
            add_check("A股整手规则", "BLOCK", f"买入股数 {quantity} 必须为 100 股整数倍")
        else:
            add_check("A股整手规则", "PASS", f"{quantity} 股符合整手交易要求")
    else:
        pos = next((p for p in positions if p.symbol == symbol), None)
        if not pos or pos.available_quantity < quantity:
            avail = pos.available_quantity if pos else 0
            add_check("T+1 可卖股数", "BLOCK", f"当前可卖 {avail} 股，不足拟卖出 {quantity} 股")
        else:
            add_check("T+1 可卖股数", "PASS", f"可卖 {pos.available_quantity} 股，满足 T+1 要求")

    # 2. ST / Delisting blacklist
    is_st = "ST" in name.upper() or "退" in name
    if side == "BUY" and cfg["block_st_stocks"] and is_st:
        add_check("ST/退市风险拦截", "BLOCK", f"{name} 触发 ST/退市风险黑名单，硬风控拦截")
    else:
        add_check("ST/退市风险拦截", "PASS", "非 ST 及退市风险警示标的")

    # 3. Cash & Position limits (for BUY)
    if side == "BUY":
        if order_value > account.cash:
            add_check("可用资金校验", "BLOCK", f"拟买入金额 ¥{order_value:,.0f} 超出可用现金 ¥{account.cash:,.0f}")
        else:
            add_check("可用资金校验", "PASS", f"现金充足 (可用 ¥{account.cash:,.0f})")

        existing_pos = next((p for p in positions if p.symbol == symbol), None)
        existing_val = (existing_pos.quantity * (existing_pos.last_price or existing_pos.avg_cost)) if existing_pos else 0.0
        new_single_pct = (existing_val + order_value) / total_equity
        max_single = float(cfg["max_single_position_pct"])
        if new_single_pct > max_single:
            add_check(
                "单票仓位上限",
                "BLOCK",
                f"成交后单票占比 {new_single_pct*100:.1f}% 超过上限 {max_single*100:.0f}%",
            )
        else:
            add_check(
                "单票仓位上限",
                "PASS",
                f"成交后单票占比 {new_single_pct*100:.1f}% (上限 {max_single*100:.0f}%)",
            )

        new_total_pct = (market_val_total + order_value) / total_equity
        max_total = float(cfg["max_total_position_pct"])
        if new_total_pct > max_total:
            add_check(
                "总仓位上限",
                "WARN",
                f"成交后总仓位 {new_total_pct*100:.1f}% 超过建议上限 {max_total*100:.0f}%",
            )
        else:
            add_check(
                "总仓位上限",
                "PASS",
                f"成交后总仓位 {new_total_pct*100:.1f}% (上限 {max_total*100:.0f}%)",
            )

    # 4. Price limit check
    if change_pct is not None:
        lim = get_limit_pct(symbol, name) * 100.0
        if side == "BUY" and change_pct >= lim - 0.5:
            add_check("涨跌停流动性校验", "WARN", f"当前涨幅 {change_pct:+.2f}% 逼近涨停({lim:.0f}%)，存在追高/封板买不进风险")
        elif side == "SELL" and change_pct <= -lim + 0.5:
            add_check("涨跌停流动性校验", "WARN", f"当前跌幅 {change_pct:+.2f}% 逼近跌停(-{lim:.0f}%)，可能无法成交")
        else:
            add_check("涨跌停流动性校验", "PASS", f"涨跌幅 {change_pct:+.2f}% 处于正常流动性区间")

    risk_level = "BLOCK" if has_block else ("WARN" if has_warn else "PASS")
    return {
        "risk_passed": not has_block,
        "risk_level": risk_level,
        "checks": checks,
    }
