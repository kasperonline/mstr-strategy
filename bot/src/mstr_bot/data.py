"""Market data loader with local caching, USD/DKK, VIX/QQQ macro, BTC gaps, and MSTR options IV."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone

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


def _extract_close_and_volume(df: pd.DataFrame, ticker: str) -> tuple[pd.Series, pd.Series]:
    """Handle both single-level and MultiIndex columns returned by yfinance."""
    if df.empty:
        raise ValueError(f"Ingen markedsdata modtaget for {ticker}")

    if isinstance(df.columns, pd.MultiIndex):
        close = df["Close"][ticker] if ticker in df["Close"].columns else df["Close"].iloc[:, 0]
        vol = df["Volume"][ticker] if "Volume" in df.columns.get_level_values(0) else pd.Series(0.0, index=df.index)
        if isinstance(vol, pd.DataFrame):
            vol = vol[ticker] if ticker in vol.columns else vol.iloc[:, 0]
    else:
        close = df["Close"]
        vol = df["Volume"] if "Volume" in df.columns else pd.Series(0.0, index=df.index)

    close = pd.to_numeric(close, errors="coerce").dropna()
    vol = pd.to_numeric(vol, errors="coerce").reindex(close.index).fillna(0.0)
    close.index = pd.to_datetime(close.index).tz_localize(None).normalize()
    vol.index = close.index
    close = close[~close.index.duplicated(keep="last")].sort_index()
    vol = vol[~vol.index.duplicated(keep="last")].sort_index()
    return close, vol


def _safe_download_close(ticker: str, period: str) -> pd.Series | None:
    try:
        raw = yf.download(ticker, period=period, interval="1d", auto_adjust=True, progress=False)
        if raw.empty:
            return None
        close, _ = _extract_close_and_volume(raw, ticker)
        return close
    except Exception:
        return None


def load_market_data(
    period: str = "5y",
    config: BotConfig | None = None,
    force_refresh: bool = False,
    cache_ttl_seconds: int = 900,
) -> pd.DataFrame:
    """Load aligned daily MSTR, BTC-USD, USD/DKK, VIX, QQQ, and BTC gap data.

    Always enforces MSTR's Bitcoin-treasury era (>= 2020-08-11) so pre-Bitcoin
    software-only history never contaminates regime, GARCH, or spread models.
    """
    cfg = config or BotConfig()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_key = (
        f"v2_{cfg.ticker}_{cfg.pair_ticker}_{cfg.fx_ticker}_{cfg.vix_ticker}_{cfg.macro_ticker}_{period}"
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
                if len(cached) >= 30 and {"vix_close", "qqq_close", "btc_gap_pct"}.issubset(cached.columns):
                    return cached
        except (OSError, ValueError, KeyError):
            pass

    mstr_raw = yf.download(cfg.ticker, period=period, interval="1d", auto_adjust=True, progress=False)
    pair_raw = yf.download(cfg.pair_ticker, period=period, interval="1d", auto_adjust=True, progress=False)

    mstr_close, mstr_vol = _extract_close_and_volume(mstr_raw, cfg.ticker)
    pair_close, _ = _extract_close_and_volume(pair_raw, cfg.pair_ticker)

    # Filter strictly to MSTR Bitcoin era (>= 2020-08-11)
    mstr_close = mstr_close[mstr_close.index >= MSTR_BITCOIN_ERA_START]
    mstr_vol = mstr_vol.reindex(mstr_close.index).fillna(0.0)

    fx_close = _safe_download_close(cfg.fx_ticker, period)
    vix_close = _safe_download_close(cfg.vix_ticker, period)
    qqq_close = _safe_download_close(cfg.macro_ticker, period)

    # Align strictly to MSTR trading days without look-ahead (forward-fill only)
    combined = pd.DataFrame(index=mstr_close.index)
    combined["mstr_close"] = mstr_close
    combined["mstr_volume"] = mstr_vol.replace(0.0, np.nan).ffill().fillna(1_000_000.0)
    combined["pair_close"] = pair_close.reindex(mstr_close.index, method="ffill")

    if fx_close is not None and not fx_close.empty:
        combined["usddkk"] = fx_close.reindex(mstr_close.index, method="ffill").fillna(cfg.fallback_usddkk)
    else:
        combined["usddkk"] = cfg.fallback_usddkk

    if vix_close is not None and not vix_close.empty:
        combined["vix_close"] = vix_close.reindex(mstr_close.index, method="ffill").fillna(20.0)
    else:
        combined["vix_close"] = 20.0

    if qqq_close is not None and not qqq_close.empty:
        combined["qqq_close"] = qqq_close.reindex(mstr_close.index, method="ffill").ffill().bfill()
    else:
        combined["qqq_close"] = 450.0

    # Measure multi-day / weekend BTC move into each MSTR trading day (0 on normal Tue-Fri 1-day steps)
    day_gaps = combined.index.to_series().diff().dt.days.fillna(1)
    btc_pct_change = combined["pair_close"].pct_change().fillna(0.0) * 100.0
    combined["btc_gap_pct"] = np.where(day_gaps >= 2, btc_pct_change, 0.0)

    combined = combined.dropna(subset=["mstr_close", "pair_close"])
    combined = combined[(combined["mstr_close"] > 0) & (combined["pair_close"] > 0) & (combined["usddkk"] > 0)]
    combined["mstr_dkk"] = combined["mstr_close"] * combined["usddkk"]
    combined.index.name = "date"

    if len(combined) < 30:
        raise ValueError("For få historiske handelsdage tilgængelige efter justering.")

    try:
        combined.to_csv(cache_path)
        meta_path.write_text(
            json.dumps({"fetched_at": time.time(), "rows": len(combined), "period": period}),
            encoding="utf-8",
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

    Selects the nearest liquid expiration between 14 and 60 days out and solves
    Black-Scholes IV on the nearest at-the-money call option.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / f"{ticker.lower()}_options_iv.json"

    if not force_refresh and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if time.time() - float(cached.get("fetched_at", 0)) < cache_ttl_seconds:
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
        "formula": "qtmath.derivatives.implied_vol",
        "fetched_at": time.time(),
    }

    if spot_usd <= 0:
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
            # Fallback to first expiry > 7 days out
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
        for _, row in calls.head(5).iterrows():
            strike = float(row["strike"])
            bid = float(row.get("bid", 0.0) or 0.0)
            ask = float(row.get("ask", 0.0) or 0.0)
            last_p = float(row.get("lastPrice", 0.0) or 0.0)
            mid = (bid + ask) / 2.0 if (bid > 0 and ask > 0) else last_p
            if mid <= 0:
                continue
            try:
                iv = qm.derivatives.implied_vol(mid, spot_usd, strike, rf_annual, T, kind="call")
                if 0.05 <= iv <= 4.5:
                    out = {
                        "available": True,
                        "atm_iv_pct": round(float(iv * 100.0), 1),
                        "strike": round(strike, 2),
                        "expiry": chosen_exp,
                        "dte": int(chosen_dte),
                        "option_mid_usd": round(mid, 2),
                        "formula": "qtmath.derivatives.implied_vol",
                        "fetched_at": time.time(),
                    }
                    cache_path.write_text(json.dumps(out), encoding="utf-8")
                    return out
            except ValueError:
                continue

        # Secondary fallback: Yahoo's reported IV on nearest strike
        top = calls.iloc[0]
        yf_iv = float(top.get("impliedVolatility", 0.0) or 0.0)
        if 0.05 <= yf_iv <= 4.5:
            out = {
                "available": True,
                "atm_iv_pct": round(yf_iv * 100.0, 1),
                "strike": round(float(top["strike"]), 2),
                "expiry": chosen_exp,
                "dte": int(chosen_dte),
                "option_mid_usd": round(float(top.get("lastPrice", 0.0) or 0.0), 2),
                "formula": "yfinance.option_chain.impliedVolatility",
                "fetched_at": time.time(),
            }
            cache_path.write_text(json.dumps(out), encoding="utf-8")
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
    return LatestMarketQuote(
        date=dt,
        mstr_usd=mstr_usd,
        btc_usd=float(last["pair_close"]),
        usddkk=usddkk,
        mstr_dkk=mstr_usd * usddkk,
        mstr_volume=float(last["mstr_volume"]),
        vix_close=float(last.get("vix_close", 20.0)),
        qqq_close=float(last.get("qqq_close", 450.0)),
        btc_gap_pct=float(last.get("btc_gap_pct", 0.0)),
        source=f"yfinance ({cfg.ticker}/{cfg.pair_ticker}/{cfg.vix_ticker}/{cfg.macro_ticker})",
    )


def generate_synthetic_market_data(n_days: int = 550, seed: int = 42) -> pd.DataFrame:
    """Generate realistic MSTR + BTC-USD + USD/DKK + VIX + QQQ synthetic data for offline testing."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end="2026-12-01", periods=n_days)

    states = np.zeros(n_days, dtype=int)
    for t in range(1, n_days):
        if states[t - 1] == 0:
            states[t] = 1 if rng.random() < 0.03 else 0  # Bull -> Stress
        else:
            states[t] = 0 if rng.random() < 0.06 else 1  # Stress -> Bull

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
    mstr_prices = np.exp(log_mstr)
    mstr_volume = rng.lognormal(mean=np.log(14_000_000), sigma=0.35, size=n_days)

    fx_rets = rng.normal(0.0, 0.004, n_days)
    usddkk = 6.85 * np.exp(np.cumsum(fx_rets))

    # Macro VIX & QQQ correlated with stress regime
    vix = np.where(states == 0, rng.normal(17.0, 2.2, n_days), rng.normal(29.0, 4.0, n_days))
    vix = np.clip(vix, 11.0, 55.0)
    qqq_rets = np.where(states == 0, rng.normal(0.0007, 0.011, n_days), rng.normal(-0.0012, 0.020, n_days))
    qqq = 420.0 * np.exp(np.cumsum(qqq_rets))

    day_gaps = pd.Series(dates).diff().dt.days.fillna(1).to_numpy()
    btc_pct = pd.Series(btc_prices).pct_change().fillna(0.0).to_numpy() * 100.0
    btc_gap = np.where(day_gaps >= 2, btc_pct, 0.0)

    df = pd.DataFrame(
        {
            "mstr_close": mstr_prices,
            "mstr_volume": mstr_volume,
            "pair_close": btc_prices,
            "usddkk": usddkk,
            "mstr_dkk": mstr_prices * usddkk,
            "vix_close": vix,
            "qqq_close": qqq,
            "btc_gap_pct": btc_gap,
        },
        index=dates,
    )
    df.index.name = "date"
    return df
