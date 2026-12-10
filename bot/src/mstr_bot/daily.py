"""Fast single-pass daily recommendation payload for desktop, web, and GitHub Pages."""

from __future__ import annotations

import math

from pathlib import Path
import os

import numpy as np
import pandas as pd
import qtmath as qm

from .backtest import run_backtest_suite
from .briefing import _fallback_briefing, generate_daily_briefing
from .config import (
    BROKER_PROFILES,
    STRATEGY_LABELS,
    BotConfig,
    calculate_broker_fee_dkk,
)
from .data import fetch_mstr_options_iv, load_market_data
from .paper import PaperTradingEngine
from .quant import analyze_mstr_btc_spread, fit_and_filter_hmm, fit_garch11
from .strategies import classify_macro_labels, generate_all_strategy_weights

ORDERED_STRATEGIES = (
    "ensemble",
    "regime_garch_kelly",
    "mstr_btc_spread",
    "buy_and_hold",
)

SHORT_NAMES = {
    "ensemble": "Quant-Ensemble",
    "regime_garch_kelly": "Regime + GARCH Kelly",
    "mstr_btc_spread": "MSTR/BTC Spread",
    "buy_and_hold": "MSTR Buy & Hold",
}


def _classify_signal(target_w: float, prev_w: float) -> tuple[str, str, str]:
    """Return (signal_code, label_da, label_en) for clear daily buy/sell cards."""
    if target_w >= 0.60:
        if prev_w < target_w - 0.10:
            return "BUY", "KØB MSTR", "BUY MSTR"
        return "BUY", "KØB / HØJ MSTR", "BUY / HIGH MSTR"
    if target_w >= 0.15:
        if prev_w > target_w + 0.12:
            return "REDUCE", "REDUCER MSTR", "REDUCE MSTR"
        if prev_w < target_w - 0.12:
            return "BUY", "ØG MSTR", "ADD MSTR"
        return "HOLD", "HOLD DELVIS", "HOLD PARTIAL"
    if prev_w >= 0.15:
        return "SELL", "SÆLG TIL KONTANTER", "SELL TO CASH"
    return "CASH", "KONTANTER (AFVENT)", "STAY IN CASH"


def _fmt_kr(val: float) -> str:
    return f"{round(val):,} kr.".replace(",", ".")


