"""Long-only MSTR quantitative strategies powered by qtmath with macro & IV awareness."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
import qtmath as qm

from .config import STRATEGY_LABELS, BotConfig
from .data import fetch_mstr_options_iv
from .quant import (
    GarchFitResult,
    HmmRegimeResult,
    SpreadAnalysisResult,
    analyze_mstr_btc_spread,
    fit_and_filter_hmm,
    fit_garch11,
)


@dataclass(frozen=True)
class SignalSnapshot:
    date: str
    strategy: str
    strategy_label: str
    target_weight: float
    action_label: str
    mstr_usd: float
    btc_usd: float
    usddkk: float
    mstr_dkk: float
    vix_close: float
    qqq_above_sma50: bool
    macro_label: str
    btc_gap_pct: float
    atm_iv_pct: float | None
    iv_minus_garch_pct: float | None
    iv_expiry: str | None
    regime_label: str
    bull_prob_pct: float
    bear_prob_pct: float
    hmm_expected_bull_days: float
    hmm_expected_bear_days: float
    garch_daily_vol_pct: float
    garch_annual_vol_pct: float
    garch_5d_annual_vol_pct: float
    kelly_raw_weight: float
    kelly_fractional_weight: float
    vol_target_weight: float
    volatility_drag_growth_pct: float
    autocorr_lag1: float
    spread_zscore: float
    spread_beta: float
    spread_correlation: float
    spread_r_squared: float
    spread_adf_stat: float
    spread_stationary_5pct: bool
    spread_half_life_days: float
    rationale: str

    def to_dict(self) -> dict:
        return {
            "date": self.date,
            "strategy": self.strategy,
            "strategy_label": self.strategy_label,
            "target_weight": round(self.target_weight, 4),
            "target_weight_pct": round(self.target_weight * 100.0, 1),
            "action_label": self.action_label,
            "mstr_usd": round(self.mstr_usd, 2),
            "btc_usd": round(self.btc_usd, 2),
            "usddkk": round(self.usddkk, 4),
            "mstr_dkk": round(self.mstr_dkk, 2),
            "vix_close": round(self.vix_close, 2),
            "qqq_above_sma50": self.qqq_above_sma50,
            "macro_label": self.macro_label,
            "btc_gap_pct": round(self.btc_gap_pct, 2),
            "atm_iv_pct": round(self.atm_iv_pct, 1) if self.atm_iv_pct is not None else None,
            "iv_minus_garch_pct": round(self.iv_minus_garch_pct, 1) if self.iv_minus_garch_pct is not None else None,
            "iv_expiry": self.iv_expiry,
            "regime_label": self.regime_label,
            "bull_prob_pct": round(self.bull_prob_pct, 1),
            "bear_prob_pct": round(self.bear_prob_pct, 1),
            "hmm_expected_bull_days": round(self.hmm_expected_bull_days, 1),
            "hmm_expected_bear_days": round(self.hmm_expected_bear_days, 1),
            "garch_daily_vol_pct": round(self.garch_daily_vol_pct, 2),
            "garch_annual_vol_pct": round(self.garch_annual_vol_pct, 1),
            "garch_5d_annual_vol_pct": round(self.garch_5d_annual_vol_pct, 1),
            "kelly_raw_weight": round(self.kelly_raw_weight, 3),
            "kelly_fractional_weight": round(self.kelly_fractional_weight, 3),
            "vol_target_weight": round(self.vol_target_weight, 3),
            "volatility_drag_growth_pct": round(self.volatility_drag_growth_pct, 2),
            "autocorr_lag1": round(self.autocorr_lag1, 3),
            "spread_zscore": round(self.spread_zscore, 3),
            "spread_beta": round(self.spread_beta, 3),
            "spread_correlation": round(self.spread_correlation, 3),
            "spread_r_squared": round(self.spread_r_squared, 3),
            "spread_adf_stat": round(self.spread_adf_stat, 3),
            "spread_stationary_5pct": self.spread_stationary_5pct,
            "spread_half_life_days": round(self.spread_half_life_days, 1),
            "rationale": self.rationale,
        }


def _clip_long_only(weight: float, cfg: BotConfig) -> float:
    return float(np.clip(weight, cfg.min_weight, cfg.max_weight))


def _macro_arrays(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    n = len(df)
    vix = df["vix_close"].to_numpy(dtype=float) if "vix_close" in df.columns else np.full(n, 20.0)
    qqq = df["qqq_close"].to_numpy(dtype=float) if "qqq_close" in df.columns else np.full(n, 450.0)
    qqq_sma50 = pd.Series(qqq).rolling(50, min_periods=15).mean().to_numpy()
    btc_gap = df["btc_gap_pct"].to_numpy(dtype=float) if "btc_gap_pct" in df.columns else np.zeros(n)
    return vix, qqq, qqq_sma50, btc_gap


def _macro_stress_multiplier(vix_val: float, qqq_bull: bool, cfg: BotConfig) -> float:
    """Causal macro risk-off multiplier from VIX and QQQ 50-day trend."""
    if vix_val >= cfg.vix_stress and not qqq_bull:
        return 0.35
    if vix_val >= cfg.vix_caution and not qqq_bull:
        return 0.65
    if vix_val >= cfg.vix_stress:
        return 0.70
    return 1.0


def _walk_forward_blocks(n: int, cfg: BotConfig) -> list[tuple[np.ndarray, np.ndarray]]:
    """Use qtmath.research.walk_forward_splits + final partial tail up to today."""
    train_size = min(cfg.train_window, max(60, n // 2))
    test_size = min(cfg.test_window, max(5, (n - train_size) // 3))
    purge = min(cfg.purge_days, max(0, train_size - 30))

    blocks: list[tuple[np.ndarray, np.ndarray]] = list(
        qm.research.walk_forward_splits(
            n=n,
            train_size=train_size,
            test_size=test_size,
            purge=purge,
            expanding=True,
        )
    )
    if not blocks:
        split = max(40, n - 20)
        blocks.append((np.arange(0, max(20, split - purge)), np.arange(split, n)))
        return blocks

    last_end = int(blocks[-1][1][-1]) + 1
    if last_end < n:
        tr_end = max(30, last_end - purge)
        blocks.append((np.arange(0, tr_end), np.arange(last_end, n)))
    return blocks


def compute_regime_garch_series(
    df: pd.DataFrame,
    cfg: BotConfig,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute strictly causal long-only weights for Regime + GARCH Kelly with VIX/QQQ macro filter."""
    prices = df["mstr_close"].to_numpy(dtype=float)
    n = prices.size
    log_rets = np.concatenate([[0.0], qm.time_series.log_returns(prices)])
    vix, qqq, qqq_sma50, _ = _macro_arrays(df)

    weights = np.zeros(n, dtype=float)
    bull_probs = np.full(n, 0.5, dtype=float)
    garch_vols = np.full(n, 0.04, dtype=float)
    kelly_fracs = np.zeros(n, dtype=float)

    blocks = _walk_forward_blocks(n, cfg)
    sma20 = pd.Series(prices).rolling(20, min_periods=10).mean().to_numpy()
    sma60 = pd.Series(prices).rolling(60, min_periods=20).mean().to_numpy()

    for train_idx, test_idx in blocks:
        tr_rets = log_rets[train_idx[train_idx >= 1]]
        garch = fit_garch11(tr_rets)

        end_pos = int(test_idx[-1])
        eval_rets = log_rets[1 : end_pos + 1]
        var_path = qm.time_series.garch_variance_path(
            eval_rets,
            garch.omega,
            garch.alpha,
            garch.beta,
            init_var=max(float(np.var(tr_rets)), 1e-6),
        )
        hmm = fit_and_filter_hmm(tr_rets, eval_rets)

        for t in test_idx:
            if t < 2:
                continue
            r_idx = t - 1
            bp = float(hmm.filtered_probs[r_idx, hmm.bull_state_idx])
            bull_probs[t] = bp

            next_var = qm.time_series.garch_next_variance(
                garch.omega,
                garch.alpha,
                garch.beta,
                float(eval_rets[r_idx]),
                float(var_path[r_idx]),
            )
            daily_vol = math.sqrt(max(next_var, 1e-8))
            garch_vols[t] = daily_vol
            ann_vol = qm.time_series.annualize_vol(daily_vol)

            lb = max(1, t - 40)
            recent_r = log_rets[lb : t + 1]
            mu_ann = float(np.mean(recent_r) * 252.0)

            raw_k = qm.risk.kelly_continuous(mu_ann, cfg.risk_free_annual, max(ann_vol, 0.15))
            frac_k = float(np.clip(raw_k * cfg.kelly_fraction_scale, 0.0, cfg.max_weight))
            kelly_fracs[t] = frac_k

            vol_target_w = min(cfg.max_weight, cfg.target_annual_vol / max(ann_vol, 0.15))
            geo_growth = qm.optimization.volatility_drag_growth(mu_ann, ann_vol)

            qqq_bull = bool(qqq[t] >= qqq_sma50[t]) if np.isfinite(qqq_sma50[t]) else True
            macro_mult = _macro_stress_multiplier(float(vix[t]), qqq_bull, cfg)

            uptrend = bool(prices[t] > sma60[t] and sma20[t] >= sma60[t] * 0.98)
            mild_uptrend = bool(prices[t] > sma20[t])

            if uptrend:
                regime_w = vol_target_w * (0.45 + 0.55 * bp)
                w = 0.65 * regime_w + 0.35 * max(frac_k, vol_target_w * bp * 0.75)
                if geo_growth < -0.20 and bp < 0.45:
                    w *= 0.65
            elif mild_uptrend and bp > 0.55:
                w = min(vol_target_w * 0.65, 0.55 * bp + 0.45 * frac_k)
            else:
                w = 0.20 * frac_k * bp if (bp > 0.70 and geo_growth > 0.0) else 0.0

            weights[t] = _clip_long_only(w * macro_mult, cfg)

    return weights, bull_probs, garch_vols, kelly_fracs


