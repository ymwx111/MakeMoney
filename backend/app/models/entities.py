from __future__ import annotations

from datetime import date, datetime
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    DDL,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=func.now(), onupdate=func.now()
    )


class WatchlistItem(Base):
    __tablename__ = "watchlist"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    industry: Mapped[str] = mapped_column(String(64), default="")
    group_name: Mapped[str] = mapped_column(String(32), default="核心自选")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class MonitorRule(Base):
    __tablename__ = "monitor_rules"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    rule_type: Mapped[str] = mapped_column(String(32))
    threshold: Mapped[float] = mapped_column(Float)
    high_watermark: Mapped[float | None] = mapped_column(Float)
    action_side: Mapped[str] = mapped_column(String(8))
    quantity: Mapped[int] = mapped_column(Integer, default=100)
    execution_mode: Mapped[str] = mapped_column(String(24), default="NOTIFY_ONLY")
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=60)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", index=True)
    one_shot: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(Text, default="")
    trigger_count: Mapped[int] = mapped_column(Integer, default=0)
    last_triggered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class MonitorAlert(Base):
    __tablename__ = "monitor_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rule_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    alert_type: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(16), default="INFO")
    trigger_price: Mapped[float] = mapped_column(Float, default=0.0)
    change_pct: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str] = mapped_column(Text, default="")
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class TodayItemState(Base):
    __tablename__ = "today_item_states"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="CASCADE"))
    item_key: Mapped[str] = mapped_column(String(128))
    state: Mapped[str] = mapped_column(String(16))
    snooze_until: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[str] = mapped_column(String(64))

    __table_args__ = (Index("uq_today_item_states_scope", func.coalesce(account_id, -1), item_key, unique=True),)


class DailyAnalysisReport(Base):
    __tablename__ = "daily_analysis_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    latest_price: Mapped[float] = mapped_column(Float, default=0.0)
    change_pct: Mapped[float] = mapped_column(Float, default=0.0)

    # Rating: STRONG_BUY | BUY | HOLD | REDUCE | SELL
    rating: Mapped[str] = mapped_column(String(24), default="HOLD")
    confidence: Mapped[int] = mapped_column(Integer, default=50)  # 0-100
    score: Mapped[int] = mapped_column(Integer, default=50)       # 0-100

    # Structured agent outputs
    technical_summary: Mapped[str] = mapped_column(Text, default="")
    fundamental_summary: Mapped[str] = mapped_column(Text, default="")
    sentiment_summary: Mapped[str] = mapped_column(Text, default="")
    bull_thesis: Mapped[str] = mapped_column(Text, default="")
    bear_thesis: Mapped[str] = mapped_column(Text, default="")
    final_verdict: Mapped[str] = mapped_column(Text, default="")
    risk_warnings: Mapped[str] = mapped_column(Text, default="")

    suggested_action: Mapped[str] = mapped_column(String(16), default="HOLD")
    entry_price_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_price_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_loss_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    take_profit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    suggested_position_pct: Mapped[float] = mapped_column(Float, default=0.0)

    model_used: Mapped[str] = mapped_column(String(64), default="rule-engine")
    indicators_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class RecommendationRecord(Base):
    __tablename__ = "recommendations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    strategy_tag: Mapped[str] = mapped_column(String(64), default="综合精选")
    recommend_date: Mapped[str] = mapped_column(String(16), index=True)
    recommend_price: Mapped[float] = mapped_column(Float, default=0.0)
    ai_score: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(Text, default="")
    risk_note: Mapped[str] = mapped_column(Text, default="")

    # Automated post-recommendation performance tracking
    latest_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    return_t1: Mapped[float | None] = mapped_column(Float, nullable=True)
    return_t5: Mapped[float | None] = mapped_column(Float, nullable=True)
    return_t10: Mapped[float | None] = mapped_column(Float, nullable=True)
    return_t20: Mapped[float | None] = mapped_column(Float, nullable=True)
    current_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class BacktestRun(Base):
    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[str] = mapped_column(String(64), index=True)
    strategy_name: Mapped[str] = mapped_column(String(128))
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    stock_name: Mapped[str] = mapped_column(String(64), default="")
    start_date: Mapped[str] = mapped_column(String(16))
    end_date: Mapped[str] = mapped_column(String(16))
    initial_capital: Mapped[float] = mapped_column(Float, default=100_000.0)
    params_json: Mapped[str] = mapped_column(Text, default="{}")

    total_return_pct: Mapped[float] = mapped_column(Float, default=0.0)
    annual_return_pct: Mapped[float] = mapped_column(Float, default=0.0)
    benchmark_return_pct: Mapped[float] = mapped_column(Float, default=0.0)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0)
    sharpe_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    win_rate_pct: Mapped[float] = mapped_column(Float, default=0.0)
    profit_loss_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    total_trades: Mapped[int] = mapped_column(Integer, default=0)

    equity_curve_json: Mapped[str] = mapped_column(Text, default="[]")
    trades_json: Mapped[str] = mapped_column(Text, default="[]")
    ai_diagnosis: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class AccountState(Base):
    __tablename__ = "account_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    account_name: Mapped[str] = mapped_column(String(64), default="A股模拟与半自动账本")
    broker_mode: Mapped[str] = mapped_column(String(32), default="PAPER_MANUAL")
    initial_capital: Mapped[float] = mapped_column(Float, default=500_000.0)
    cash: Mapped[float] = mapped_column(Float, default=500_000.0)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=func.now(), onupdate=func.now()
    )