def _build_strategy_guide(
    sid: str,
    target_w: float,
    mstr_dkk_alloc: float,
    cash_dkk_alloc: float,
    mstr_price_dkk: float,
    usddkk: float,
    regime_da: str,
    regime_en: str,
    bull_p: float,
    garch_ann_pct: float,
    frac_k_pct: float,
    z: float,
    corr: float,
    half_life_days: float,
    cfg: BotConfig,
) -> dict[str, str]:
    """Generate clear 3-step plain-language instructions including estimated Danish broker fees."""
    raw_shares = (mstr_dkk_alloc / mstr_price_dkk) if mstr_price_dkk > 0 else 0.0
    est_shares = raw_shares if cfg.fractional_shares else float(math.floor(raw_shares))
    fee = calculate_broker_fee_dkk(mstr_dkk_alloc, usddkk, cfg.broker_profile) if mstr_dkk_alloc > 0 else {
        "commission_dkk": 0.0,
        "fx_fee_dkk": 0.0,
        "total_broker_fee_dkk": 0.0,
    }
    fee_note_da = (
        f" (est. {cfg.broker.name_da}: kurtage {fee['commission_dkk']:.0f} kr. + FX {fee['fx_fee_dkk']:.0f} kr.)"
        if mstr_dkk_alloc > 0
        else ""
    )
    fee_note_en = (
        f" (est. {cfg.broker.name_en}: comm {fee['commission_dkk']:.0f} DKK + FX {fee['fx_fee_dkk']:.0f} DKK)"
        if mstr_dkk_alloc > 0
        else ""
    )
    shares_txt_da = f"{est_shares:.0f} stk." if not cfg.fractional_shares else f"ca. {est_shares:.2f} stk."
    shares_txt_en = f"{est_shares:.0f} shares" if not cfg.fractional_shares else f"~{est_shares:.2f} shares"

    if target_w < 0.05:
        step_da = f"Bliv 100% i kontanter ({_fmt_kr(cash_dkk_alloc)}). Køb ikke MSTR i dag (0 kr. i kurtage/FX)."
        step_en = f"Stay 100% in cash ({_fmt_kr(cash_dkk_alloc)}). Do not buy MSTR today (0 DKK fees)."
    elif target_w >= 0.95:
        step_da = f"Vær fuldt investeret i MSTR for {_fmt_kr(mstr_dkk_alloc)} ({shares_txt_da}){fee_note_da}."
        step_en = f"Stay fully invested in MSTR for {_fmt_kr(mstr_dkk_alloc)} ({shares_txt_en}){fee_note_en}."
    else:
        step_da = (
            f"Fordel kontoen med {target_w * 100:.0f}% i MSTR ({_fmt_kr(mstr_dkk_alloc)}, {shares_txt_da}) "
            f"og {(1 - target_w) * 100:.0f}% kontant ({_fmt_kr(cash_dkk_alloc)}){fee_note_da}."
        )
        step_en = (
            f"Split account: {target_w * 100:.0f}% in MSTR ({_fmt_kr(mstr_dkk_alloc)}, {shares_txt_en}) "
            f"and {(1 - target_w) * 100:.0f}% cash ({_fmt_kr(cash_dkk_alloc)}){fee_note_en}."
        )

    if sid == "regime_garch_kelly":
        why_da = (
            f"HMM vurderer '{regime_da}' ({bull_p:.0f}% lav-vol), GARCH-volatilitet er {garch_ann_pct:.0f}% årligt "
            f"(mål {cfg.target_annual_vol * 100:.0f}%) og 0,25x Kelly er {frac_k_pct:.0f}%."
        )
        why_en = (
            f"HMM reads '{regime_en}' ({bull_p:.0f}% low-vol), GARCH volatility is {garch_ann_pct:.0f}%/yr "
            f"(target {cfg.target_annual_vol * 100:.0f}%) and 0.25x Kelly is {frac_k_pct:.0f}%."
        )
        watch_da = "Skifter mod køb når MSTR bryder over 20/60-dages trend og volatiliteten aftager i lav-vol regime."
        watch_en = "Turns toward buy when MSTR clears its 20/60-day trend and volatility cools into a calm regime."
    elif sid == "mstr_btc_spread":
        why_da = (
            f"120-dages MSTR/BTC-spread har z-score {z:+.2f} (korrelation {corr:.2f}, half-life {half_life_days:.1f} dage). "
            + ("MSTR er lige nu dyr ift. BTC." if z >= cfg.spread_exit_z else (
                "MSTR handler lige nu med rabat ift. BTC." if z <= cfg.spread_entry_z else "Spreadet ligger i neutralzonen."
            ))
        )
        why_en = (
            f"120-day MSTR vs. Bitcoin spread z-score is {z:+.2f} (correlation {corr:.2f}, half-life {half_life_days:.1f}d). "
            + ("MSTR is currently expensive vs. BTC." if z >= cfg.spread_exit_z else (
                "MSTR currently trades at a discount vs. BTC." if z <= cfg.spread_entry_z else "Spread is in the neutral zone."
            ))
        )
        watch_da = f"Købssignal under z = {cfg.spread_entry_z:.2f} (MSTR billig ift. BTC); exit til kontanter over z = +{cfg.spread_exit_z:.2f} (maks 40% hvis BTC er under SMA50)."
        watch_en = f"Buy signal below z = {cfg.spread_entry_z:.2f} (MSTR cheap vs. BTC); exit to cash above z = +{cfg.spread_exit_z:.2f} (capped at 40% if BTC < SMA50)."
    elif sid == "ensemble":
        why_da = (
            f"Vægter Regime+GARCH og MSTR/BTC Spread sammen via eksponerings-justeret Ledoit-Wolf shrinkage "
            f"(vol {garch_ann_pct:.0f}%, spread z = {z:+.2f})."
        )
        why_en = (
            f"Combines Regime+GARCH and MSTR/BTC Spread via exposure-adjusted Ledoit-Wolf shrinkage "
            f"(vol {garch_ann_pct:.0f}%, spread z = {z:+.2f})."
        )
        watch_da = "Øger automatisk MSTR-vægten ved næste Nasdaq-åbning når mindst én understrategi giver stærkt signal."
        watch_en = "Scales into MSTR at next Nasdaq open once either underlying strategy fires a strong long signal."
    else:
        why_da = "Ren passiv Buy & Hold-reference (kun 1 købsgebyr) uden stop-loss eller volatilitetsstyring."
        why_en = "Passive Buy & Hold reference (only 1 entry fee) with no stop-loss or volatility sizing."
        watch_da = "Skifter aldrig vægt – bruges til at måle om de aktive strategier beskytter kapitalen bedre efter gebyrer."
        watch_en = "Never changes weight - benchmarks whether active strategies protect capital better after fees."

    return {
        "guide_action_da": step_da,
        "guide_action_en": step_en,
        "guide_why_da": why_da,
        "guide_why_en": why_en,
        "guide_watch_da": watch_da,
        "guide_watch_en": watch_en,
    }


