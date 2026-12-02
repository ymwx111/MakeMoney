from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from threading import Lock
from typing import TYPE_CHECKING, Any
from sqlalchemy.orm import Session

from app.models.entities import AccountState, Position, TradeOrder, TradeProposal
from app.quant.risk import evaluate_trade_risk

if TYPE_CHECKING:
    from app.execution.bridge_client import QmtBridgeClient


_active_bridges: set[QmtBridgeClient] = set()
_active_bridges_lock = Lock()


def register_active_bridge(client: QmtBridgeClient) -> None:
    with _active_bridges_lock:
        _active_bridges.add(client)


def unregister_active_bridge(client: QmtBridgeClient) -> None:
    with _active_bridges_lock:
        _active_bridges.discard(client)


def close_active_bridges() -> None:
    with _active_bridges_lock:
        clients = list(_active_bridges)
    for client in clients:
        client.close()


class BrokerAdapter(ABC):
    """Unified execution gateway interface for Paper/Manual ledger and future QMT/PTrade brokers."""

    @abstractmethod
    def execute_order(
        self,
        db: Session,
        symbol: str,
        name: str,
        side: str,
        quantity: int,
        price: float,
        proposal_id: int | None = None,
        note: str = "",
    ) -> TradeOrder:
        raise NotImplementedError


class PaperManualBroker(BrokerAdapter):
    """
    Human-confirmed simulated / real-sync A-share ledger.
    - Tracks cash, positions, A-share T+1 available quantity, commission (min 5 CNY), stamp duty (0.05% sell).
    """

    COMMISSION_RATE = 0.00025
    STAMP_DUTY_RATE = 0.0005

    def _ensure_account(self, db: Session) -> AccountState:
        acc = db.get(AccountState, 1)
        if not acc:
            acc = AccountState(id=1)
            db.add(acc)
            db.commit()
            db.refresh(acc)
        return acc

    def refresh_t1_availability(self, db: Session) -> None:
        """Unlock shares bought on previous trading days for A-share T+1 settlement."""
        today = datetime.now().strftime("%Y-%m-%d")
        positions = db.query(Position).filter(Position.quantity > 0).all()
        changed = False
        for pos in positions:
            if pos.last_buy_date and pos.last_buy_date < today and pos.available_quantity < pos.quantity:
                pos.available_quantity = pos.quantity
                changed = True
        if changed:
            db.commit()

    def execute_order(
        self,
        db: Session,
        symbol: str,
        name: str,
        side: str,
        quantity: int,
        price: float,
        proposal_id: int | None = None,
        note: str = "",
    ) -> TradeOrder:
        self.refresh_t1_availability(db)
        acc = self._ensure_account(db)
        today = datetime.now().strftime("%Y-%m-%d")
        side_u = side.upper()

        risk = evaluate_trade_risk(db, symbol, name, side_u, price, quantity)
        if not risk["risk_passed"]:
            blocked = [c["detail"] for c in risk["checks"] if c["status"] == "BLOCK"]
            raise ValueError("硬风控拦截：" + "；".join(blocked))

        amount = round(price * quantity, 2)
        commission = max(5.0, round(amount * self.COMMISSION_RATE, 2))
        stamp_duty = round(amount * self.STAMP_DUTY_RATE, 2) if side_u == "SELL" else 0.0

        pos = db.query(Position).filter(Position.symbol == symbol).first()

        if side_u == "BUY":
            total_cost = amount + commission
            if total_cost > acc.cash:
                raise ValueError(f"可用资金不足：需要 ¥{total_cost:,.2f}，当前可用 ¥{acc.cash:,.2f}")
            acc.cash = round(acc.cash - total_cost, 2)
            if pos:
                new_qty = pos.quantity + quantity
                pos.avg_cost = round(((pos.avg_cost * pos.quantity) + total_cost) / new_qty, 3)
                pos.quantity = new_qty
                pos.last_price = price
                pos.last_buy_date = today
                # T+1: newly bought shares are NOT immediately available to sell today
            else:
                pos = Position(
                    symbol=symbol,
                    name=name,
                    quantity=quantity,
                    available_quantity=0,  # A-share T+1
                    avg_cost=round(total_cost / quantity, 3),
                    last_price=price,
                    last_buy_date=today,
                )
                db.add(pos)
        elif side_u == "SELL":
            if not pos or pos.available_quantity < quantity:
                avail = pos.available_quantity if pos else 0
                raise ValueError(f"A股 T+1 限制：当前可卖 {avail} 股，无法卖出 {quantity} 股")
            net_proceeds = amount - commission - stamp_duty
            realized = net_proceeds - (pos.avg_cost * quantity)
            acc.cash = round(acc.cash + net_proceeds, 2)
            acc.realized_pnl = round(acc.realized_pnl + realized, 2)
            pos.quantity -= quantity
            pos.available_quantity -= quantity
            pos.last_price = price
            if pos.quantity <= 0:
                pos.quantity = 0
                pos.available_quantity = 0
        else:
            raise ValueError(f"不支持的交易方向: {side}")

        order = TradeOrder(
            proposal_id=proposal_id,
            symbol=symbol,
            name=name,
            side=side_u,
            quantity=quantity,
            fill_price=price,
            amount=amount,
            commission=commission,
            stamp_duty=stamp_duty,
            broker_mode=acc.broker_mode,
            trade_date=today,
            note=note,
        )
        db.add(order)

        if proposal_id:
            prop = db.get(TradeProposal, proposal_id)
            if prop:
                prop.status = "CONFIRMED"
                prop.human_note = note
                prop.resolved_at = datetime.now()

        db.commit()
        db.refresh(order)
        return order


class QmtGatewayBroker(BrokerAdapter):
    """Reserved adapter for future integration with QMT (qmt-gateway) or PTrade live execution."""

    def execute_order(self, *args: Any, **kwargs: Any) -> TradeOrder:
        raise NotImplementedError("实盘 QMT/PTrade 网关接口已预留，当前处于人工确认模式。")


paper_broker = PaperManualBroker()