class Position(Base):
    __tablename__ = "positions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    available_quantity: Mapped[int] = mapped_column(Integer, default=0)  # A-share T+1
    avg_cost: Mapped[float] = mapped_column(Float, default=0.0)
    last_price: Mapped[float] = mapped_column(Float, default=0.0)
    last_buy_date: Mapped[str] = mapped_column(String(16), default="")
    stop_loss_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    take_profit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=func.now(), onupdate=func.now()
    )


class TradeProposal(Base):
    __tablename__ = "trade_proposals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    side: Mapped[str] = mapped_column(String(8))  # BUY | SELL
    source: Mapped[str] = mapped_column(String(32), default="AI_AGENT")  # AI_AGENT | STRATEGY | SCREENER
    suggested_price: Mapped[float] = mapped_column(Float, default=0.0)
    suggested_quantity: Mapped[int] = mapped_column(Integer, default=100)
    stop_loss_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    take_profit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence: Mapped[int] = mapped_column(Integer, default=60)
    rationale: Mapped[str] = mapped_column(Text, default="")

    # Deterministic Risk Guard results
    risk_passed: Mapped[bool] = mapped_column(Boolean, default=True)
    risk_level: Mapped[str] = mapped_column(String(16), default="PASS")  # PASS | WARN | BLOCK
    risk_checks_json: Mapped[str] = mapped_column(Text, default="[]")

    # Human-in-the-loop status: PENDING | CONFIRMED | REJECTED | EXPIRED
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    human_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TradeOrder(Base):
    __tablename__ = "trade_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    proposal_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    side: Mapped[str] = mapped_column(String(8))  # BUY | SELL
    quantity: Mapped[int] = mapped_column(Integer)
    fill_price: Mapped[float] = mapped_column(Float)
    amount: Mapped[float] = mapped_column(Float)
    commission: Mapped[float] = mapped_column(Float, default=0.0)
    stamp_duty: Mapped[float] = mapped_column(Float, default=0.0)
    broker_mode: Mapped[str] = mapped_column(String(32), default="PAPER_MANUAL")
    trade_date: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class SchedulerLog(Base):
    __tablename__ = "scheduler_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_name: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="SUCCESS")
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


DEFAULT_TEAM_SESSION_TITLE = "新投研会话"


class TeamSession(Base):
    __tablename__ = "team_sessions"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(128), default=DEFAULT_TEAM_SESSION_TITLE)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=func.now(), onupdate=func.now()
    )


class AgentTeamsSessionRoom(Base):
    __tablename__ = "agentteams_session_rooms"

    session_id: Mapped[int] = mapped_column(ForeignKey("team_sessions.id", ondelete="CASCADE"), primary_key=True)
    matrix_room_id: Mapped[str] = mapped_column(String(160))
    matrix_since: Mapped[str] = mapped_column(Text, server_default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class TeamMessage(Base):
    __tablename__ = "team_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(Integer, index=True)
    sender_role: Mapped[str] = mapped_column(String(32))
    sender_name: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text, default="")
    tool_calls_json: Mapped[str] = mapped_column(Text, default="[]")
    cards_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class TeamArtifact(Base):
    __tablename__ = "team_artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(Integer, index=True)
    artifact_type: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(128))
    ref_id: Mapped[str] = mapped_column(String(64), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class RealHolding(Base):
    __tablename__ = "real_holdings"
    __table_args__ = (UniqueConstraint("broker_name", "symbol"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(64))
    quantity: Mapped[int] = mapped_column(Integer)
    avg_cost: Mapped[float] = mapped_column(Float)
    stop_loss_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    take_profit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    broker_name: Mapped[str] = mapped_column(String(64), default="主券商")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), onupdate=func.now())


