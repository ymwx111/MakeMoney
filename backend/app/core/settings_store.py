from __future__ import annotations

from typing import Any
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import AppSetting


MANAGED_KEYS: dict[str, tuple[type, Any]] = {
    "llm_provider": (str, settings.llm_provider),
    "llm_base_url": (str, settings.llm_base_url),
    "llm_api_key": (str, settings.llm_api_key),
    "llm_fast_model": (str, settings.llm_fast_model),
    "llm_reasoning_model": (str, settings.llm_reasoning_model),
    "primary_data_source": (str, settings.primary_data_source),
    "tushare_token": (str, settings.tushare_token),
    "max_single_position_pct": (float, settings.max_single_position_pct),
    "max_total_position_pct": (float, settings.max_total_position_pct),
    "max_daily_drawdown_pct": (float, settings.max_daily_drawdown_pct),
    "min_cash_reserve_pct": (float, settings.min_cash_reserve_pct),
    "block_st_stocks": (bool, settings.block_st_stocks),
    "webhook_url": (str, settings.webhook_url),
    "webhook_type": (str, settings.webhook_type),
    "monitor_enabled": (bool, True),
    "briefing_enabled": (bool, True),
    "agentteams_enabled": (bool, True),
    "qmt_enabled": (bool, False),
    "qmt_gateway_url": (str, ""),
}


def session_token_is_required() -> bool:
    # Startup settings are controlled by the process environment.
    return settings.enforce_session_token or settings.app_env.strip().lower() in {"production", "live"}


def _cast(raw: str, typ: type) -> Any:
    if typ is bool:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    if typ is float:
        return float(raw)
    if typ is int:
        return int(raw)
    return raw


def get_runtime_settings(db: Session) -> dict[str, Any]:
    rows = {r.key: r.value for r in db.query(AppSetting).all()}
    result: dict[str, Any] = {}
    for key, (typ, default_val) in MANAGED_KEYS.items():
        if key in rows and rows[key] is not None and rows[key] != "":
            try:
                result[key] = _cast(rows[key], typ)
            except Exception:
                result[key] = default_val
        else:
            result[key] = default_val
    return result


def update_runtime_settings(db: Session, updates: dict[str, Any]) -> dict[str, Any]:
    for key, val in updates.items():
        if key not in MANAGED_KEYS:
            continue
        if key in ("llm_api_key", "tushare_token") and isinstance(val, str) and val.startswith("***"):
            # Do not overwrite stored secret with masked placeholder
            continue
        str_val = "true" if isinstance(val, bool) and val else ("false" if isinstance(val, bool) else str(val))
        existing = db.get(AppSetting, key)
        if existing:
            existing.value = str_val
        else:
            db.add(AppSetting(key=key, value=str_val))
    db.commit()
    return get_runtime_settings(db)


def mask_secret(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "***"
    return f"***{val[-4:]}"
