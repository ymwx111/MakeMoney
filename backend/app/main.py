from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.monitor_routes import monitor_router
from app.api.platform_routes import platform_router
from app.api.routes import router as api_router
from app.api.team_routes import team_router
from app.core.database import SessionLocal, init_db
from app.models.entities import AccountState, WatchlistItem
from app.scheduler.jobs import start_scheduler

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


def _seed_defaults() -> None:
    db = SessionLocal()
    try:
        if not db.get(AccountState, 1):
            db.add(AccountState(id=1, initial_capital=500_000.0, cash=500_000.0))
        if db.query(WatchlistItem).count() == 0:
            for sym, name, ind in DEFAULT_STARTER_WATCHLIST:
                db.add(WatchlistItem(symbol=sym, name=name, industry=ind, group_name="核心自选"))
        db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    _seed_defaults()
    start_scheduler()
    yield


app = FastAPI(
    title="MakeMoney - A股 AI 投研与半自动交易工作台",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)
app.include_router(team_router)
app.include_router(monitor_router)
app.include_router(platform_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "makemoney-backend"}
