"""Market data loader with local atomic caching, Open/Close alignment, USD/DKK, VIX/QQQ macro, BTC gaps, and MSTR options IV."""

from __future__ import annotations

import json
import math
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import qtmath as qm
import yfinance as yf

from .config import CACHE_DIR, BotConfig

# MicroStrategy adopted Bitcoin as its primary treasury reserve asset on Aug 11, 2020.
MSTR_BITCOIN_ERA_START = pd.Timestamp("2020-08-11")


@dataclass(frozen=True)
class LatestMarketQuote:
    date: str
    mstr_usd: float
    btc_usd: float
    usddkk: float
    mstr_dkk: float
    mstr_volume: float
    vix_close: float
    qqq_close: float
    btc_gap_pct: float
    source: str
    degraded: bool = False
    data_warnings: tuple[str, ...] = ()


def _safe_float(val: object, default: float = 0.0) -> float:
    """Safely convert numeric values to finite float (guards against NaN/inf truthiness)."""
    try:
        x = float(val)  # type: ignore[arg-type]
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}.{threading.get_ident()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_csv(path: Path, df: pd.DataFrame) -> None:
    tmp = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}.{threading.get_ident()}")
    df.to_csv(tmp)
    os.replace(tmp, path)


def _extract_ohlcv(df: pd.DataFrame, ticker: str) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Handle both single-level and MultiIndex columns returned by yfinance, returning (open, close, volume)."""
    if df.empty:
        raise ValueError(f"Ingen markedsdata modtaget for {ticker}")

    if isinstance(df.columns, pd.MultiIndex):
        lvl0 = df.columns.get_level_values(0)
        close = df["Close"][ticker] if ticker in df["Close"].columns else df["Close"].iloc[:, 0]
        if "Open" in lvl0:
            open_s = df["Open"][ticker] if ticker in df["Open"].columns else df["Open"].iloc[:, 0]
        else:
            open_s = close.copy()
        if "Volume" in lvl0:
            vol = df["Volume"][ticker] if ticker in df["Volume"].columns else df["Volume"].iloc[:, 0]
        else:
            vol = pd.Series(0.0, index=df.index)
    else:
        close = df["Close"]
        open_s = df["Open"] if "Open" in df.columns else close.copy()
        vol = df["Volume"] if "Volume" in df.columns else pd.Series(0.0, index=df.index)

    close = pd.to_numeric(close, errors="coerce").dropna()
    open_s = pd.to_numeric(open_s, errors="coerce").reindex(close.index).fillna(close)
    vol = pd.to_numeric(vol, errors="coerce").reindex(close.index).fillna(0.0)

    idx = pd.to_datetime(close.index).tz_localize(None).normalize()
    close.index = idx
    open_s.index = idx
    vol.index = idx

    keep = ~close.index.duplicated(keep="last")
    close = close[keep].sort_index()
    open_s = open_s[keep].sort_index()
    vol = vol[keep].sort_index()
    return open_s, close, vol


def _download_with_retry(ticker: str, period: str, retries: int = 2) -> pd.DataFrame:
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            raw = yf.download(ticker, period=period, interval="1d", auto_adjust=True, progress=False)
            if raw is not None and not raw.empty:
                return raw
        except Exception as exc:
            last_err = exc
        if attempt < retries:
            time.sleep(0.5 * (attempt + 1))
    if last_err is not None:
        raise last_err
    return pd.DataFrame()


def _safe_download_close(ticker: str, period: str) -> pd.Series | None:
    try:
        raw = _download_with_retry(ticker, period=period, retries=1)
        if raw.empty:
            return None
        _, close, _ = _extract_ohlcv(raw, ticker)
        return close
    except Exception:
        return None


def load_market_data(
    period: str = "5y",
    config: BotConfig | None = None,
    force_refresh: bool = False,
    cache_ttl_seconds: int = 900,
) -> pd.DataFrame:
    """Load aligned daily MSTR (Open+Close), BTC-USD, USD/DKK, VIX, QQQ, and BTC gap data.

    Enforces MSTR's Bitcoin-treasury era (>= 2020-08-11), preserves mstr_open for zero-leak
    next-day Open execution, avoids backward-fill look-ahead, and records degraded data warnings.
    """
    cfg = config or BotConfig()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_key = (
        f"v3_{cfg.ticker}_{cfg.pair_ticker}_{cfg.fx_ticker}_{cfg.vix_ticker}_{cfg.macro_ticker}_{period}"
        .replace("=", "_")
        .replace("-", "_")
        .replace("^", "")
    )
    cache_path = CACHE_DIR / f"{cache_key}.csv"
    meta_path = CACHE_DIR / f"{cache_key}.meta.json"

    if not force_refresh and cache_path.exists() and meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if time.time() - float(meta.get("fetched_at", 0)) < cache_ttl_seconds:
                cached = pd.read_csv(cache_path, index_col=0, parse_dates=True)
                required = {"mstr_open", "mstr_close", "mstr_open_dkk", "vix_close", "qqq_close", "btc_gap_pct"}
                if len(cached) >= 30 and required.issubset(cached.columns):
                    cached.attrs["data_warnings"] = list(meta.get("data_warnings", []))
                    cached.attrs["degraded"] = bool(meta.get("degraded", False))
                    return cached
        except (OSError, ValueError, KeyError):
            pass

    data_warnings: list[str] = []

    mstr_raw = _download_with_retry(cfg.ticker, period=period, retries=2)
    pair_raw = _download_with_retry(cfg.pair_ticker, period=period, retries=2)

    mstr_open, mstr_close, mstr_vol = _extract_ohlcv(mstr_raw, cfg.ticker)
    _, pair_close, _ = _extract_ohlcv(pair_raw, cfg.pair_ticker)

    # Filter strictly to MSTR Bitcoin era (>= 2020-08-11)
    mstr_close = mstr_close[mstr_close.index >= MSTR_BITCOIN_ERA_START]
    mstr_open = mstr_open.reindex(mstr_close.index).fillna(mstr_close)
    mstr_vol = mstr_vol.reindex(mstr_close.index).fillna(0.0)

    fx_close = _safe_download_close(cfg.fx_ticker, period)
    vix_close = _safe_download_close(cfg.vix_ticker, period)
    qqq_close = _safe_download_close(cfg.macro_ticker, period)

    # Align strictly to MSTR trading days without look-ahead (forward-fill only; NEVER bfill!)
    combined = pd.DataFrame(index=mstr_close.index)
    combined["mstr_open"] = mstr_open
    combined["mstr_close"] = mstr_close
    combined["mstr_volume"] = mstr_vol.replace(0.0, np.nan).ffill().fillna(1_000_000.0)
    combined["pair_close"] = pair_close.reindex(mstr_close.index, method="ffill")

    if fx_close is not None and not fx_close.empty:
        combined["usddkk"] = fx_close.reindex(mstr_close.index, method="ffill").fillna(cfg.fallback_usddkk)
    else:
        combined["usddkk"] = cfg.fallback_usddkk
        data_warnings.append(f"USD/DKK utilgængelig – bruger fallback {cfg.fallback_usddkk:.2f}")

    if vix_close is not None and not vix_close.empty:
        combined["vix_close"] = vix_close.reindex(mstr_close.index, method="ffill").fillna(20.0)
    else:
        combined["vix_close"] = 20.0
        data_warnings.append("VIX utilgængelig – bruger neutral fallback 20.0")

    if qqq_close is not None and not qqq_close.empty:
        # Forward-fill only (no .bfill() backward look-ahead)
        combined["qqq_close"] = qqq_close.reindex(mstr_close.index, method="ffill")
    else:
        combined["qqq_close"] = np.nan
        data_warnings.append("QQQ makro-serie utilgængelig – QQQ-trendfilter sat neutral")

    # Measure multi-day / weekend BTC move into each MSTR trading day
    day_gaps = combined.index.to_series().diff().dt.days.fillna(1)
    btc_pct_change = combined["pair_close"].pct_change().fillna(0.0) * 100.0
    combined["btc_gap_pct"] = np.where(day_gaps >= 2, btc_pct_change, 0.0)

    combined = combined.dropna(subset=["mstr_open", "mstr_close", "pair_close"])
    combined = combined[
        (combined["mstr_open"] > 0)
        & (combined["mstr_close"] > 0)
        & (combined["pair_close"] > 0)
        & (combined["usddkk"] > 0)
    ]
    combined["mstr_dkk"] = combined["mstr_close"] * combined["usddkk"]
    combined["mstr_open_dkk"] = combined["mstr_open"] * combined["usddkk"]
    combined.index.name = "date"

    if len(combined) < 30:
        raise ValueError("For få historiske handelsdage tilgængelige efter justering.")

    combined.attrs["data_warnings"] = data_warnings
    combined.attrs["degraded"] = len(data_warnings) > 0

    try:
        _atomic_write_csv(cache_path, combined)
        _atomic_write_text(
            meta_path,
            json.dumps(
                {
                    "fetched_at": time.time(),
                    "rows": len(combined),
                    "period": period,
                    "degraded": len(data_warnings) > 0,
                    "data_warnings": data_warnings,
                },
                ensure_ascii=False,
            ),
        )
    except OSError:
        pass

    return combined


def fetch_mstr_options_iv(
    spot_usd: float,
    rf_annual: float = 0.03,
    ticker: str = "MSTR",
    force_refresh: bool = False,
    cache_ttl_seconds: int = 900,
) -> dict:
    """Compute live ATM implied volatility for MSTR via qtmath.derivatives.implied_vol.

    Selects the nearest liquid expiration between 14 and 65 days out, filters out NaN/illiquid
    quotes, and keys cache validity by spot price to avoid stale strike reuse.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / f"{ticker.lower()}_options_iv.json"
    spot_key = round(_safe_float(spot_usd, 0.0), 1)

    if not force_refresh and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            age_ok = time.time() - _safe_float(cached.get("fetched_at", 0.0)) < cache_ttl_seconds
            spot_ok = abs(_safe_float(cached.get("spot_usd", -1.0)) - spot_key) <= max(spot_key * 0.02, 0.5)
            if age_ok and spot_ok:
                return cached
        except (OSError, ValueError, KeyError):
            pass

    fallback = {
        "available": False,
        "atm_iv_pct": None,
        "strike": None,
        "expiry": None,
        "dte": None,
        "option_mid_usd": None,
        "spot_usd": spot_key,
        "formula": "qtmath.derivatives.implied_vol",
        "fetched_at": time.time(),
    }

    if not math.isfinite(spot_usd) or spot_usd <= 0:
        return fallback

    try:
        tk = yf.Ticker(ticker)
        expiries = tk.options
        if not expiries:
            return fallback

        now_utc = datetime.now(timezone.utc).date()
        chosen_exp = None
        chosen_dte = None
        best_dist = 9999
        for exp_str in expiries:
            exp_date = datetime.strptime(exp_str, "%Y-%m-%d").date()
            dte = (exp_date - now_utc).days
            if 14 <= dte <= 65 and abs(dte - 30) < best_dist:
                chosen_exp = exp_str
                chosen_dte = dte
                best_dist = abs(dte - 30)

        if chosen_exp is None:
            for exp_str in expiries:
                exp_date = datetime.strptime(exp_str, "%Y-%m-%d").date()
                dte = (exp_date - now_utc).days
                if dte >= 7:
                    chosen_exp = exp_str
                    chosen_dte = dte
                    break

        if chosen_exp is None or chosen_dte is None:
            return fallback

        chain = tk.option_chain(chosen_exp)
        calls = chain.calls
        if calls is None or calls.empty:
            return fallback

        calls = calls.copy()
        calls["strike_dist"] = (calls["strike"] - spot_usd).abs()
        calls = calls.sort_values("strike_dist")

        T = max(chosen_dte / 365.0, 1.0 / 365.0)
        for _, row in calls.head(6).iterrows():
            strike = _safe_float(row.get("strike"), 0.0)
            bid = _safe_float(row.get("bid"), 0.0)
            ask = _safe_float(row.get("ask"), 0.0)
            last_p = _safe_float(row.get("lastPrice"), 0.0)
            opt_vol = _safe_float(row.get("volume"), 0.0)
            opt_oi = _safe_float(row.get("openInterest"), 0.0)

            if strike <= 0.0:
                continue

            if bid > 0.0 and ask > 0.0 and ask >= bid:
                mid = (bid + ask) / 2.0
                # Skip extremely wide / illiquid quotes
                if (ask - bid) / max(mid, 1e-6) > 0.35:
                    continue
            elif last_p > 0.0 and (opt_vol > 0.0 or opt_oi >= 10.0):
                mid = last_p
            else:
                continue

            try:
                iv = float(qm.derivatives.implied_vol(mid, spot_usd, strike, rf_annual, T, kind="call"))
                if math.isfinite(iv) and 0.05 <= iv <= 4.5:
                    out = {
                        "available": True,
                        "atm_iv_pct": round(iv * 100.0, 1),
                        "strike": round(strike, 2),
                        "expiry": chosen_exp,
                        "dte": int(chosen_dte),
                        "option_mid_usd": round(mid, 2),
                        "spot_usd": spot_key,
                        "formula": "qtmath.derivatives.implied_vol",
                        "fetched_at": time.time(),
                    }
                    _atomic_write_text(cache_path, json.dumps(out))
                    return out
            except ValueError:
                continue

        # Secondary fallback: Yahoo's reported IV on nearest liquid strike
        for _, top in calls.head(3).iterrows():
            yf_iv = _safe_float(top.get("impliedVolatility"), 0.0)
            if 0.05 <= yf_iv <= 4.5:
                out = {
                    "available": True,
                    "atm_iv_pct": round(yf_iv * 100.0, 1),
                    "strike": round(_safe_float(top.get("strike"), spot_usd), 2),
                    "expiry": chosen_exp,
                    "dte": int(chosen_dte),
                    "option_mid_usd": round(_safe_float(top.get("lastPrice"), 0.0), 2),
                    "spot_usd": spot_key,
                    "formula": "yfinance.option_chain.impliedVolatility",
                    "fetched_at": time.time(),
                }
                _atomic_write_text(cache_path, json.dumps(out))
                return out
    except Exception:
        return fallback

    return fallback