def build_daily_overview(
    period: str = "5y",
    refresh: bool = False,
    engine: PaperTradingEngine | None = None,
    market_df: pd.DataFrame | None = None,
    fetch_iv: bool | None = None,
    broker_profile: str | None = None,
    precomputed_weights: dict | None = None,
    precomputed_suite: dict | None = None,
) -> dict:
    """Compute daily buy/sell recommendations for all 4 strategies in a single pass."""
    paper = engine or PaperTradingEngine()
    status = paper.get_status(market_df=market_df)
    chosen_broker = broker_profile or str(status.get("broker_profile") or "saxo_auto")
    cfg = BotConfig(
        initial_capital_dkk=float(status["initial_capital_dkk"]),
        broker_profile=chosen_broker,
        fractional_shares=bool(status["fractional_shares"]),
        use_kill_switch=bool(status["use_kill_switch"]),
        max_drawdown_limit=float(status["max_drawdown_limit"]),
    )

    df = market_df if market_df is not None else load_market_data(period=period, config=cfg, force_refresh=refresh)
    status = paper.get_status(market_df=df)

    # Compute strategy weights ONCE (eliminates 3x redundant calculation!)
    all_w = precomputed_weights if precomputed_weights is not None else generate_all_strategy_weights(df, cfg)
    suite = (
        precomputed_suite
        if precomputed_suite is not None
        else run_backtest_suite(df, config=cfg, precomputed_weights=all_w, include_broker_comparison=True)
    )

    prices = df["mstr_close"].to_numpy(dtype=float)
    btc_prices = df["pair_close"].to_numpy(dtype=float)
    log_rets = qm.time_series.log_returns(prices)

    # Use matching walk-forward diagnostics from the model that actually drove target_weight
    diag = all_w.get("_last_diag") or {}
    if diag:
        garch_ann_vol = float(diag["garch_ann_vol"])
        garch_daily_vol = float(diag["garch_daily_vol"])
        bull_p = float(diag["bull_prob"]) * 100.0
        bear_p = float(diag["bear_prob"]) * 100.0
        frac_k = float(diag["kelly_frac"])
    else:
        garch = fit_garch11(log_rets)
        hmm = fit_and_filter_hmm(log_rets, log_rets)
        garch_ann_vol = garch.next_annual_vol
        garch_daily_vol = garch.next_daily_vol
        bull_p = hmm.bull_prob_latest * 100.0
        bear_p = hmm.bear_prob_latest * 100.0
        eff_vol = max(garch_ann_vol, 0.15)
        mu_arith = float(np.mean(log_rets[-min(60, len(log_rets)) :]) * 252.0) * 0.50 + 0.5 * (eff_vol ** 2)
        raw_k = qm.risk.kelly_continuous(mu_arith, cfg.risk_free_annual, eff_vol)
        frac_k = float(np.clip(raw_k * cfg.kelly_fraction_scale, 0.0, 1.0))

    spr = all_w.get("_last_spread")
    if spr is None:
        win = min(cfg.spread_window, len(df))
        spr = analyze_mstr_btc_spread(prices[-win:], btc_prices[-win:])

    if bull_p >= 55.0:
        regime_da = "Roligt / Lav-vol"
        regime_en = "Calm / Low-vol"
    elif bear_p >= 55.0:
        regime_da = "Stress / Høj-vol"
        regime_en = "Stress / High-vol"
    else:
        regime_da = "Overgang"
        regime_en = "Transition"

    equity_dkk = float(status["equity_dkk"])
    last = df.iloc[-1]
    dt = pd.Timestamp(df.index[-1]).strftime("%Y-%m-%d")
    mstr_price_dkk = float(last["mstr_dkk"])
    usddkk = float(last["usddkk"])

    vix_now = float(last.get("vix_close", 20.0))
    qqq_series = df["qqq_close"] if "qqq_close" in df.columns else pd.Series([np.nan] * len(df), index=df.index)
    qqq_sma50_val = float(qqq_series.rolling(50, min_periods=15).mean().iloc[-1])
    qqq_now = float(qqq_series.iloc[-1]) if np.isfinite(qqq_series.iloc[-1]) else 0.0
    qqq_bull = bool(qqq_now >= qqq_sma50_val) if (qqq_now > 0 and np.isfinite(qqq_sma50_val)) else True
    btc_gap_now = float(last.get("btc_gap_pct", 0.0))

    macro_da, macro_en = classify_macro_labels(vix_now, qqq_bull, cfg)

    should_fetch_iv = (market_df is None) if fetch_iv is None else fetch_iv
    iv_info = (
        fetch_mstr_options_iv(float(last["mstr_close"]), rf_annual=cfg.risk_free_annual, force_refresh=refresh)
        if should_fetch_iv
        else {"available": False}
    )
    iv_available = bool(iv_info.get("available"))
    atm_iv_pct = float(iv_info["atm_iv_pct"]) if iv_available and iv_info.get("atm_iv_pct") is not None else None
    iv_expiry = str(iv_info.get("expiry") or "") if iv_available else ""
    iv_vrp_pct = round(atm_iv_pct - garch_ann_vol * 100.0, 1) if atm_iv_pct is not None else None

    cards = []
    for sid in ORDERED_STRATEGIES:
        w_series = all_w[sid]
        target_w = float(w_series[-1])
        prev_w = float(w_series[-2]) if len(w_series) >= 2 else target_w
        code, action_da, action_en = _classify_signal(target_w, prev_w)

        mstr_dkk_alloc = round(equity_dkk * target_w, 2)
        cash_dkk_alloc = round(equity_dkk - mstr_dkk_alloc, 2)
        bt_row = suite["strategies"][sid]
        bt_m = bt_row["metrics"]

        est_entry_fee = calculate_broker_fee_dkk(mstr_dkk_alloc, usddkk, cfg.broker_profile)

        guide = _build_strategy_guide(
            sid=sid,
            target_w=target_w,
            mstr_dkk_alloc=mstr_dkk_alloc,
            cash_dkk_alloc=cash_dkk_alloc,
            mstr_price_dkk=mstr_price_dkk,
            usddkk=usddkk,
            regime_da=regime_da,
            regime_en=regime_en,
            bull_p=bull_p,
            garch_ann_pct=garch_ann_vol * 100.0,
            frac_k_pct=frac_k * 100.0,
            z=spr.latest_zscore,
            corr=spr.correlation,
            half_life_days=spr.half_life_days,
            cfg=cfg,
        )

        if sid == "regime_garch_kelly":
            reason_da = f"HMM {regime_da} ({bull_p:.0f}% lav-vol), GARCH vol {garch_ann_vol * 100:.0f}% og Kelly {frac_k * 100:.0f}%."
            reason_en = f"HMM {regime_en} ({bull_p:.0f}% low-vol), GARCH vol {garch_ann_vol * 100:.0f}% and Kelly {frac_k * 100:.0f}%."
        elif sid == "mstr_btc_spread":
            if spr.latest_zscore >= cfg.spread_exit_z:
                reason_da = f"MSTR-præmien over BTC er høj (z = {spr.latest_zscore:+.2f}) – afvent i kontanter."
                reason_en = f"MSTR premium over BTC is stretched (z = {spr.latest_zscore:+.2f}) - stay in cash."
            elif spr.latest_zscore <= cfg.spread_entry_z:
                reason_da = f"MSTR er billig ift. BTC (z = {spr.latest_zscore:+.2f}) – købssignal."
                reason_en = f"MSTR trades at a discount vs BTC (z = {spr.latest_zscore:+.2f}) - buy signal."
            else:
                reason_da = f"120d spread z = {spr.latest_zscore:+.2f}, korrelation {spr.correlation:.2f}, half-life {spr.half_life_days:.1f}d."
                reason_en = f"120d spread z = {spr.latest_zscore:+.2f}, correlation {spr.correlation:.2f}, half-life {spr.half_life_days:.1f}d."
        elif sid == "ensemble":
            reason_da = f"Samler Regime+GARCH og Spread via Ledoit-Wolf (vol {garch_ann_vol * 100:.0f}%, z = {spr.latest_zscore:+.2f})."
            reason_en = f"Blends Regime+GARCH and Spread via Ledoit-Wolf (vol {garch_ann_vol * 100:.0f}%, z = {spr.latest_zscore:+.2f})."
        else:
            reason_da = "Altid 100% investeret i MSTR som reference-benchmark (1 handel)."
            reason_en = "Always 100% invested in MSTR as a reference benchmark (1 trade)."

        cards.append(
            {
                "id": sid,
                "name": SHORT_NAMES[sid],
                "full_name": STRATEGY_LABELS[sid],
                "signal": code,
                "action_da": action_da,
                "action_en": action_en,
                "target_weight_pct": round(target_w * 100.0, 1),
                "prev_weight_pct": round(prev_w * 100.0, 1),
                "target_mstr_dkk": mstr_dkk_alloc,
                "target_cash_dkk": cash_dkk_alloc,
                "est_commission_dkk": round(float(est_entry_fee["commission_dkk"]), 2),
                "est_fx_fee_dkk": round(float(est_entry_fee["fx_fee_dkk"]), 2),
                "est_total_fee_dkk": round(float(est_entry_fee["total_broker_fee_dkk"]), 2),
                "reason_da": reason_da,
                "reason_en": reason_en,
                **guide,
                "backtest_final_dkk": bt_m["final_equity_dkk"],
                "backtest_return_pct": bt_m["total_return_pct"],
                "backtest_sharpe": bt_m["sharpe_annual"],
                "backtest_max_dd_pct": bt_m["max_drawdown_pct"],
                "backtest_dsr_pct": bt_m["deflated_sharpe_pct"],
                "backtest_var_95_dkk": bt_m["daily_var_95_dkk"],
                "backtest_emp_var_99_dkk": bt_m["empirical_var_99_dkk"],
                "backtest_trades": bt_row["total_trades"],
                "backtest_total_cost_dkk": bt_row["total_cost_dkk"],
                "backtest_commission_dkk": bt_row["total_commission_dkk"],
                "backtest_fx_fee_dkk": bt_row["total_fx_fee_dkk"],
            }
        )

    data_warnings = [str(w) for w in df.attrs.get("data_warnings", [])]
    degraded = bool(df.attrs.get("degraded", False))

    payload = {
        "market": {
            "date": dt,
            "period": period,
            "execution_model": "next_day_open_zero_lookahead",
            "mstr_usd": round(float(last["mstr_close"]), 2),
            "mstr_dkk": round(mstr_price_dkk, 2),
            "btc_usd": round(float(last["pair_close"]), 2),
            "usddkk": round(usddkk, 4),
            "vix_close": round(vix_now, 1),
            "qqq_close": round(qqq_now, 2),
            "qqq_bull": qqq_bull,
            "btc_gap_pct": round(btc_gap_now, 2),
            "eval_start_date": suite["eval_start_date"],
            "eval_days": suite["eval_days"],
            "degraded": degraded,
            "data_warnings": data_warnings,
        },
        "broker": cfg.broker.to_dict(),
        "broker_profiles": {k: v.to_dict() for k, v in BROKER_PROFILES.items()},
        "broker_comparison": suite.get("broker_comparison", {}),
        "quant": {
            "regime_da": regime_da,
            "regime_en": regime_en,
            "bull_prob_pct": round(bull_p, 1),
            "garch_ann_vol_pct": round(garch_ann_vol * 100.0, 1),
            "garch_daily_vol_pct": round(garch_daily_vol * 100.0, 2),
            "spread_zscore": round(spr.latest_zscore, 2),
            "spread_corr": round(spr.correlation, 2),
            "spread_adf": round(spr.adf_stat, 2),
            "spread_adf_crit": round(spr.adf_crit_5pct, 2),
            "spread_stationary": bool(spr.stationary_5pct),
            "half_life_days": round(spr.half_life_days, 1),
            "kelly_pct": round(frac_k * 100.0, 1),
            "vix_close": round(vix_now, 1),
            "macro_da": macro_da,
            "macro_en": macro_en,
            "qqq_bull": qqq_bull,
            "btc_gap_pct": round(btc_gap_now, 2),
            "iv_available": iv_available,
            "atm_iv_pct": atm_iv_pct,
            "iv_vrp_pct": iv_vrp_pct,
            "iv_expiry": iv_expiry,
        },
        "paper": {
            "initial_capital_dkk": status["initial_capital_dkk"],
            "equity_dkk": status["equity_dkk"],
            "cash_dkk": status["cash_dkk"],
            "shares": status["shares"],
            "position_value_dkk": status["position_value_dkk"],
            "pnl_dkk": status["pnl_dkk"],
            "pnl_pct": status["pnl_pct"],
            "current_weight_pct": status["current_weight_pct"],
            "active_strategy": status["active_strategy"],
            "broker_profile": cfg.broker_profile,
            "total_commission_dkk": status["total_commission_dkk"],
            "total_fx_fee_dkk": status["total_fx_fee_dkk"],
            "total_cost_dkk": status["total_cost_dkk"],
            "daily_var_95_dkk": status["daily_var_95_dkk"],
            "daily_es_95_dkk": status["daily_es_95_dkk"],
            "drawdown_pct": status["drawdown_pct"],
            "kill_switch_active": status["kill_switch_active"],
            "trade_count": status["trade_count"],
        },
        "strategies": cards,
    }
    if market_df is None:
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not key:
            key_file = Path.home() / ".config" / "mstrbot" / "gemini_key"
            if key_file.exists():
                try:
                    key = key_file.read_text(encoding="utf-8").strip()
                except OSError:
                    key = ""
        payload["briefing"] = generate_daily_briefing(payload, api_key=key, timeout=25) if key else _fallback_briefing(payload)
    else:
        payload["briefing"] = _fallback_briefing(payload)
    return payload