class DailyBriefing(Base):
    __tablename__ = "daily_briefings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16))
    trade_date: Mapped[str] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String(128))
    content: Mapped[str] = mapped_column(Text)
    summary_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class DeployedStrategy(Base):
    __tablename__ = "deployed_strategies"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[str] = mapped_column(String(64))
    strategy_name: Mapped[str] = mapped_column(String(128))
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    stock_name: Mapped[str] = mapped_column(String(64))
    params_json: Mapped[str] = mapped_column(Text, default="{}")
    allocated_capital: Mapped[float] = mapped_column(Float, default=100_000.0)
    execution_mode: Mapped[str] = mapped_column(String(24), default="NOTIFY_ONLY")
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", index=True)
    last_signal: Mapped[str] = mapped_column(String(32), default="NONE")
    last_signal_reason: Mapped[str] = mapped_column(Text, default="")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class TradeJournalMemory(Base):
    __tablename__ = "trade_journal_memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category: Mapped[str] = mapped_column(String(32), default="DISCIPLINE")
    title: Mapped[str] = mapped_column(String(128))
    content: Mapped[str] = mapped_column(Text)
    symbol: Mapped[str] = mapped_column(String(16), default="")
    source: Mapped[str] = mapped_column(String(24), default="USER")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class GuardianAccount(Base):
    __tablename__ = "guardian_accounts"
    __table_args__ = (
        CheckConstraint("mode IN ('MANUAL_TRACK', 'QMT_SIM', 'QMT_LIVE', 'PAPER')", name="ck_guardian_accounts_mode"),
        CheckConstraint("coverage IN ('FULL', 'PARTIAL')", name="ck_guardian_accounts_coverage"),
        UniqueConstraint("mode", "name", name="uq_guardian_accounts_mode_name"),
        UniqueConstraint("mode", "broker_account_ref", name="uq_guardian_accounts_broker_ref"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(16))
    broker_account_ref: Mapped[str | None] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(32), server_default="MANUAL_EDIT")
    revision: Mapped[int] = mapped_column(Integer, server_default="0")
    as_of: Mapped[str | None] = mapped_column(String(40))  # ISO 8601 with UTC offset
    coverage: Mapped[str] = mapped_column(String(16), server_default="PARTIAL")
    cash: Mapped[str | None] = mapped_column(Text)  # Exact decimal in CNY


class AccountHolding(Base):
    __tablename__ = "account_holdings"
    __table_args__ = (
        UniqueConstraint("account_id", "exchange", "symbol", name="uq_account_holdings_instrument"),
        UniqueConstraint("legacy_real_holding_id", name="uq_account_holdings_legacy_id"),
        Index("ix_account_holdings_exchange_symbol", "exchange", "symbol"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="CASCADE"))
    exchange: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(64), server_default="")
    quantity: Mapped[int | None] = mapped_column(Integer)
    sellable: Mapped[int | None] = mapped_column(Integer)
    avg_cost: Mapped[str | None] = mapped_column(Text)  # Exact decimal in CNY per share
    stop_loss_price: Mapped[str | None] = mapped_column(Text)
    take_profit_price: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str] = mapped_column(Text, server_default="")
    legacy_real_holding_id: Mapped[int | None] = mapped_column(Integer)