def get_latest_quote(
    df: pd.DataFrame | None = None,
    config: BotConfig | None = None,
    force_refresh: bool = False,
) -> LatestMarketQuote:
    """Return latest available aligned prices for MSTR, BTC, USD/DKK, VIX, and QQQ."""
    cfg = config or BotConfig()
    data = df if df is not None else load_market_data(period="1y", config=cfg, force_refresh=force_refresh)
    last = data.iloc[-1]
    dt = pd.Timestamp(data.index[-1]).strftime("%Y-%m-%d")
    mstr_usd = float(last["mstr_close"])
    usddkk = float(last["usddkk"])
    warnings_list = tuple(str(w) for w in data.attrs.get("data_warnings", []))
    return LatestMarketQuote(
        date=dt,
        mstr_usd=mstr_usd,
        btc_usd=float(last["pair_close"]),
        usddkk=usddkk,
        mstr_dkk=mstr_usd * usddkk,
        mstr_volume=float(last["mstr_volume"]),
        vix_close=_safe_float(last.get("vix_close"), 20.0),
        qqq_close=_safe_float(last.get("qqq_close"), 450.0),
        btc_gap_pct=_safe_float(last.get("btc_gap_pct"), 0.0),
        source=f"yfinance ({cfg.ticker}/{cfg.pair_ticker}/{cfg.vix_ticker}/{cfg.macro_ticker})",
        degraded=bool(data.attrs.get("degraded", False)),
        data_warnings=warnings_list,
    )