def compute_mstr_btc_spread_series(
    df: pd.DataFrame,
    cfg: BotConfig,
    garch_vols: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute strictly causal long-only MSTR/BTC spread weights with macro filter & churn smoothing."""
    mstr = df["mstr_close"].to_numpy(dtype=float)
    btc = df["pair_close"].to_numpy(dtype=float)
    vix, qqq, qqq_sma50, btc_gap = _macro_arrays(df)
    n = mstr.size
    win = min(cfg.spread_window, max(25, n // 4))

    weights = np.zeros(n, dtype=float)
    zscores = np.zeros(n, dtype=float)
    corrs = np.zeros(n, dtype=float)

    btc_sma50 = pd.Series(btc).rolling(50, min_periods=20).mean().to_numpy()
    mstr_rets = np.concatenate([[0.0], qm.time_series.log_returns(mstr)])
    ema_w = 0.0

    for t in range(win, n):
        m_win = mstr[t - win + 1 : t + 1]
        b_win = btc[t - win + 1 : t + 1]
        analysis = analyze_mstr_btc_spread(m_win, b_win)

        z = analysis.latest_zscore
        zscores[t] = z
        corrs[t] = analysis.correlation

        if analysis.correlation < cfg.min_btc_correlation:
            ema_w = 0.0
            weights[t] = 0.0
            continue

        if garch_vols is not None and garch_vols[t] > 0:
            ann_vol = qm.time_series.annualize_vol(garch_vols[t])
        else:
            sd20 = float(np.std(mstr_rets[max(1, t - 20) : t + 1], ddof=1))
            ann_vol = qm.time_series.annualize_vol(max(sd20, 0.01))
        vol_cap = min(cfg.max_weight, cfg.target_annual_vol / max(ann_vol, 0.15))

        btc_bull = bool(btc[t] >= btc_sma50[t])
        qqq_bull = bool(qqq[t] >= qqq_sma50[t]) if np.isfinite(qqq_sma50[t]) else True
        macro_mult = _macro_stress_multiplier(float(vix[t]), qqq_bull, cfg)

        if z <= cfg.spread_entry_z:
            depth = min(1.0, (cfg.spread_entry_z - z) / 1.25)
            raw_w = 0.70 + 0.30 * depth
        elif z < 0.35:
            frac = (0.35 - z) / max(0.35 - cfg.spread_entry_z, 0.1)
            base_core = 0.50 if btc_bull else 0.15
            raw_w = base_core + (0.70 - base_core) * frac
        elif z < cfg.spread_exit_z:
            frac = (cfg.spread_exit_z - z) / max(cfg.spread_exit_z - 0.35, 0.1)
            raw_w = (0.35 if btc_bull else 0.10) * frac
        else:
            raw_w = 0.0

        # BTC weekend gap adjustment
        gap = float(btc_gap[t])
        if gap >= 3.0 and z < 0.20:
            raw_w = min(cfg.max_weight, raw_w + 0.10)
        elif gap <= -4.0:
            raw_w *= 0.75

        if analysis.adf_stat < -2.2 and 3.0 <= analysis.half_life_days <= 45.0:
            raw_w *= 1.12
        elif analysis.half_life_days > 90.0:
            raw_w *= 0.75

        capped = min(raw_w, vol_cap) * macro_mult

        # Causal 3-day EMA smoothing reduces costly daily churn while exiting immediately on extreme premium
        if z >= cfg.spread_exit_z + 0.35:
            ema_w = 0.0
        else:
            ema_w = 0.45 * capped + 0.55 * ema_w

        weights[t] = _clip_long_only(ema_w, cfg)

    return weights, zscores, corrs


def compute_ensemble_series(
    df: pd.DataFrame,
    w_regime: np.ndarray,
    w_spread: np.ndarray,
    cfg: BotConfig,
) -> np.ndarray:
    """Causally combine Regime+GARCH and Spread strategies via Ledoit-Wolf min-variance weights."""
    mstr_dkk = df["mstr_dkk"].to_numpy(dtype=float)
    n = mstr_dkk.size
    asset_rets = np.concatenate([[0.0], qm.time_series.simple_returns(mstr_dkk)])

    r1 = qm.research.strategy_returns(w_regime, asset_rets, cost=0.0025, lag=1)
    r2 = qm.research.strategy_returns(w_spread, asset_rets, cost=0.0025, lag=1)

    ensemble_w = np.zeros(n, dtype=float)
    default_alpha = 0.50

    for t in range(n):
        if t < cfg.train_window + 60:
            a1, a2 = default_alpha, 1.0 - default_alpha
        else:
            hist = np.column_stack([r1[t - 60 : t], r2[t - 60 : t]])
            if float(np.std(hist[:, 0])) > 1e-6 and float(np.std(hist[:, 1])) > 1e-6:
                try:
                    cov_shrunk, _ = qm.linear_algebra.ledoit_wolf_covariance(hist)
                    mv_w = qm.linear_algebra.min_variance_weights(cov_shrunk)
                    mv_w = np.clip(mv_w, 0.25, 0.75)
                    mv_w = mv_w / mv_w.sum()
                    a1, a2 = float(mv_w[0]), float(mv_w[1])
                except ValueError:
                    a1, a2 = default_alpha, 1.0 - default_alpha
            else:
                a1, a2 = default_alpha, 1.0 - default_alpha

        ensemble_w[t] = _clip_long_only(a1 * w_regime[t] + a2 * w_spread[t], cfg)

    return ensemble_w


def generate_all_strategy_weights(
    df: pd.DataFrame,
    cfg: BotConfig,
) -> dict[str, np.ndarray]:
    """Generate causal target weights for all 4 strategies over ``df``."""
    w_regime, bull_probs, garch_vols, kelly_fracs = compute_regime_garch_series(df, cfg)
    w_spread, zscores, corrs = compute_mstr_btc_spread_series(df, cfg, garch_vols=garch_vols)
    w_ensemble = compute_ensemble_series(df, w_regime, w_spread, cfg)
    w_bh = np.ones(len(df), dtype=float)

    return {
        "regime_garch_kelly": w_regime,
        "mstr_btc_spread": w_spread,
        "ensemble": w_ensemble,
        "buy_and_hold": w_bh,
        "_bull_probs": bull_probs,
        "_garch_vols": garch_vols,
        "_kelly_fracs": kelly_fracs,
        "_zscores": zscores,
        "_corrs": corrs,
    }


def generate_latest_signal(
    df: pd.DataFrame,
    strategy: str = "ensemble",
    config: BotConfig | None = None,
    fetch_iv: bool = True,
) -> SignalSnapshot:
    """Compute today's actionable long-only signal and full qtmath diagnostics."""
    cfg = config or BotConfig()
    if strategy not in STRATEGY_LABELS:
        raise ValueError(f"Ukendt strategi: {strategy}. Vælg blandt {list(STRATEGY_LABELS)}")

    all_w = generate_all_strategy_weights(df, cfg)
    target_weight = float(all_w[strategy][-1])

    prices = df["mstr_close"].to_numpy(dtype=float)
    btc_prices = df["pair_close"].to_numpy(dtype=float)
    vix, qqq, qqq_sma50, btc_gap = _macro_arrays(df)
    log_rets = qm.time_series.log_returns(prices)

    garch: GarchFitResult = fit_garch11(log_rets)
    hmm: HmmRegimeResult = fit_and_filter_hmm(log_rets, log_rets)
    win = min(cfg.spread_window, len(df))
    spr: SpreadAnalysisResult = analyze_mstr_btc_spread(prices[-win:], btc_prices[-win:])

    ac1 = qm.time_series.autocorrelation(log_rets[-min(60, len(log_rets)) :], lag=1) if log_rets.size >= 10 else 0.0
    recent_mu_ann = float(np.mean(log_rets[-min(40, len(log_rets)) :]) * 252.0)
    raw_k = qm.risk.kelly_continuous(recent_mu_ann, cfg.risk_free_annual, max(garch.next_annual_vol, 0.15))
    frac_k = float(np.clip(raw_k * cfg.kelly_fraction_scale, 0.0, cfg.max_weight))
    vol_w = min(cfg.max_weight, cfg.target_annual_vol / max(garch.next_annual_vol, 0.15))
    geo_growth = qm.optimization.volatility_drag_growth(recent_mu_ann, garch.next_annual_vol)

    vix_now = float(vix[-1])
    qqq_bull = bool(qqq[-1] >= qqq_sma50[-1]) if np.isfinite(qqq_sma50[-1]) else True
    btc_gap_now = float(btc_gap[-1])
    if vix_now >= cfg.vix_stress and not qqq_bull:
        macro_label = "Makro-panik (Risk-off)"
    elif vix_now >= cfg.vix_caution and not qqq_bull:
        macro_label = "Makro-forsigtig"
    else:
        macro_label = "Normal makro"

    iv_info = fetch_mstr_options_iv(float(prices[-1]), rf_annual=cfg.risk_free_annual) if fetch_iv else {"available": False}
    atm_iv_pct = iv_info.get("atm_iv_pct") if iv_info.get("available") else None
    iv_expiry = iv_info.get("expiry") if iv_info.get("available") else None
    iv_minus_garch = (float(atm_iv_pct) - garch.next_annual_vol * 100.0) if atm_iv_pct is not None else None

    bull_p = hmm.bull_prob_latest * 100.0
    bear_p = hmm.bear_prob_latest * 100.0
    regime_label = "Roligt / Optrend-regime" if hmm.bull_prob_latest >= 0.55 else (
        "Stress / Høj-volatilitet" if hmm.bear_prob_latest >= 0.55 else "Overgangsregime"
    )

    if target_weight >= 0.70:
        action = "Stærkt køb / Høj MSTR-andel"
    elif target_weight >= 0.30:
        action = "Moderat MSTR-eksponering"
    elif target_weight > 0.05:
        action = "Forsigtig lille position"
    else:
        action = "Kontanter (DKK) / Afvent"

    reasons = [
        f"HMM-regime: {regime_label} ({bull_p:.0f}% bull).",
        f"GARCH(1,1) årlig vol: {garch.next_annual_vol * 100:.1f}% (mål {cfg.target_annual_vol * 100:.0f}%).",
        f"Makro: {macro_label} (VIX {vix_now:.1f}, QQQ {'over' if qqq_bull else 'under'} SMA50).",
        f"MSTR/BTC spread z: {spr.latest_zscore:+.2f} (korr. {spr.correlation:.2f}, half-life {spr.half_life_days:.1f}d).",
    ]
    if atm_iv_pct is not None and iv_minus_garch is not None:
        reasons.append(f"Options IV ({iv_expiry}): {atm_iv_pct:.1f}% (VRP {iv_minus_garch:+.1f}% ift. GARCH).")

    last = df.iloc[-1]
    dt = pd.Timestamp(df.index[-1]).strftime("%Y-%m-%d")

    return SignalSnapshot(
        date=dt,
        strategy=strategy,
        strategy_label=STRATEGY_LABELS[strategy],
        target_weight=target_weight,
        action_label=action,
        mstr_usd=float(last["mstr_close"]),
        btc_usd=float(last["pair_close"]),
        usddkk=float(last["usddkk"]),
        mstr_dkk=float(last["mstr_dkk"]),
        vix_close=vix_now,
        qqq_above_sma50=qqq_bull,
        macro_label=macro_label,
        btc_gap_pct=btc_gap_now,
        atm_iv_pct=atm_iv_pct,
        iv_minus_garch_pct=iv_minus_garch,
        iv_expiry=iv_expiry,
        regime_label=regime_label,
        bull_prob_pct=bull_p,
        bear_prob_pct=bear_p,
        hmm_expected_bull_days=float(hmm.expected_durations[hmm.bull_state_idx]),
        hmm_expected_bear_days=float(hmm.expected_durations[hmm.bear_state_idx]),
        garch_daily_vol_pct=garch.next_daily_vol * 100.0,
        garch_annual_vol_pct=garch.next_annual_vol * 100.0,
        garch_5d_annual_vol_pct=garch.forecast_5d_annual_vol * 100.0,
        kelly_raw_weight=raw_k,
        kelly_fractional_weight=frac_k,
        vol_target_weight=vol_w,
        volatility_drag_growth_pct=geo_growth * 100.0,
        autocorr_lag1=float(ac1),
        spread_zscore=spr.latest_zscore,
        spread_beta=spr.beta,
        spread_correlation=spr.correlation,
        spread_r_squared=spr.r_squared,
        spread_adf_stat=spr.adf_stat,
        spread_stationary_5pct=spr.stationary_5pct,
        spread_half_life_days=spr.half_life_days,
        rationale=" ".join(reasons),
    )