class HoldingImportBatch(Base):
    __tablename__ = "holding_import_batches"
    __table_args__ = (
        CheckConstraint("kind IN ('HOLDING', 'TRADE')", name="ck_holding_import_batches_kind"),
        CheckConstraint("coverage IN ('FULL', 'PARTIAL')", name="ck_holding_import_batches_coverage"),
        CheckConstraint("status IN ('PREVIEWED', 'CONFIRMED')", name="ck_holding_import_batches_status"),
        Index("ix_holding_import_batches_account_id", "account_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="CASCADE"))
    base_revision: Mapped[int] = mapped_column(Integer)
    source_kind: Mapped[str] = mapped_column(String(32))
    file_hash: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    coverage: Mapped[str] = mapped_column(String(16))
    captured_at: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16), server_default="PREVIEWED")
    warnings: Mapped[list[str]] = mapped_column(JSON)
    confirmation_summary: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class HoldingImportRow(Base):
    __tablename__ = "holding_import_rows"
    __table_args__ = (UniqueConstraint("batch_id", "row_number", name="uq_holding_import_rows_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("holding_import_batches.id", ondelete="CASCADE"))
    row_number: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))
    raw: Mapped[dict] = mapped_column(JSON)
    normalized: Mapped[dict] = mapped_column(JSON)
    warnings: Mapped[list[str]] = mapped_column(JSON)
    resolution: Mapped[str | None] = mapped_column(String(16))


class ManualTradeRecord(Base):
    __tablename__ = "manual_trade_records"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "trade_date", "exchange", "broker_trade_id", name="uq_manual_trade_records_broker_fill",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="CASCADE"))
    batch_id: Mapped[int] = mapped_column(ForeignKey("holding_import_batches.id", ondelete="CASCADE"))
    trade_date: Mapped[str] = mapped_column(String(10))
    trade_time: Mapped[str | None] = mapped_column(String(24))
    exchange: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(64), server_default="")
    broker_trade_id: Mapped[str] = mapped_column(String(128))
    side: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[int] = mapped_column(Integer)
    price: Mapped[str] = mapped_column(Text)
    amount: Mapped[str | None] = mapped_column(Text)
    commission: Mapped[str | None] = mapped_column(Text)
    stamp_duty: Mapped[str | None] = mapped_column(Text)
    transfer_fee: Mapped[str | None] = mapped_column(Text)
    fees: Mapped[str | None] = mapped_column(Text)


class RiskFetchRecord(Base):
    __tablename__ = "risk_fetch_records"
    __table_args__ = (
        CheckConstraint(
            "status IN ('OK', 'PARTIAL', 'STALE', 'RATE_LIMITED', 'ERROR', 'UNSUPPORTED')",
            name="ck_risk_fetch_records_status",
        ),
        CheckConstraint(
            "completeness IN ('COMPLETE', 'PARTIAL', 'UNKNOWN') AND (status = 'OK' OR completeness != 'COMPLETE')",
            name="ck_risk_fetch_records_completeness",
        ),
        CheckConstraint("window_start <= window_end", name="ck_risk_fetch_records_window"),
        Index("ix_risk_fetch_records_instrument_domain", "exchange", "symbol", "domain", "id"),
        Index("ix_risk_fetch_records_fetched_at", "fetched_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    exchange: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(16))
    domain: Mapped[str] = mapped_column(String(16))
    window_start: Mapped[date] = mapped_column(Date)
    window_end: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16))
    completeness: Mapped[str] = mapped_column(String(16))
    as_of: Mapped[date | None] = mapped_column(Date)
    fetched_at: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str] = mapped_column(Text, default="")
    evidence_refs: Mapped[list[int]] = mapped_column(JSON, default=list)
    rate_limited_sources: Mapped[list[str]] = mapped_column(JSON, default=list)


