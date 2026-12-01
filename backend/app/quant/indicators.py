from __future__ import annotations

from typing import Any
import numpy as np
import pandas as pd


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Compute deterministic A-share technical indicators on a daily OHLCV DataFrame."""
    if df.empty:
        return df.copy()

    out = df.copy()
    close = out["close"].astype(float)
    high = out["high"].astype(float)
    low = out["low"].astype(float)
    vol = out["volume"].astype(float)

    # Moving averages
    for w in (5, 10, 20, 60):
        out[f"ma{w}"] = close.rolling(window=w, min_periods=1).mean()

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    out["macd_dif"] = ema12 - ema26
    out["macd_dea"] = out["macd_dif"].ewm(span=9, adjust=False).mean()
    out["macd_hist"] = (out["macd_dif"] - out["macd_dea"]) * 2.0

    # RSI (14)
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out["rsi14"] = 100.0 - (100.0 / (1.0 + rs))
    out["rsi14"] = out["rsi14"].fillna(50.0)

    # Bollinger Bands (20, 2)
    bb_mid = close.rolling(window=20, min_periods=1).mean()
    bb_std = close.rolling(window=20, min_periods=1).std().fillna(0.0)
    out["boll_mid"] = bb_mid
    out["boll_upper"] = bb_mid + 2.0 * bb_std
    out["boll_lower"] = bb_mid - 2.0 * bb_std

    # KDJ (9, 3, 3)
    low9 = low.rolling(window=9, min_periods=1).min()
    high9 = high.rolling(window=9, min_periods=1).max()
    rsv = (close - low9) / (high9 - low9).replace(0, np.nan) * 100.0
    rsv = rsv.fillna(50.0)
    out["kdj_k"] = rsv.ewm(com=2, adjust=False).mean()
    out["kdj_d"] = out["kdj_k"].ewm(com=2, adjust=False).mean()
    out["kdj_j"] = 3.0 * out["kdj_k"] - 2.0 * out["kdj_d"]

    # ATR (14)
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            (high - low),
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    out["atr14"] = tr.rolling(window=14, min_periods=1).mean()

    # Volume ratio vs 5-day avg volume
    vol_ma5 = vol.rolling(window=5, min_periods=1).mean().replace(0, np.nan)
    out["vol_ratio5"] = (vol / vol_ma5).fillna(1.0)

    return out


def summarize_latest_indicators(df: pd.DataFrame) -> dict[str, Any]:
    """Produce a clean, deterministic JSON-serializable technical snapshot for LLM & UI."""
    if df.empty:
        return {}

    ind = compute_indicators(df)
    last = ind.iloc[-1]
    prev = ind.iloc[-2] if len(ind) >= 2 else last

    close = float(last["close"])
    ma5 = float(last["ma5"])
    ma10 = float(last["ma10"])
    ma20 = float(last["ma20"])
    ma60 = float(last["ma60"])
    dif = float(last["macd_dif"])
    dea = float(last["macd_dea"])
    prev_dif = float(prev["macd_dif"])
    prev_dea = float(prev["macd_dea"])
    rsi14 = float(last["rsi14"])
    atr14 = float(last["atr14"])
    vol_ratio5 = float(last["vol_ratio5"])

    # Trend classification
    if close > ma5 > ma10 > ma20:
        trend = "强势多头排列"
    elif close > ma20 and ma5 > ma20:
        trend = "震荡偏多"
    elif close < ma5 < ma10 < ma20:
        trend = "空头下跌趋势"
    elif close < ma20:
        trend = "弱势震荡"
    else:
        trend = "区间整理"

    # MACD signal
    if prev_dif <= prev_dea and dif > dea:
        macd_signal = "金叉"
    elif prev_dif >= prev_dea and dif < dea:
        macd_signal = "死叉"
    elif dif > dea:
        macd_signal = "多头区间"
    else:
        macd_signal = "空头区间"

    # Recent 20-day support / resistance
    recent20 = ind.tail(20)
    support_20d = float(recent20["low"].min())
    resistance_20d = float(recent20["high"].max())

    # 20-day return
    if len(ind) >= 20:
        ret_20d = (close / float(ind.iloc[-20]["close"]) - 1.0) * 100.0
    else:
        ret_20d = 0.0

    return {
        "trade_date": str(last["date"]),
        "close": round(close, 2),
        "pct_chg": round(float(last.get("pct_chg", 0.0) or 0.0), 2),
        "turnover": round(float(last.get("turnover", 0.0) or 0.0), 2),
        "ma5": round(ma5, 2),
        "ma10": round(ma10, 2),
        "ma20": round(ma20, 2),
        "ma60": round(ma60, 2),
        "macd_dif": round(dif, 3),
        "macd_dea": round(dea, 3),
        "macd_hist": round(float(last["macd_hist"]), 3),
        "macd_signal": macd_signal,
        "rsi14": round(rsi14, 1),
        "kdj_k": round(float(last["kdj_k"]), 1),
        "kdj_d": round(float(last["kdj_d"]), 1),
        "kdj_j": round(float(last["kdj_j"]), 1),
        "boll_upper": round(float(last["boll_upper"]), 2),
        "boll_mid": round(float(last["boll_mid"]), 2),
        "boll_lower": round(float(last["boll_lower"]), 2),
        "atr14": round(atr14, 2),
        "vol_ratio5": round(vol_ratio5, 2),
        "support_20d": round(support_20d, 2),
        "resistance_20d": round(resistance_20d, 2),
        "ret_20d": round(ret_20d, 2),
        "trend": trend,
    }
