from __future__ import annotations

import os
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data_cache"
DATA_DIR.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "MakeMoney"
    app_env: str = "development"
    database_url: str = f"sqlite:///{(DATA_DIR / 'makemoney.db').as_posix()}"
    database_backup_dir: Path | None = None
    enforce_session_token: bool = False
    preview_runtime_dir: Path | None = None
    frontend_dist: Path | None = None

    # DeepSeek default LLM config (OpenAI-compatible)
    llm_provider: str = "deepseek"
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_fast_model: str = "deepseek-chat"
    llm_reasoning_model: str = "deepseek-reasoner"

    # Data sources
    primary_data_source: str = "akshare"
    tushare_token: str = ""

    # Hard risk controls (deterministic, AI cannot bypass)
    initial_capital: float = 500_000.0
    max_single_position_pct: float = 0.20
    max_total_position_pct: float = 0.80
    max_daily_drawdown_pct: float = 0.05
    min_cash_reserve_pct: float = 0.15
    block_st_stocks: bool = True

    # Optional webhook notifications
    webhook_url: str = ""
    webhook_type: str = "feishu"  # feishu | wecom | telegram | generic


settings = Settings()
