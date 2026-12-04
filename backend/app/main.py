from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.execution_routes import execution_router
from app.api.guardian_routes import guardian_router
from app.api.monitor_routes import monitor_router
from app.api.platform_routes import platform_router
from app.api.routes import router as api_router
from app.api.stock_chart import stock_chart_router
from app.api.team_routes import team_router
from app.api.agentteams_routes import agentteams_router
from app.core.database import SessionLocal, bootstrap_database
from app.core.config import settings
from app.core.runtime_guard import (
    LOOPBACK_ORIGIN_PATTERN,
    LOOPBACK_ORIGINS,
    SingleInstanceLock,
    require_loopback_origin_and_token,
)
from app.execution.broker import close_active_bridges
from app.execution.order_service import recover_pending_intents
from app.mcp.server import mcp_router
from app.models.entities import AccountState, WatchlistItem
from app.scheduler.jobs import scheduler, start_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


DEFAULT_STARTER_WATCHLIST = [
    ("600519", "贵州茅台", "白酒"),
    ("300750", "宁德时代", "电池"),
    ("600036", "招商银行", "银行"),
    ("002594", "比亚迪", "汽车整车"),
    ("601899", "紫金矿业", "工业金属"),
]


def _seed_defaults(*, recover_orders: bool = True) -> None:
    db = SessionLocal()
    try:
        if recover_orders:
            recover_pending_intents(db)
        if not db.get(AccountState, 1):
            db.add(AccountState(id=1, initial_capital=500_000.0, cash=500_000.0))
        if db.query(WatchlistItem).count() == 0:
            for sym, name, ind in DEFAULT_STARTER_WATCHLIST:
                db.add(WatchlistItem(symbol=sym, name=name, industry=ind, group_name="核心自选"))
        db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    preview = settings.preview_runtime_dir
    # A separate preview database has its own lock and does not start trading jobs.
    lock_path = preview / "preview.lock" if preview else None
    if preview:
        from pathlib import Path
        from sqlalchemy.engine import make_url

        url = make_url(settings.database_url)
        if (url.get_backend_name() != "sqlite" or not url.database
                or Path(url.database).resolve().parent != preview.resolve()):
            raise RuntimeError("Preview SQLite database must be inside PREVIEW_RUNTIME_DIR")
    with SingleInstanceLock(lock_path):
        app.state.instance_locked = True
        try:
            bootstrap_database()
            _seed_defaults(recover_orders=preview is None)
            if preview is None:
                start_scheduler()
            yield
        finally:
            try:
                if scheduler.running:
                    scheduler.shutdown(wait=True)
                    # A restarted scheduler needs a fresh thread pool.
                    scheduler.remove_executor("default", shutdown=False)
            finally:
                try:
                    close_active_bridges()
                finally:
                    app.state.instance_locked = False


app = FastAPI(
    title="MakeMoney - A股 AI 投研与半自动交易工作台",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    require_loopback_origin_and_token,
    allow_origins=LOOPBACK_ORIGINS,
    allow_origin_regex=LOOPBACK_ORIGIN_PATTERN,
)

app.include_router(api_router)
app.include_router(stock_chart_router)
app.include_router(team_router)
app.include_router(agentteams_router)
app.include_router(monitor_router)
app.include_router(platform_router)
app.include_router(guardian_router)
app.include_router(execution_router)
app.include_router(mcp_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "makemoney-backend"}


if settings.frontend_dist:
    app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="experience")