class RiskEvent(Base):
    __tablename__ = "risk_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    fetch_id: Mapped[int] = mapped_column(ForeignKey("risk_fetch_records.id", ondelete="CASCADE"), index=True)
    event_date: Mapped[date] = mapped_column(Date)
    title: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(32))
    source_url: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class NotificationOutbox(Base):
    __tablename__ = "notification_outbox"
    __table_args__ = (
        CheckConstraint("channel IN ('feishu', 'wecom')", name="ck_notification_outbox_channel"),
        CheckConstraint(
            "delivery_state IN ('PENDING', 'SENDING', 'RETRY', 'SENT', 'FAILED')",
            name="ck_notification_outbox_delivery_state",
        ),
        Index("ix_notification_outbox_delivery", "delivery_state", "next_attempt_at"),
        Index("ix_notification_outbox_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_key: Mapped[str] = mapped_column(String(160), unique=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="SET NULL"))
    event_id: Mapped[int | None] = mapped_column(ForeignKey("risk_events.id", ondelete="SET NULL"))
    trade_date: Mapped[str] = mapped_column(String(10))
    channel: Mapped[str] = mapped_column(String(16))
    todo_code: Mapped[str] = mapped_column(String(20), unique=True)
    payload: Mapped[dict] = mapped_column(JSON)
    delivery_state: Mapped[str] = mapped_column(String(16), default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[str | None] = mapped_column(String(40))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[str] = mapped_column(String(40))


class GuardianJournalScope(Base):
    __tablename__ = "guardian_journal_scopes"

    memory_id: Mapped[int] = mapped_column(ForeignKey("trade_journal_memories.id", ondelete="CASCADE"), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="RESTRICT"), index=True)


class BrokerOrder(Base):
    __tablename__ = "broker_orders"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "broker_trading_day", "exchange", "broker_order_id", name="uq_broker_orders_identity",
        ),
        UniqueConstraint("account_id", "short_remark_token", name="uq_broker_orders_remark_token"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="CASCADE"))
    broker_trading_day: Mapped[str] = mapped_column(String(10))
    exchange: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(16))
    broker_order_id: Mapped[str | None] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer)
    price: Mapped[str] = mapped_column(Text)
    filled_quantity: Mapped[int] = mapped_column(Integer, server_default="0")
    remaining_quantity: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    short_remark_token: Mapped[str | None] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(16))


class BrokerTrade(Base):
    __tablename__ = "broker_trades"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "broker_trading_day", "exchange", "broker_trade_id", name="uq_broker_trades_identity",
        ),
        Index("ix_broker_trades_order", "account_id", "broker_trading_day", "exchange", "broker_order_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="CASCADE"))
    broker_trading_day: Mapped[str] = mapped_column(String(10))
    exchange: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(16))
    broker_trade_id: Mapped[str] = mapped_column(String(64))
    broker_order_id: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer)
    price: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16))


class BrokerEventLog(Base):
    __tablename__ = "broker_event_logs"
    __table_args__ = (
        UniqueConstraint("session_epoch", "seq", name="uq_broker_event_logs_sequence"),
        Index("ix_broker_event_logs_account_day_name", "account_id", "broker_trading_day", "name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="CASCADE"))
    session_epoch: Mapped[str] = mapped_column(String(64))
    # Locally recorded day-end snapshots have no wire sequence.
    seq: Mapped[int | None] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(32))
    ts: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON)
    broker_trading_day: Mapped[str | None] = mapped_column(String(10))


class ExecutionHaltState(Base):
    __tablename__ = "execution_halts"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="CASCADE"))
    is_halted: Mapped[bool] = mapped_column(Boolean, server_default="1")
    reason: Mapped[str] = mapped_column(Text)
    triggered_by: Mapped[str] = mapped_column(String(64))
    triggered_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    resumed_by: Mapped[str | None] = mapped_column(String(64))
    resumed_at: Mapped[datetime | None] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (Index("uq_execution_halts_scope", func.coalesce(account_id, -1), unique=True),)


