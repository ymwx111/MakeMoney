from decimal import Decimal
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest

from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.core.database import create_database_engine
from app.execution.bridge_client import BridgeUnavailable, QmtBridgeClient
from app.execution.reconcile import BrokerReconciler
from app.models.entities import AccountHolding, BrokerEventLog, BrokerOrder, BrokerTrade, GuardianAccount
from qmt_bridge.protocol import BrokerQueryError


BACKEND = Path(__file__).resolve().parents[1]
BUY = dict(exchange="SZ", symbol="000001", side="BUY", quantity=100, price="10.25")


class BrokerReconcileTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        engine = create_database_engine(f"sqlite:///{(self.directory / 'local.db').as_posix()}")
        self.addCleanup(engine.dispose)
        config = Config(str(BACKEND / "alembic.ini"))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0005_broker_events")
        self.sessions = sessionmaker(engine, autoflush=False)

    def open_broker(self, ref="reconcile"):
        with self.sessions.begin() as db:
            account = GuardianAccount(name=ref, mode="QMT_SIM", broker_account_ref=ref)
            db.add(account)
            db.flush()
            account_id = account.id
        client = QmtBridgeClient(
            "simulator", ref, state_file=self.directory / f"{ref}.json", request_timeout=5, heartbeat_interval=0.2,
        )
        self.addCleanup(client.close)
        client.start()
        reconcile = BrokerReconciler(client, self.sessions, account_id)
        self.assertTrue(reconcile.sync())
        return client, reconcile, account_id

    def place(self, client, token="local-order", **overrides):
        client.request("PLACE_ORDER", **(BUY | overrides), short_remark_token=token)
        return next(row["broker_order_id"] for row in client.request("QUERY_ORDERS")
                    if row["short_remark_token"] == token)

    def external_order(self, client, **overrides):
        return client.request("SIM_EXTERNAL_ORDER", **(BUY | overrides))["broker_order_id"]

    def query_local(self, db, model, account_id):
        return list(db.scalars(select(model).where(model.account_id == account_id)))

    def assert_ledger_parity(self, client, account_id, *, historical_snapshot=None):
        snapshot = client.request("SNAPSHOT") if historical_snapshot is None else historical_snapshot
        with self.sessions() as db:
            account = db.get(GuardianAccount, account_id)
            holdings = self.query_local(db, AccountHolding, account_id)
            orders = self.query_local(db, BrokerOrder, account_id)
            trades = self.query_local(db, BrokerTrade, account_id)
            logs = [event for event in self.query_local(db, BrokerEventLog, account_id) if event.seq is not None]

        if historical_snapshot is None:
            self.assertEqual(Decimal(account.cash), Decimal(snapshot["cash"]))
            self.assertEqual(
                {(h.exchange, h.symbol): (h.quantity, h.sellable, Decimal(h.avg_cost)) for h in holdings},
                {(p["exchange"], p["symbol"]): (p["quantity"], p["sellable"], Decimal(p["avg_cost"]))
                 for p in snapshot["positions"]},
            )
        day = snapshot["broker_trading_day"]
        self.assertEqual(
            {(o.exchange, o.broker_order_id): (o.symbol, o.side, o.quantity, Decimal(o.price), o.filled_quantity,
                                               o.remaining_quantity, o.status, o.short_remark_token, o.source)
             for o in orders if o.broker_trading_day == day},
            {(o["exchange"], o["broker_order_id"]): (o["symbol"], o["side"], o["quantity"], Decimal(o["price"]),
                                                   o["filled_quantity"], o["quantity"] - o["filled_quantity"],
                                                   o["status"], o["short_remark_token"], o["source"])
             for o in snapshot["orders"]},
        )
        self.assertEqual(
            {(t.exchange, t.broker_trade_id): (t.broker_order_id, t.symbol, t.side, t.quantity, Decimal(t.price), t.source)
             for t in trades if t.broker_trading_day == day},
            {(t["exchange"], t["broker_trade_id"]): (t["broker_order_id"], t["symbol"], t["side"], t["quantity"],
                                                   Decimal(t["price"]), t["source"]) for t in snapshot["trades"]},
        )
        self.assertEqual(len({(event.session_epoch, event.seq) for event in logs}), len(logs))
        return snapshot

    def test_duplicate_and_reordered_updates_cannot_regress_partial_cancel(self):
        client, reconcile, account_id = self.open_broker()
        initial_cash = Decimal(client.request("SNAPSHOT")["cash"])
        client.request("SIM_FAULT", duplicate=True, out_of_order=True)
        order_id = self.place(client)
        client.request("SIM_FILL", broker_order_id=order_id, quantity=40)
        client.request("CANCEL_ORDER", broker_order_id=order_id)
        client.request("SIM_FAULT")
        events = client.drain_events()
        business = [e for e in events if e["name"] in {"ORDER_UPDATE", "TRADE_FILL"}]
        seqs = [e["seq"] for e in business]
        self.assertGreater(len(seqs), len(set(seqs)))
        self.assertTrue(any(left > right for left, right in zip(seqs, seqs[1:])))
        client.restore_events(events)

        self.assertTrue(reconcile.sync())
        self.assertEqual(Decimal(self.assert_ledger_parity(client, account_id)["cash"]), initial_cash - Decimal("410"))
        with self.sessions() as db:
            (order,) = self.query_local(db, BrokerOrder, account_id)
            (fill,) = self.query_local(db, BrokerTrade, account_id)
            self.assertEqual((order.status, order.filled_quantity, order.remaining_quantity), ("CANCELED", 40, 60))
            self.assertEqual(fill.quantity, 40)
            logs = self.query_local(db, BrokerEventLog, account_id)
            self.assertEqual({e.seq for e in logs if e.name in {"ORDER_UPDATE", "TRADE_FILL"}}, set(seqs))
            revision = db.get(GuardianAccount, account_id).revision
        client.restore_events(events)
        self.assertTrue(reconcile.sync())
        with self.sessions() as db:
            self.assertEqual(db.get(GuardianAccount, account_id).revision, revision)
            self.assertEqual(len(self.query_local(db, BrokerTrade, account_id)), 1)

    def test_dropped_external_fill_and_cancel_reconcile_without_dispatch(self):
        client, reconcile, account_id = self.open_broker()
        client.request("SIM_FAULT", drop=True)
        order_id = self.external_order(client)
        client.request("SIM_EXTERNAL_FILL", broker_order_id=order_id, quantity=55)
        client.request("SIM_EXTERNAL_CANCEL", broker_order_id=order_id)
        self.assertFalse(any(e["name"] == "TRADE_FILL" for e in client.drain_events()))

        self.assertTrue(reconcile.sync())
        snapshot = self.assert_ledger_parity(client, account_id)
        self.assertEqual(len(snapshot["orders"]), 1)
        self.assertEqual((snapshot["orders"][0]["source"], snapshot["orders"][0]["status"]), ("EXTERNAL", "CANCELED"))
        with self.sessions() as db:
            (fill,) = self.query_local(db, BrokerTrade, account_id)
            self.assertEqual((fill.source, fill.quantity), ("EXTERNAL", 55))

    def test_disconnect_allows_phone_side_fills_and_reconnect_recovers_them(self):
        client, reconcile, account_id = self.open_broker()
        client.request("SIM_DISCONNECT")
        order_id = self.external_order(client)
        client.request("SIM_EXTERNAL_FILL", broker_order_id=order_id, quantity=100)
        with self.assertRaises(BrokerQueryError):
            client.request("SNAPSHOT")
        self.assertFalse(reconcile.sync())
        with self.sessions() as db:
            self.assertEqual(self.query_local(db, BrokerTrade, account_id), [])
        client.request("SIM_RECONNECT")
        self.assertTrue(reconcile.sync())
        snapshot = self.assert_ledger_parity(client, account_id)
        self.assertEqual(snapshot["trades"][0]["source"], "EXTERNAL")

    def test_none_snapshot_preserves_verified_cash_and_positions_until_recovery(self):
        client, reconcile, account_id = self.open_broker()
        with self.sessions() as db:
            before_cash = db.get(GuardianAccount, account_id).cash
            before_revision = db.get(GuardianAccount, account_id).revision
        order_id = self.place(client)
        client.request("SIM_FILL", broker_order_id=order_id, quantity=40)
        client.request("SIM_FAULT", none_query="QUERY_TRADES")
        self.assertFalse(reconcile.sync())
        with self.sessions() as db:
            account = db.get(GuardianAccount, account_id)
            self.assertEqual(account.cash, before_cash)
            self.assertEqual(account.revision, before_revision)
            self.assertEqual(self.query_local(db, AccountHolding, account_id), [])
            (fill,) = self.query_local(db, BrokerTrade, account_id)
            self.assertEqual(fill.quantity, 40)
        client.request("SIM_FAULT")
        self.assertTrue(reconcile.sync())
        self.assert_ledger_parity(client, account_id)

    def test_cross_day_unknown_retains_unfilled_quantity_and_known_fills(self):
        client, reconcile, account_id = self.open_broker()
        order_id = self.place(client)
        client.request("SIM_FILL", broker_order_id=order_id, quantity=45)
        day = client.request("SNAPSHOT")["broker_trading_day"]
        self.assertTrue(reconcile.finalize_day(day))
        self.assertTrue(reconcile.finalize_day(day))
        client.request("SIM_ROLLOVER")
        self.assertEqual(client.request("QUERY_TRADES"), [])
        self.assertFalse(reconcile.finalize_day(day))
        self.assertTrue(reconcile.sync())
        with self.sessions() as db:
            (order,) = self.query_local(db, BrokerOrder, account_id)
            (fill,) = self.query_local(db, BrokerTrade, account_id)
            finalized = [e for e in self.query_local(db, BrokerEventLog, account_id) if e.name == "DAY_FINALIZED"]
            self.assertEqual((order.broker_trading_day, order.status, order.filled_quantity, order.remaining_quantity),
                             (day, "UNKNOWN", 45, 55))
            self.assertEqual((fill.broker_trading_day, fill.quantity), (day, 45))
            self.assertEqual([e.broker_trading_day for e in finalized], [day])
        sell_id = self.external_order(client, side="SELL", quantity=20)
        client.request("SIM_EXTERNAL_FILL", broker_order_id=sell_id, quantity=20)
        self.assertTrue(reconcile.sync())
        self.assert_ledger_parity(client, account_id)
        with self.sessions() as db:
            self.assertEqual({(t.side, t.quantity) for t in self.query_local(db, BrokerTrade, account_id)},
                             {("BUY", 45), ("SELL", 20)})

    def test_bridge_crash_restarts_with_new_epoch_and_recovers_dropped_fill(self):
        client, reconcile, account_id = self.open_broker()
        order_id = self.place(client)
        client.request("SIM_FILL", broker_order_id=order_id, quantity=40)
        client.request("SIM_FAULT", drop=True)
        client.request("SIM_FILL", broker_order_id=order_id, quantity=60)
        epoch = self.crash_and_wait_for_restart(client)
        with self.assertRaises((BridgeUnavailable, ValueError)):
            client.request("HEARTBEAT", session_epoch=epoch)
        self.assertTrue(reconcile.sync())
        snapshot = self.assert_ledger_parity(client, account_id)
        self.assertEqual([(t["broker_order_id"], t["quantity"]) for t in snapshot["trades"]], [(order_id, 40), (order_id, 60)])
        with self.sessions() as db:
            logs = [e for e in self.query_local(db, BrokerEventLog, account_id) if e.name == "TRADE_FILL"]
            self.assertEqual([(e.session_epoch, e.payload["quantity"]) for e in logs], [(epoch, 40)])

    def crash_and_wait_for_restart(self, client):
        epoch, pid = client.session_epoch, client.pid
        with self.assertRaises(BridgeUnavailable):
            client.request("SIM_CRASH")
        deadline = monotonic() + 5
        while (client.session_epoch == epoch or client.pid is None) and monotonic() < deadline:
            sleep(0.01)
        self.assertNotEqual(client.session_epoch, epoch)
        self.assertIsNotNone(client.pid)
        self.assertNotEqual(client.pid, pid)
        return epoch

    def test_50_randomized_callback_fault_replays_match_independent_broker_ledger(self):
        for seed in range(50):
            with self.subTest(seed=seed):
                rng = Random(seed)
                client, reconcile, account_id = self.open_broker(f"replay-{seed}")
                previous_day = None
                try:
                    step_count = rng.randrange(4, 8)
                    for step in range(step_count):
                        faults = {name: rng.choice([True, False]) for name in ("duplicate", "out_of_order", "drop")}
                        client.request("SIM_FAULT", **faults)
                        quantity = rng.randrange(2, 101)
                        symbol = rng.choice(["000001", "000333", "002594"])
                        price = str(Decimal(rng.randrange(300, 3000)) / 100)
                        side = "BUY"
                        if previous_day is not None and rng.random() < 0.6:
                            sellable = [p for p in client.request("QUERY_POSITIONS") if p["sellable"] >= 2]
                            if sellable:
                                position = rng.choice(sellable)
                                side, symbol, quantity = "SELL", position["symbol"], min(quantity, position["sellable"])
                        first_fill = rng.randrange(1, quantity)
                        order_details = dict(quantity=quantity, symbol=symbol, price=price, side=side)
                        disconnected = rng.random() < 0.15
                        external = disconnected or rng.choice([True, False])
                        if disconnected:
                            client.request("SIM_DISCONNECT")
                        if external:
                            order_id = self.external_order(client, **order_details)
                            fill, cancel = "SIM_EXTERNAL_FILL", "SIM_EXTERNAL_CANCEL"
                        else:
                            order_id = self.place(client, token=f"R{seed}-{step}", **order_details)
                            fill, cancel = "SIM_FILL", "CANCEL_ORDER"
                        client.request(fill, broker_order_id=order_id, quantity=first_fill)
                        if disconnected:
                            self.assertFalse(reconcile.sync())
                        elif rng.random() < 0.2:
                            client.request("SIM_FAULT", **faults, none_query=rng.choice([
                                "QUERY_TRADES", "QUERY_POSITIONS", "QUERY_ACCOUNT", "QUERY_ORDERS",
                            ]))
                            self.assertFalse(reconcile.sync())
                            client.request("SIM_FAULT", **faults)
                        elif rng.choice([True, False]):
                            self.assertTrue(reconcile.sync())
                        if rng.choice([True, False]):
                            client.request(fill, broker_order_id=order_id, quantity=quantity - first_fill)
                        else:
                            client.request(cancel, broker_order_id=order_id)
                        if disconnected:
                            client.request("SIM_RECONNECT")
                        if step == 0 and seed % 7 == 0:
                            self.crash_and_wait_for_restart(client)
                        if step == step_count // 2 and rng.choice([True, False]):
                            self.assertTrue(reconcile.sync())
                            previous_day = self.assert_ledger_parity(client, account_id)
                            client.request("SIM_ROLLOVER")
                    client.request("SIM_FAULT")
                    self.assertTrue(reconcile.sync())
                    self.assert_ledger_parity(client, account_id)
                    if previous_day is not None:
                        self.assert_ledger_parity(client, account_id, historical_snapshot=previous_day)
                    with self.sessions() as db:
                        revision = db.get(GuardianAccount, account_id).revision
                        trades = db.scalar(select(func.count()).select_from(BrokerTrade)
                                           .where(BrokerTrade.account_id == account_id))
                    self.assertGreaterEqual(trades, 4)
                    self.assertTrue(reconcile.sync())
                    with self.sessions() as db:
                        self.assertEqual(db.get(GuardianAccount, account_id).revision, revision)
                finally:
                    client.close()


if __name__ == "__main__":
    unittest.main()