def generate_synthetic_market_data(n_days: int = 550, seed: int = 42) -> pd.DataFrame:
    """Generate realistic MSTR (Open+Close) + BTC-USD + USD/DKK + VIX + QQQ synthetic data for offline testing."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end="2026-12-01", periods=n_days)

    states = np.zeros(n_days, dtype=int)
    for t in range(1, n_days):
        if states[t - 1] == 0:
            states[t] = 1 if rng.random() < 0.03 else 0  # Calm -> Stress
        else:
            states[t] = 0 if rng.random() < 0.06 else 1  # Stress -> Calm

    btc_log_rets = np.where(
        states == 0,
        rng.normal(0.0022, 0.028, n_days),
        rng.normal(-0.0030, 0.052, n_days),
    )
    btc_prices = 45_000.0 * np.exp(np.cumsum(btc_log_rets))

    spread_series = np.zeros(n_days)
    for t in range(1, n_days):
        spread_series[t] = 0.92 * spread_series[t - 1] + rng.normal(0.0, 0.035)

    log_mstr = -9.6 + 1.35 * np.log(btc_prices) + spread_series
    mstr_close = np.exp(log_mstr)
    # Realistic open price: previous close shifted by partial overnight move + noise
    mstr_open = np.empty_like(mstr_close)
    mstr_open[0] = mstr_close[0]
    overnight_noise = rng.normal(0.0, 0.012, n_days - 1)
    mstr_open[1:] = mstr_close[:-1] * np.exp(0.45 * np.diff(log_mstr) + overnight_noise)
    mstr_open = np.maximum(mstr_open, 1.0)

    mstr_volume = rng.lognormal(mean=np.log(14_000_000), sigma=0.35, size=n_days)

    fx_rets = rng.normal(0.0, 0.004, n_days)
    usddkk = 6.85 * np.exp(np.cumsum(fx_rets))

    vix = np.where(states == 0, rng.normal(17.0, 2.2, n_days), rng.normal(29.0, 4.0, n_days))
    vix = np.clip(vix, 11.0, 55.0)
    qqq_rets = np.where(states == 0, rng.normal(0.0007, 0.011, n_days), rng.normal(-0.0012, 0.020, n_days))
    qqq = 420.0 * np.exp(np.cumsum(qqq_rets))

    day_gaps = pd.Series(dates).diff().dt.days.fillna(1).to_numpy()
    btc_pct = pd.Series(btc_prices).pct_change().fillna(0.0).to_numpy() * 100.0
    btc_gap = np.where(day_gaps >= 2, btc_pct, 0.0)

    df = pd.DataFrame(
        {
            "mstr_open": mstr_open,
            "mstr_close": mstr_close,
            "mstr_volume": mstr_volume,
            "pair_close": btc_prices,
            "usddkk": usddkk,
            "mstr_dkk": mstr_close * usddkk,
            "mstr_open_dkk": mstr_open * usddkk,
            "vix_close": vix,
            "qqq_close": qqq,
            "btc_gap_pct": btc_gap,
        },
        index=dates,
    )
    df.index.name = "date"
    df.attrs["data_warnings"] = []
    df.attrs["degraded"] = False
    return df