class ArmedConditionalOrder(Base):
    __tablename__ = "armed_conditional_orders"
    __table_args__ = (
        CheckConstraint("side = 'SELL'", name="ck_armed_conditions_sell"),
        CheckConstraint("rule_kind IN ('HARD_STOP_LOSS', 'TRAILING_TAKE_PROFIT')", name="ck_armed_conditions_kind"),
        CheckConstraint("quantity_cap > 0", name="ck_armed_conditions_quantity"),
        CheckConstraint("status IN ('ARMED', 'PAUSED', 'TRIGGERED', 'EXPIRED', 'REVOKED')", name="ck_armed_conditions_status"),
        Index("ix_armed_conditions_account_status", "account_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="RESTRICT"))
    symbol: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(64), server_default="")
    rule_kind: Mapped[str] = mapped_column(String(24))
    side: Mapped[str] = mapped_column(String(4), server_default="SELL")
    trigger_price: Mapped[str | None] = mapped_column(Text)
    trailing_pct: Mapped[str | None] = mapped_column(Text)
    high_watermark: Mapped[str | None] = mapped_column(Text)
    quantity_cap: Mapped[int] = mapped_column(Integer)
    min_price_floor: Mapped[str | None] = mapped_column(Text)
    grant_hash: Mapped[str] = mapped_column(String(64))
    armed_by: Mapped[str] = mapped_column(String(64))
    armed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(16), server_default="ARMED")
    pause_reason: Mapped[str | None] = mapped_column(Text)
    last_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_price: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class OrderIntent(Base):
    __tablename__ = "order_intents"
    __table_args__ = (
        CheckConstraint("side IN ('BUY', 'SELL')", name="ck_order_intents_side"),
        CheckConstraint("order_type = 'LIMIT'", name="ck_order_intents_type"),
        CheckConstraint("quantity > 0", name="ck_order_intents_quantity"),
        CheckConstraint(
            "status IN ('DRAFT', 'AUTHORIZED', 'RESERVED', 'DISPATCHING', 'ACKNOWLEDGED', 'PART_FILLED', "
            "'FILLED', 'CANCEL_PENDING', 'CANCELED', 'REJECTED', 'BLOCKED', 'UNKNOWN')",
            name="ck_order_intents_status",
        ),
        CheckConstraint(
            "length(client_order_token) BETWEEN 1 AND 20 AND client_order_token NOT GLOB '*[^A-Za-z0-9]*'",
            name="ck_order_intents_token",
        ),
        Index("ix_order_intents_account_symbol_status", "account_id", "symbol", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("guardian_accounts.id", ondelete="RESTRICT"))
    symbol: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(64), server_default="")
    side: Mapped[str] = mapped_column(String(4))
    order_type: Mapped[str] = mapped_column(String(12), server_default="LIMIT")
    price: Mapped[str] = mapped_column(Text)
    quantity: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(32))
    condition_id: Mapped[int | None] = mapped_column(ForeignKey("armed_conditional_orders.id", ondelete="RESTRICT"))
    grant_hash: Mapped[str | None] = mapped_column(String(64))
    confirmation_token_hash: Mapped[str | None] = mapped_column(String(64))
    account_revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), server_default="DRAFT")
    client_order_token: Mapped[str] = mapped_column(String(20), unique=True)
    broker_order_id: Mapped[str | None] = mapped_column(String(64))
    reserved_cash: Mapped[str] = mapped_column(Text, server_default="0")
    reserved_qty: Mapped[int] = mapped_column(Integer, server_default="0")
    risk_checks_json: Mapped[list[dict]] = mapped_column(JSON, server_default="[]")
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime)


# V1 DDL is shared with revision 0006 and must retain its historical schema contract.
# Reconciliation applies broker evidence with the ledger write, including callback-only syncs.
BROKER_INTENT_TRIGGER_DDL_V1 = {
    f"sync_order_intent_{operation.lower()}": f"""
        CREATE TRIGGER sync_order_intent_{operation.lower()}
        AFTER {operation} ON broker_orders
        WHEN NEW.source = 'PLATFORM' AND NEW.short_remark_token IS NOT NULL
          AND (NEW.broker_order_id IS NOT NULL OR NEW.status IN ('UNKNOWN', 'BLOCKED', 'REJECTED'))
        BEGIN
            UPDATE order_intents
            SET broker_order_id = COALESCE(NEW.broker_order_id, broker_order_id),
                status = NEW.status,
                reserved_cash = CASE WHEN NEW.status IN ('FILLED', 'CANCELED', 'REJECTED', 'BLOCKED')
                                     THEN '0' ELSE reserved_cash END,
                reserved_qty = CASE WHEN NEW.side = 'SELL' AND NEW.status NOT IN
                                         ('FILLED', 'CANCELED', 'REJECTED', 'BLOCKED')
                                    THEN NEW.remaining_quantity ELSE 0 END,
                updated_at = CURRENT_TIMESTAMP
            WHERE account_id = NEW.account_id AND client_order_token = NEW.short_remark_token
              AND symbol = NEW.symbol AND side = NEW.side AND quantity = NEW.quantity
              AND status IN ('DISPATCHING', 'UNKNOWN', 'ACKNOWLEDGED', 'PART_FILLED', 'CANCEL_PENDING');
        END
    """
    for operation in ("INSERT", "UPDATE")
}
OrderIntent.__table__.add_is_dependent_on(BrokerOrder.__table__)
for trigger_ddl in BROKER_INTENT_TRIGGER_DDL_V1.values():
    event.listen(OrderIntent.__table__, "after_create", DDL(trigger_ddl).execute_if(dialect="sqlite"))
