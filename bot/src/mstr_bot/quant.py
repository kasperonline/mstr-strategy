"""Quantitative math wrappers built strictly on top of qtmath."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import qtmath as qm
from scipy.optimize import minimize
from scipy.stats import kurtosis, skew

# MacKinnon (2010) 5% Engle-Granger residual cointegration critical value for 2 variables (~T=120)
ENGLE_GRANGER_CRIT_5PCT = -3.45


@dataclass(frozen=True)
class GarchFitResult:
    omega: float
    alpha: float
    beta: float
    next_daily_vol: float
    next_annual_vol: float
    forecast_5d_annual_vol: float
    long_run_annual_vol: float
    converged: bool


@dataclass(frozen=True)
class HmmRegimeResult:
    transition_matrix: np.ndarray
    means: np.ndarray
    stds: np.ndarray
    bull_state_idx: int  # Calm / low-volatility state
    bear_state_idx: int  # Stress / high-volatility state
    filtered_probs: np.ndarray  # shape (T, 2)
    bull_prob_latest: float
    bear_prob_latest: float
    expected_durations: np.ndarray
    stationary_probs: np.ndarray


@dataclass(frozen=True)
class SpreadAnalysisResult:
    beta: float
    intercept: float
    correlation: float
    r_squared: float
    adf_stat: float
    adf_crit_5pct: float
    stationary_5pct: bool
    half_life_days: float
    latest_zscore: float
    spread_series: np.ndarray


def fit_garch11(returns: np.ndarray) -> GarchFitResult:
    """Fit GARCH(1,1) using qtmath.time_series.garch_neg_loglik with rescaled omega."""
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if r.size < 20:
        sample_var = max(float(np.var(r)) if r.size >= 2 else 0.0016, 1e-6)
        ann = qm.time_series.annualize_vol(math.sqrt(sample_var))
        return GarchFitResult(
            omega=0.05 * sample_var,
            alpha=0.08,
            beta=0.87,
            next_daily_vol=math.sqrt(sample_var),
            next_annual_vol=ann,
            forecast_5d_annual_vol=ann,
            long_run_annual_vol=ann,
            converged=False,
        )

    sample_var = max(float(np.var(r)), 1e-7)
    # Rescale omega as u = omega / sample_var so all 3 parameters are O(1) for L-BFGS-B
    x0 = np.array([0.05, 0.09, 0.86], dtype=float)
    bounds = [(1e-4, 0.50), (0.01, 0.35), (0.50, 0.97)]

    def objective(params: np.ndarray) -> float:
        u_omega, alpha, beta = float(params[0]), float(params[1]), float(params[2])
        omega = u_omega * sample_var
        if omega <= 0.0 or alpha < 0.0 or beta < 0.0:
            return 1e8
        persistence = alpha + beta
        if persistence >= 0.995:
            # Smooth quadratic barrier instead of flat 1e12 cliff so L-BFGS-B retains gradient
            excess = persistence - 0.994
            return 1e6 + 1e9 * (excess * excess)
        try:
            val = float(qm.time_series.garch_neg_loglik((omega, alpha, beta), r))
            return val if math.isfinite(val) else 1e8
        except ValueError:
            return 1e8

    res = minimize(objective, x0, method="L-BFGS-B", bounds=bounds, options={"maxiter": 60})
    if res.success and (res.x[1] + res.x[2]) < 0.995 and res.x[0] > 0:
        omega = float(res.x[0]) * sample_var
        alpha, beta = float(res.x[1]), float(res.x[2])
        converged = True
    else:
        omega, alpha, beta = 0.05 * sample_var, 0.08, 0.87
        converged = False

    var_path = qm.time_series.garch_variance_path(r, omega, alpha, beta, init_var=sample_var)
    next_var = qm.time_series.garch_next_variance(omega, alpha, beta, float(r[-1]), float(var_path[-1]))
    forecast_vars = qm.time_series.garch_forecast(omega, alpha, beta, next_var, horizon=5)
    lr_var = qm.time_series.garch_long_run_variance(omega, alpha, beta)

    next_daily_vol = math.sqrt(max(next_var, 1e-8))
    return GarchFitResult(
        omega=omega,
        alpha=alpha,
        beta=beta,
        next_daily_vol=next_daily_vol,
        next_annual_vol=qm.time_series.annualize_vol(next_daily_vol),
        forecast_5d_annual_vol=qm.time_series.annualize_vol(math.sqrt(max(float(np.mean(forecast_vars)), 1e-8))),
        long_run_annual_vol=qm.time_series.annualize_vol(math.sqrt(max(lr_var, 1e-8))),
        converged=converged,
    )


def fit_and_filter_hmm(train_returns: np.ndarray, filter_returns: np.ndarray, seed: int = 7) -> HmmRegimeResult:
    """Fit 2-state Gaussian HMM on train_returns only, then causally filter filter_returns.

    States are identified strictly by volatility (lowest std = Calm/Low-vol state,
    highest std = Stress/High-vol state) to prevent sample-mean label inversion on MSTR.
    """
    tr = np.asarray(train_returns, dtype=float)
    fr = np.asarray(filter_returns, dtype=float)

    if tr.size < 30 or np.std(tr) < 1e-8:
        P = np.array([[0.90, 0.10], [0.10, 0.90]])
        means = np.array([-0.002, 0.002])
        stds = np.array([0.045, 0.030])
        probs = np.full((max(fr.size, 1), 2), 0.5)
        return HmmRegimeResult(
            transition_matrix=P,
            means=means,
            stds=stds,
            bull_state_idx=1,
            bear_state_idx=0,
            filtered_probs=probs,
            bull_prob_latest=0.5,
            bear_prob_latest=0.5,
            expected_durations=qm.research.expected_duration(P),
            stationary_probs=qm.research.stationary_distribution(P),
        )

    P, means, stds, _ = qm.research.fit_gaussian_hmm(tr, n_states=2, n_iter=35, seed=seed)
    P = np.clip(P, 1e-4, 1.0)
    P = P / P.sum(axis=1, keepdims=True)

    # Identify calm ("Bull/Low-vol") state unambiguously by LOWER volatility.
    # Sorting by sample mean fails on MSTR because high-vol mania regimes can have high sample means.
    calm_idx = int(np.argmin(stds))
    stress_idx = 1 - calm_idx

    filtered = qm.research.hmm_filter(fr, P, means, stds)
    return HmmRegimeResult(
        transition_matrix=P,
        means=means,
        stds=stds,
        bull_state_idx=calm_idx,
        bear_state_idx=stress_idx,
        filtered_probs=filtered,
        bull_prob_latest=float(filtered[-1, calm_idx]),
        bear_prob_latest=float(filtered[-1, stress_idx]),
        expected_durations=qm.research.expected_duration(P),
        stationary_probs=qm.research.stationary_distribution(P),
    )


def analyze_mstr_btc_spread(mstr_prices: np.ndarray, btc_prices: np.ndarray) -> SpreadAnalysisResult:
    """Run Level 2 & Level 5 cointegration, Engle-Granger ADF, half-life, and spread z-score."""
    ma = np.asarray(mstr_prices, dtype=float)
    mb = np.asarray(btc_prices, dtype=float)
    log_m = np.log(ma)
    log_b = np.log(mb)

    beta, intercept = qm.time_series.hedge_ratio(log_m, log_b)
    spr = qm.time_series.spread(ma, mb, beta=beta)

    m_rets = qm.time_series.log_returns(ma)
    b_rets = qm.time_series.log_returns(mb)
    corr = qm.statistics.correlation(m_rets, b_rets) if m_rets.size >= 3 else 0.0
    _, _, r2 = qm.statistics.ols_fit(b_rets, m_rets) if m_rets.size >= 3 else (0.0, 0.0, 0.0)

    adf = qm.time_series.adf_test(spr, lags=1) if spr.size >= 15 else {
        "stat": 0.0,
        "crit": {"5%": ENGLE_GRANGER_CRIT_5PCT},
        "stationary_5pct": False,
    }
    adf_stat = float(adf["stat"])
    # Apply proper Engle-Granger residual critical value (-3.45) and guard positive beta
    valid_beta = float(beta) > 0.25
    stationary_eg = bool(valid_beta and adf_stat < ENGLE_GRANGER_CRIT_5PCT)

    try:
        hl = qm.time_series.half_life_from_series(spr) if valid_beta else math.inf
    except ValueError:
        hl = math.inf

    spr_std = float(np.std(spr, ddof=1))
    latest_z = float((spr[-1] - np.mean(spr)) / spr_std) if spr_std > 1e-9 else 0.0

    return SpreadAnalysisResult(
        beta=float(beta),
        intercept=float(intercept),
        correlation=float(corr),
        r_squared=float(r2),
        adf_stat=adf_stat,
        adf_crit_5pct=ENGLE_GRANGER_CRIT_5PCT,
        stationary_5pct=stationary_eg,
        half_life_days=float(hl) if math.isfinite(hl) else 999.0,
        latest_zscore=latest_z,
        spread_series=spr,
    )


def compute_strategy_audit(
    equity_dkk: np.ndarray,
    daily_returns: np.ndarray,
    btc_dkk_returns: np.ndarray,
    initial_capital_dkk: float | None = None,
    executed_weights: np.ndarray | None = None,
    rf_annual: float = 0.03,
    confidence: float = 0.95,
    n_trials: int = 4,
    sr_std_trials: float = 0.04,
) -> dict:
    """Compute comprehensive Level 2, 4, 8, 10 metrics via qtmath with honest accounting."""
    eq = np.asarray(equity_dkk, dtype=float)
    r = np.asarray(daily_returns, dtype=float)
    n = r.size
    rf_daily = rf_annual / 252.0

    # Fix Day-0 hidden cost: anchor return & CAGR to true initial capital before Day-0 trade fees
    start_cap = float(initial_capital_dkk) if (initial_capital_dkk is not None and initial_capital_dkk > 0) else float(eq[0])
    total_return = float(eq[-1] / start_cap - 1.0)
    years = max(n / 252.0, 1.0 / 252.0)
    cagr = float((eq[-1] / start_cap) ** (1.0 / years) - 1.0) if eq[-1] > 0 else -1.0

    sd_daily = float(np.std(r, ddof=1)) if n >= 2 else 0.0
    mean_daily = float(np.mean(r)) if n >= 1 else 0.0
    ann_vol = qm.time_series.annualize_vol(sd_daily) if sd_daily > 0 else 0.0
    ann_mean = mean_daily * 252.0
    geo_growth_est = qm.optimization.volatility_drag_growth(ann_mean, ann_vol)

    # Conservative effective trial count for DSR (accounts for parameter tuning beyond the 4 headline strategies)
    n_trials_eff = max(int(n_trials), 20)

    r_skew = float(skew(r)) if n >= 10 and sd_daily > 1e-10 else 0.0
    r_kurt = float(kurtosis(r, fisher=False)) if n >= 10 and sd_daily > 1e-10 else 3.0

    if sd_daily > 1e-10 and n >= 2:
        sr_daily = qm.risk.sharpe_ratio(r, rf=rf_daily)
        sr_annual = qm.risk.annualize_sharpe(sr_daily, periods_per_year=252)
        t_stat = float(qm.statistics.sharpe_t_stat(sr_daily, n))
        p_val = float(qm.statistics.sharpe_p_value(sr_daily, n, two_sided=True))

        try:
            psr = float(qm.research.probabilistic_sharpe_ratio(sr_daily, 0.0, n, skew=r_skew, kurtosis=r_kurt))
            dsr = float(
                qm.research.deflated_sharpe_ratio(
                    sr_daily, n_trials=n_trials_eff, sr_std=sr_std_trials, n_obs=n, skew=r_skew, kurtosis=r_kurt
                )
            )
            sr0_daily = float(qm.research.expected_max_sharpe(n_trials_eff, sr_std_trials))
            sr0_annual = qm.risk.annualize_sharpe(sr0_daily, 252)
        except ValueError:
            psr = float(qm.research.probabilistic_sharpe_ratio(sr_daily, 0.0, n))
            dsr = float(qm.research.deflated_sharpe_ratio(sr_daily, n_trials=n_trials_eff, sr_std=sr_std_trials, n_obs=n))
            sr0_annual = qm.risk.annualize_sharpe(qm.research.expected_max_sharpe(n_trials_eff, sr_std_trials), 252)
    else:
        sr_daily = 0.0
        sr_annual = 0.0
        t_stat = 0.0
        p_val = 1.0
        psr = 0.5
        dsr = 0.0
        sr0_annual = 0.0

    # Prepend initial capital so Day-0 drawdown is captured accurately
    eq_with_start = np.concatenate([[start_cap], eq])
    mdd = qm.risk.max_drawdown(eq_with_start)

    # Parametric VaR/ES + Empirical fat-tail VaR/ES/worst day
    var_95_dkk = qm.risk.parametric_var(sd_daily, float(eq[-1]), confidence=confidence)
    es_95_dkk = qm.risk.parametric_es(sd_daily, float(eq[-1]), confidence=confidence)
    if n >= 20:
        q05 = float(np.quantile(r, 1.0 - confidence))
        q01 = float(np.quantile(r, 0.01))
        tail = r[r <= q05]
        emp_var_95_dkk = max(0.0, -q05 * float(eq[-1]))
        emp_es_95_dkk = max(0.0, -float(np.mean(tail)) * float(eq[-1])) if tail.size > 0 else emp_var_95_dkk
        emp_var_99_dkk = max(0.0, -q01 * float(eq[-1]))
        worst_day_pct = float(np.min(r) * 100.0)
    else:
        emp_var_95_dkk = var_95_dkk
        emp_es_95_dkk = es_95_dkk
        emp_var_99_dkk = var_95_dkk
        worst_day_pct = float(np.min(r) * 100.0) if n > 0 else 0.0

    false_win_prob = float(qm.statistics.prob_at_least_one_false_win(n_trials_eff, alpha=0.05))

    # Beta and alpha vs BTC in the SAME currency (DKK vs DKK)
    btc_r = np.asarray(btc_dkk_returns, dtype=float)
    if btc_r.size == n and n >= 5 and float(np.var(btc_r, ddof=1)) > 1e-12:
        beta_btc = qm.risk.beta(r, btc_r)
        btc_ann = float(np.mean(btc_r) * 252.0)
        alpha_btc = qm.risk.alpha(ann_mean, beta_btc, rf_annual, btc_ann)
    else:
        beta_btc = 0.0
        alpha_btc = 0.0

    # Win rate strictly on invested market days (never count 100% cash days as winners!)
    if executed_weights is not None and len(executed_weights) == n:
        invested_mask = np.asarray(executed_weights, dtype=float) > 0.01
        active_days = r[invested_mask]
    else:
        active_days = r[np.abs(r) > 1e-6]
    win_rate = float(np.mean(active_days > 0)) if active_days.size > 0 else 0.0

    return {
        "final_equity_dkk": round(float(eq[-1]), 2),
        "total_return_pct": round(total_return * 100.0, 2),
        "cagr_pct": round(cagr * 100.0, 2),
        "annual_vol_pct": round(ann_vol * 100.0, 2),
        "volatility_drag_growth_pct": round(geo_growth_est * 100.0, 2),
        "sharpe_annual": round(sr_annual, 3),
        "sharpe_daily": round(sr_daily, 5),
        "sharpe_t_stat": round(t_stat, 3),
        "sharpe_p_value": round(p_val, 4),
        "probabilistic_sharpe_pct": round(psr * 100.0, 1),
        "deflated_sharpe_pct": round(dsr * 100.0, 1),
        "dsr_trials_assumed": n_trials_eff,
        "expected_max_sharpe_null": round(sr0_annual, 3),
        "multiple_testing_false_win_pct": round(false_win_prob * 100.0, 1),
        "max_drawdown_pct": round(mdd * 100.0, 2),
        "daily_var_95_dkk": round(var_95_dkk, 2),
        "daily_es_95_dkk": round(es_95_dkk, 2),
        "empirical_var_95_dkk": round(emp_var_95_dkk, 2),
        "empirical_es_95_dkk": round(emp_es_95_dkk, 2),
        "empirical_var_99_dkk": round(emp_var_99_dkk, 2),
        "worst_day_pct": round(worst_day_pct, 2),
        "return_kurtosis": round(r_kurt, 2),
        "beta_vs_btc": round(beta_btc, 3),
        "alpha_vs_btc_pct": round(alpha_btc * 100.0, 2),
        "active_win_rate_pct": round(win_rate * 100.0, 1),
        "n_days": int(n),
        "formulas_used": {
            "sharpe_annual": "qtmath.risk.annualize_sharpe(qtmath.risk.sharpe_ratio(...))",
            "sharpe_t_stat": "qtmath.statistics.sharpe_t_stat",
            "sharpe_p_value": "qtmath.statistics.sharpe_p_value",
            "deflated_sharpe_pct": "qtmath.research.deflated_sharpe_ratio",
            "multiple_testing_false_win_pct": "qtmath.statistics.prob_at_least_one_false_win",
            "max_drawdown_pct": "qtmath.risk.max_drawdown",
            "daily_var_95_dkk": "qtmath.risk.parametric_var",
            "daily_es_95_dkk": "qtmath.risk.parametric_es",
            "volatility_drag_growth_pct": "qtmath.optimization.volatility_drag_growth",
            "beta_vs_btc": "qtmath.risk.beta",
            "alpha_vs_btc_pct": "qtmath.risk.alpha",
        },
    }
