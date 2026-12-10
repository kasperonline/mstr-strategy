"""Zero-look-ahead walk-forward backtester with Next-Day Open execution and Danish broker fees."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd
import qtmath as qm

from .config import (
    BROKER_PROFILE_IDS,
    BROKER_PROFILES,
    STRATEGY_IDS,
    STRATEGY_LABELS,
    BotConfig,
    calculate_broker_fee_dkk,
)
from .quant import compute_strategy_audit
from .strategies import generate_all_strategy_weights


@dataclass
class BacktestStrategyResult:
    strategy: str
    label: str
    metrics: dict
    dates: list[str]
    equity_dkk: list[float]
    drawdown_pct: list[float]
    weights: list[float]
    kill_switch_triggers: int
    total_trades: int
    total_cost_dkk: float
    total_commission_dkk: float
    total_fx_fee_dkk: float
    total_slippage_dkk: float
    avg_exposure_pct: float

    def to_dict(self) -> dict:
        return {
            "strategy": self.strategy,
            "label": self.label,
            "metrics": self.metrics,
            "dates": self.dates,
            "equity_dkk": [round(v, 2) for v in self.equity_dkk],
            "drawdown_pct": [round(v, 2) for v in self.drawdown_pct],
            "weights": [round(v, 4) for v in self.weights],
            "kill_switch_triggers": self.kill_switch_triggers,
            "total_trades": self.total_trades,
            "total_cost_dkk": round(self.total_cost_dkk, 2),
            "total_commission_dkk": round(self.total_commission_dkk, 2),
            "total_fx_fee_dkk": round(self.total_fx_fee_dkk, 2),
            "total_slippage_dkk": round(self.total_slippage_dkk, 2),
            "avg_exposure_pct": round(self.avg_exposure_pct, 1),
        }


def _estimate_microstructure_slippage(
    mstr_usd: float,
    order_shares: float,
    daily_volume: float,
    daily_vol: float,
    cfg: BotConfig,
) -> float:
    """One-way market microstructure slippage (Level 9 half-spread + sqrt impact)."""
    half_spread = cfg.broker.spread_bps / 2.0
    bid = mstr_usd * (1.0 - half_spread / 1e4)
    ask = mstr_usd * (1.0 + half_spread / 1e4)
    half_spread_bps = float(qm.microstructure.half_spread_cost_bps(bid, ask))

    impact_frac = float(
        qm.microstructure.sqrt_impact(
            sigma=max(daily_vol, 0.005),
            order_size=max(order_shares, 0.0),
            daily_volume=max(daily_volume, 100_000.0),
            y=cfg.impact_y,
        )
    )
    return half_spread_bps / 1e4 + impact_frac


def _simulate_single_strategy(
    df: pd.DataFrame,
    raw_weights: np.ndarray,
    garch_vols: np.ndarray,
    strategy: str,
    cfg: BotConfig,
    start_idx: int,
) -> dict:
    """Simulate DKK cash+shares portfolio strictly causally at Next-Day Open with Danish fees.

    Zero-look-ahead guarantees:
    - Decision at Open[i] uses ONLY data strictly from bar i-1 or earlier:
      raw_weights[i-1], garch_vols[i-1], mstr_close[i-1], sma20[i-1], sma60[i-1], vix[i-1].
    - Trade executes at mstr_open[i] / mstr_open_dkk[i] with real mark-to-market share drift.
    - Exact Saxo/Nordnet commission (with minimum kurtage) + FX fee + microstructure slippage.
    - 0% cash yield (matching Saxo/Nordnet ASK & paper.py).
    """
    mstr_close = df["mstr_close"].to_numpy(dtype=float)
    mstr_open = (
        df["mstr_open"].to_numpy(dtype=float)
        if "mstr_open" in df.columns
        else mstr_close.copy()
    )
    usddkk_all = df["usddkk"].to_numpy(dtype=float)
    mstr_dkk_close = df["mstr_dkk"].to_numpy(dtype=float)
    mstr_dkk_open = (
        df["mstr_open_dkk"].to_numpy(dtype=float)
        if "mstr_open_dkk" in df.columns
        else mstr_open * usddkk_all
    )
    volumes = df["mstr_volume"].to_numpy(dtype=float)
    vix_all = df["vix_close"].to_numpy(dtype=float) if "vix_close" in df.columns else np.full(len(df), 20.0)
    sma20_all = pd.Series(mstr_close).rolling(20, min_periods=10).mean().to_numpy()
    sma60_all = pd.Series(mstr_close).rolling(60, min_periods=20).mean().to_numpy()

    n = len(df)
    # Clamp start_idx >= 1 so [i-1] is always valid
    s0 = max(1, start_idx)
    m = n - s0

    equity = np.empty(m, dtype=float)
    executed_w = np.zeros(m, dtype=float)
    daily_strat_rets = np.zeros(m, dtype=float)

    cash_dkk = float(cfg.initial_capital_dkk)
    shares = 0.0
    peak_eq = cash_dkk
    prev_eq = cash_dkk

    kill_active = False
    kill_triggers = 0
    total_trades = 0
    total_commission_dkk = 0.0
    total_fx_fee_dkk = 0.0
    total_slippage_dkk = 0.0

    for k in range(m):
        i = s0 + k  # Index into full df
        prev = i - 1  # Strictly prior bar known BEFORE Open[i]

        open_usd = float(mstr_open[i])
        open_dkk = float(mstr_dkk_open[i])
        usddkk = float(usddkk_all[i])

        # Mark portfolio to Open[i] BEFORE trading (captures true mark-to-market weight drift!)
        eq_open = cash_dkk + shares * open_dkk
        peak_eq = max(peak_eq, eq_open)
        current_w = (shares * open_dkk / eq_open) if eq_open > 0 else 0.0

        # Strictly causal signal from close of bar [i-1]
        desired_w = 1.0 if strategy == "buy_and_hold" else float(np.clip(raw_weights[prev], 0.0, 1.0))

        # Strictly causal kill-switch checked ONLY on [i-1] metrics before trading at Open[i]
        if cfg.use_kill_switch and strategy != "buy_and_hold":
            dd = (peak_eq - eq_open) / peak_eq if peak_eq > 0 else 0.0
            ann_vol_prev = qm.time_series.annualize_vol(max(float(garch_vols[prev]), 0.01))
            if not kill_active and dd >= cfg.max_drawdown_limit:
                kill_active = True
                kill_triggers += 1
            elif kill_active:
                s20_ok = np.isfinite(sma20_all[prev]) and mstr_close[prev] > sma20_all[prev]
                s60_ok = np.isfinite(sma60_all[prev]) and np.isfinite(sma20_all[prev]) and sma20_all[prev] > sma60_all[prev]
                calm_vol = ann_vol_prev <= cfg.target_annual_vol * 1.45 and s20_ok
                bull_breakout = s20_ok and s60_ok and float(vix_all[prev]) < cfg.vix_caution
                if calm_vol or bull_breakout:
                    kill_active = False
                    peak_eq = eq_open  # Reset high-water mark after deliberate risk reset
            if kill_active:
                desired_w = 0.0

        # Deadband buffer avoids churning on tiny drifts (except full exit or initial entry)
        delta_w = desired_w - current_w
        should_trade = (
            (strategy == "buy_and_hold" and k == 0)
            or abs(delta_w) >= cfg.min_rebalance_delta
            or (desired_w == 0.0 and shares > 1e-8)
            or (current_w == 0.0 and desired_w >= 0.05)
        )

        if should_trade and eq_open > 0.0 and open_dkk > 0.0:
            target_shares = (eq_open * desired_w) / open_dkk
            if not cfg.fractional_shares:
                target_shares = float(math.floor(target_shares))

            delta_shares = target_shares - shares
            if delta_shares < -shares:
                delta_shares = -shares

            order_notional_est = abs(delta_shares) * open_dkk
            # Avoid micro-orders smaller than 100 DKK unless closing the entire position
            is_full_exit = desired_w == 0.0 and shares > 1e-8
            if order_notional_est >= 100.0 or is_full_exit:
                side = "buy" if delta_shares > 0 else "sell"
                qty = abs(delta_shares)

                slip_frac = _estimate_microstructure_slippage(
                    mstr_usd=open_usd,
                    order_shares=qty,
                    daily_volume=float(volumes[prev]),
                    daily_vol=float(garch_vols[prev]),
                    cfg=cfg,
                )
                fill_dkk = open_dkk * (1.0 + slip_frac) if side == "buy" else open_dkk * (1.0 - slip_frac)

                if side == "buy":
                    # Reserve enough cash for both proportional FX/commission AND minimum kurtage
                    prof = cfg.broker
                    min_comm_dkk = max(prof.min_commission_dkk, prof.min_commission_usd * max(usddkk, 1.0))
                    prop_rate = (prof.commission_bps + prof.fx_fee_bps) / 1e4
                    max_qty_prop = cash_dkk / (fill_dkk * (1.0 + prop_rate))
                    max_qty_min = max(0.0, (cash_dkk - min_comm_dkk)) / (fill_dkk * (1.0 + prof.fx_fee_bps / 1e4))
                    max_affordable = min(max_qty_prop, max_qty_min)
                    if not cfg.fractional_shares:
                        max_affordable = float(math.floor(max_affordable))
                    qty = min(qty, max(0.0, max_affordable))

                if qty > 1e-8:
                    notional_dkk = qty * fill_dkk
                    fee = calculate_broker_fee_dkk(notional_dkk, usddkk, cfg.broker_profile)
                    comm_dkk = float(fee["commission_dkk"])
                    fx_dkk = float(fee["fx_fee_dkk"])
                    broker_fee = float(fee["total_broker_fee_dkk"])
                    slip_dkk = qty * abs(fill_dkk - open_dkk)

                    if side == "buy":
                        total_outflow = notional_dkk + broker_fee
                        if total_outflow <= cash_dkk + 1e-6:
                            shares += qty
                            cash_dkk = max(0.0, cash_dkk - total_outflow)
                            total_commission_dkk += comm_dkk
                            total_fx_fee_dkk += fx_dkk
                            total_slippage_dkk += slip_dkk
                            total_trades += 1
                    else:
                        proceeds = max(0.0, notional_dkk - broker_fee)
                        shares = max(0.0, shares - qty)
                        cash_dkk += proceeds
                        if shares < 1e-8:
                            shares = 0.0
                        total_commission_dkk += comm_dkk
                        total_fx_fee_dkk += fx_dkk
                        total_slippage_dkk += slip_dkk
                        total_trades += 1

        # Record exposure held during bar i (after Open[i] rebalance)
        eq_after_open = cash_dkk + shares * open_dkk
        held_w = (shares * open_dkk / eq_after_open) if eq_after_open > 0 else 0.0
        executed_w[k] = held_w

        # Mark-to-market at end of holding period: Open[i+1] (or Close[i] on the very last bar)
        mark_dkk = float(mstr_dkk_open[i + 1]) if (i + 1) < n else float(mstr_dkk_close[i])
        eq_end = max(cash_dkk + shares * mark_dkk, 1.0)
        peak_eq = max(peak_eq, eq_end)

        daily_strat_rets[k] = (eq_end / prev_eq - 1.0) if prev_eq > 0 else 0.0
        prev_eq = eq_end
        equity[k] = eq_end

    peaks = np.maximum.accumulate(np.concatenate([[cfg.initial_capital_dkk], equity]))[1:]
    dd_pct = ((peaks - equity) / np.maximum(peaks, 1e-9)) * 100.0
    total_cost_dkk = total_commission_dkk + total_fx_fee_dkk + total_slippage_dkk

    return {
        "equity": equity,
        "dd_pct": dd_pct,
        "executed_w": executed_w,
        "daily_rets": daily_strat_rets,
        "kill_triggers": kill_triggers,
        "total_trades": total_trades,
        "total_cost_dkk": total_cost_dkk,
        "total_commission_dkk": total_commission_dkk,
        "total_fx_fee_dkk": total_fx_fee_dkk,
        "total_slippage_dkk": total_slippage_dkk,
    }


def _build_broker_comparison(
    df: pd.DataFrame,
    all_w: dict,
    cfg: BotConfig,
    strategies: tuple[str, ...],
    start_idx: int,
) -> dict[str, dict]:
    """Compare 5y final equity and total Danish broker fees across Saxo & Nordnet profiles."""
    comparison: dict[str, dict] = {}
    garch_vols = all_w["_garch_vols"]
    for bid in BROKER_PROFILE_IDS:
        bcfg = replace(cfg, broker_profile=bid)
        strat_rows: dict[str, dict] = {}
        for strat in strategies:
            sim = _simulate_single_strategy(df, all_w[strat], garch_vols, strat, bcfg, start_idx=start_idx)
            final_eq = float(sim["equity"][-1])
            ret_pct = (final_eq / cfg.initial_capital_dkk - 1.0) * 100.0
            strat_rows[strat] = {
                "final_equity_dkk": round(final_eq, 2),
                "total_return_pct": round(ret_pct, 2),
                "total_trades": int(sim["total_trades"]),
                "total_cost_dkk": round(float(sim["total_cost_dkk"]), 2),
                "total_commission_dkk": round(float(sim["total_commission_dkk"]), 2),
                "total_fx_fee_dkk": round(float(sim["total_fx_fee_dkk"]), 2),
                "total_slippage_dkk": round(float(sim["total_slippage_dkk"]), 2),
            }
        prof = BROKER_PROFILES[bid]
        comparison[bid] = {
            "profile": prof.to_dict(),
            "strategies": strat_rows,
        }
    return comparison


def run_backtest_suite(
    df: pd.DataFrame,
    config: BotConfig | None = None,
    strategies: tuple[str, ...] = STRATEGY_IDS,
    precomputed_weights: dict | None = None,
    include_broker_comparison: bool = True,
) -> dict:
    """Run all strategies strictly out-of-sample with Next-Day Open execution & Danish fees."""
    cfg = config or BotConfig()
    all_w = precomputed_weights if precomputed_weights is not None else generate_all_strategy_weights(df, cfg)
    garch_vols = all_w["_garch_vols"]
    zscores = all_w["_zscores"]
    bull_probs = all_w["_bull_probs"]

    n = len(df)
    start_idx = min(cfg.train_window, max(60, n // 2))
    if start_idx >= n - 10:
        start_idx = max(1, n // 3)
    start_idx = max(1, start_idx)

    eval_dates = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in df.index[start_idx:]]
    # Currency-matched BTC-DKK returns for accurate DKK beta/alpha vs Bitcoin
    btc_dkk = (df["pair_close"].to_numpy(dtype=float) * df["usddkk"].to_numpy(dtype=float))[start_idx:]
    btc_dkk_rets = np.concatenate([[0.0], qm.time_series.simple_returns(btc_dkk)])

    raw_runs: dict[str, dict] = {}
    daily_sharpes: list[float] = []

    for strat in strategies:
        sim = _simulate_single_strategy(df, all_w[strat], garch_vols, strat, cfg, start_idx=start_idx)
        raw_runs[strat] = sim
        strat_rets = sim["daily_rets"]
        if strat_rets.size >= 5 and float(np.std(strat_rets, ddof=1)) > 1e-10:
            daily_sharpes.append(qm.risk.sharpe_ratio(strat_rets, rf=cfg.risk_free_annual / 252.0))

    sr_std_trials = float(np.std(daily_sharpes, ddof=1)) if len(daily_sharpes) >= 2 else 0.04
    sr_std_trials = max(sr_std_trials, 0.015)

    results: dict[str, dict] = {}
    for strat in strategies:
        sim = raw_runs[strat]
        metrics = compute_strategy_audit(
            equity_dkk=sim["equity"],
            daily_returns=sim["daily_rets"],
            btc_dkk_returns=btc_dkk_rets,
            initial_capital_dkk=cfg.initial_capital_dkk,
            executed_weights=sim["executed_w"],
            rf_annual=cfg.risk_free_annual,
            confidence=cfg.var_confidence,
            n_trials=len(strategies),
            sr_std_trials=sr_std_trials,
        )
        bt = BacktestStrategyResult(
            strategy=strat,
            label=STRATEGY_LABELS[strat],
            metrics=metrics,
            dates=eval_dates,
            equity_dkk=sim["equity"].tolist(),
            drawdown_pct=sim["dd_pct"].tolist(),
            weights=sim["executed_w"].tolist(),
            kill_switch_triggers=sim["kill_triggers"],
            total_trades=sim["total_trades"],
            total_cost_dkk=sim["total_cost_dkk"],
            total_commission_dkk=sim["total_commission_dkk"],
            total_fx_fee_dkk=sim["total_fx_fee_dkk"],
            total_slippage_dkk=sim["total_slippage_dkk"],
            avg_exposure_pct=float(np.mean(sim["executed_w"]) * 100.0),
        )
        results[strat] = bt.to_dict()

    active_strats = [s for s in strategies if s != "buy_and_hold"]
    best_active = (
        max(active_strats, key=lambda s: results[s]["metrics"]["sharpe_annual"])
        if active_strats
        else strategies[0]
    )

    payload = {
        "config": cfg.to_dict(),
        "execution_model": "next_day_open_zero_lookahead",
        "broker_profile": cfg.broker_profile,
        "broker": cfg.broker.to_dict(),
        "eval_start_date": eval_dates[0],
        "eval_end_date": eval_dates[-1],
        "eval_days": len(eval_dates),
        "best_active_strategy": best_active,
        "diagnostics": {
            "dates": eval_dates,
            "mstr_usd": [round(float(v), 2) for v in df["mstr_close"].to_numpy()[start_idx:]],
            "mstr_dkk": [round(float(v), 2) for v in df["mstr_dkk"].to_numpy()[start_idx:]],
            "spread_zscore": [round(float(v), 3) for v in zscores[start_idx:]],
            "bull_prob_pct": [round(float(v) * 100.0, 1) for v in bull_probs[start_idx:]],
            "garch_ann_vol_pct": [
                round(float(qm.time_series.annualize_vol(v)) * 100.0, 1) for v in garch_vols[start_idx:]
            ],
        },
        "strategies": results,
    }
    if include_broker_comparison:
        payload["broker_comparison"] = _build_broker_comparison(df, all_w, cfg, strategies, start_idx=start_idx)
    return payload
