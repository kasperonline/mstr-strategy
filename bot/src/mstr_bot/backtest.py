"""Walk-forward causal backtester with qtmath microstructure costs and risk controls."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
import qtmath as qm

from .config import STRATEGY_IDS, STRATEGY_LABELS, BotConfig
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
            "avg_exposure_pct": round(self.avg_exposure_pct, 1),
        }


def _estimate_execution_cost_rate(
    mstr_usd: float,
    order_shares: float,
    daily_volume: float,
    daily_vol: float,
    cfg: BotConfig,
) -> float:
    """One-way proportional execution cost combining Level 9 spread + impact + FX/commission."""
    half_spread = cfg.spread_bps / 2.0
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
    broker_bps = cfg.fx_fee_bps + cfg.commission_bps
    return (half_spread_bps + broker_bps) / 1e4 + impact_frac


def _simulate_single_strategy(
    df: pd.DataFrame,
    raw_weights: np.ndarray,
    garch_vols: np.ndarray,
    strategy: str,
    cfg: BotConfig,
    start_idx: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, int, int, float]:
    """Simulate DKK equity curve strictly causally with lag_signal(lag=1) and costs."""
    mstr_dkk = df["mstr_dkk"].to_numpy(dtype=float)
    mstr_usd = df["mstr_close"].to_numpy(dtype=float)
    volumes = df["mstr_volume"].to_numpy(dtype=float)
    n = len(df)

    # Anti-look-ahead: signal computed at day t becomes active position on day t+1
    lagged = qm.research.lag_signal(raw_weights, lag=1)
    if strategy == "buy_and_hold":
        lagged[start_idx:] = 1.0

    # Slice to out-of-sample walk-forward period so Buy & Hold and strategies start on the exact same date
    mstr_dkk_eval = mstr_dkk[start_idx:]
    mstr_usd_eval = mstr_usd[start_idx:]
    vol_eval = volumes[start_idx:]
    gvol_eval = garch_vols[start_idx:]
    w_eval = np.clip(lagged[start_idx:], 0.0, 1.0)
    m = len(mstr_dkk_eval)

    # Daily DKK simple returns of holding MSTR
    dkk_rets = np.concatenate([[0.0], qm.time_series.simple_returns(mstr_dkk_eval)])
    sma20 = pd.Series(mstr_usd).rolling(20, min_periods=10).mean().to_numpy()[start_idx:]
    sma60 = pd.Series(mstr_usd).rolling(60, min_periods=20).mean().to_numpy()[start_idx:]
    vix_eval = (
        df["vix_close"].to_numpy(dtype=float)[start_idx:]
        if "vix_close" in df.columns
        else np.full(m, 20.0)
    )

    equity = np.empty(m, dtype=float)
    executed_w = np.zeros(m, dtype=float)
    daily_strat_rets = np.zeros(m, dtype=float)

    eq = float(cfg.initial_capital_dkk)
    peak = eq
    current_w = 0.0
    kill_active = False
    kill_triggers = 0
    total_trades = 0
    total_cost_dkk = 0.0

    for t in range(m):
        desired_w = float(w_eval[t])

        # Apply kill-switch only to active quant strategies (never to Buy & Hold benchmark)
        if cfg.use_kill_switch and strategy != "buy_and_hold":
            dd = (peak - eq) / peak if peak > 0 else 0.0
            ann_vol = qm.time_series.annualize_vol(max(float(gvol_eval[t]), 0.01))
            if not kill_active and dd >= cfg.max_drawdown_limit:
                kill_active = True
                kill_triggers += 1
            elif kill_active:
                # Re-enable once volatility cools OR clear uptrend resumes with calm VIX
                calm_vol = ann_vol <= cfg.target_annual_vol * 1.45 and mstr_usd_eval[t] > sma20[t]
                bull_breakout = (
                    mstr_usd_eval[t] > sma20[t]
                    and sma20[t] > sma60[t]
                    and float(vix_eval[t]) < cfg.vix_caution
                )
                if calm_vol or bull_breakout:
                    kill_active = False
                    peak = eq  # Reset high-water mark after deliberate risk reset
            if kill_active:
                desired_w = 0.0

        # Avoid churning on tiny weight changes unless exiting to 0 or entering from 0
        delta_w = abs(desired_w - current_w)
        if (
            strategy != "buy_and_hold"
            and delta_w < cfg.min_rebalance_delta
            and desired_w > 0.0
            and current_w > 0.0
        ):
            desired_w = current_w
            delta_w = 0.0

        # Optional whole-share discretization for realistic 10.000 DKK retail simulation
        if not cfg.fractional_shares and eq > 0 and mstr_dkk_eval[t] > 0:
            target_shares = math.floor((eq * desired_w) / mstr_dkk_eval[t])
            desired_w = float(np.clip((target_shares * mstr_dkk_eval[t]) / eq, 0.0, 1.0))
            delta_w = abs(desired_w - current_w)

        trade_cost_frac = 0.0
        if delta_w > 1e-6:
            trade_notional_dkk = eq * delta_w
            order_shares = trade_notional_dkk / max(mstr_dkk_eval[t], 1e-6)
            cost_rate = _estimate_execution_cost_rate(
                mstr_usd=float(mstr_usd_eval[t]),
                order_shares=order_shares,
                daily_volume=float(vol_eval[t]),
                daily_vol=float(gvol_eval[t]),
                cfg=cfg,
            )
            trade_cost_frac = delta_w * cost_rate
            total_cost_dkk += eq * trade_cost_frac
            total_trades += 1
            current_w = desired_w

        # Apply daily return (bar 0 is initial entry day -> only entry cost, no prior return)
        if t == 0:
            r_net = -trade_cost_frac
        else:
            cash_rate = (1.0 - current_w) * (cfg.risk_free_annual / 252.0) * 0.5  # conservative DKK cash yield
            r_net = current_w * float(dkk_rets[t]) + cash_rate - trade_cost_frac

        eq = max(eq * (1.0 + r_net), 1.0)
        peak = max(peak, eq)
        equity[t] = eq
        executed_w[t] = current_w
        daily_strat_rets[t] = r_net

    peaks = np.maximum.accumulate(equity)
    dd_pct = ((peaks - equity) / peaks) * 100.0
    return equity, dd_pct, executed_w, daily_strat_rets, kill_triggers, total_trades, total_cost_dkk


def run_backtest_suite(
    df: pd.DataFrame,
    config: BotConfig | None = None,
    strategies: tuple[str, ...] = STRATEGY_IDS,
) -> dict:
    """Run all strategies over the exact same out-of-sample walk-forward period.

    Computes cross-strategy Sharpe dispersion so ``deflated_sharpe_ratio`` reflects
    genuine multiple-testing correction across the strategies evaluated.
    """
    cfg = config or BotConfig()
    all_w = generate_all_strategy_weights(df, cfg)
    garch_vols = all_w["_garch_vols"]
    zscores = all_w["_zscores"]
    bull_probs = all_w["_bull_probs"]

    n = len(df)
    start_idx = min(cfg.train_window, max(60, n // 2))
    if start_idx >= n - 10:
        start_idx = max(1, n // 3)

    eval_dates = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in df.index[start_idx:]]
    btc_eval = df["pair_close"].to_numpy(dtype=float)[start_idx:]
    btc_rets = np.concatenate([[0.0], qm.time_series.simple_returns(btc_eval)])

    raw_runs: dict[str, tuple] = {}
    daily_sharpes: list[float] = []

    for strat in strategies:
        res = _simulate_single_strategy(df, all_w[strat], garch_vols, strat, cfg, start_idx=start_idx)
        raw_runs[strat] = res
        strat_rets = res[3]
        if strat_rets.size >= 5 and float(np.std(strat_rets, ddof=1)) > 1e-10:
            daily_sharpes.append(qm.risk.sharpe_ratio(strat_rets, rf=cfg.risk_free_annual / 252.0))

    sr_std_trials = float(np.std(daily_sharpes, ddof=1)) if len(daily_sharpes) >= 2 else 0.04
    sr_std_trials = max(sr_std_trials, 0.015)

    results: dict[str, dict] = {}
    for strat in strategies:
        equity, dd_pct, exec_w, strat_rets, kill_triggers, total_trades, total_cost_dkk = raw_runs[strat]
        metrics = compute_strategy_audit(
            equity_dkk=equity,
            daily_returns=strat_rets,
            btc_returns=btc_rets,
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
            equity_dkk=equity.tolist(),
            drawdown_pct=dd_pct.tolist(),
            weights=exec_w.tolist(),
            kill_switch_triggers=kill_triggers,
            total_trades=total_trades,
            total_cost_dkk=total_cost_dkk,
            avg_exposure_pct=float(np.mean(exec_w) * 100.0),
        )
        results[strat] = bt.to_dict()

    # Best active (non-benchmark) strategy by annualized Sharpe
    active_strats = [s for s in strategies if s != "buy_and_hold"]
    best_active = max(active_strats, key=lambda s: results[s]["metrics"]["sharpe_annual"]) if active_strats else strategies[0]

    return {
        "config": cfg.to_dict(),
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
