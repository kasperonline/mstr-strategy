"""Unit, anti-look-ahead, broker-fee, and integration tests for MSTR Quant Bot."""

from __future__ import annotations

import json
import numpy as np
from fastapi.testclient import TestClient

from mstr_bot.backtest import run_backtest_suite
from mstr_bot.briefing import generate_daily_briefing
from mstr_bot.config import (
    BROKER_PROFILE_IDS,
    STRATEGY_IDS,
    BotConfig,
    calculate_broker_fee_dkk,
)
from mstr_bot.daily import build_daily_overview
from mstr_bot.data import generate_synthetic_market_data
from mstr_bot.paper import PaperTradingEngine
from mstr_bot.quant import (
    ENGLE_GRANGER_CRIT_5PCT,
    analyze_mstr_btc_spread,
    compute_strategy_audit,
    fit_and_filter_hmm,
    fit_garch11,
)
from mstr_bot.strategies import generate_all_strategy_weights, generate_latest_signal
from mstr_bot.web.app import create_app


def test_quant_wrappers_produce_finite_metrics_and_vol_sorted_hmm():
    df = generate_synthetic_market_data(n_days=320, seed=11)
    prices = df["mstr_close"].to_numpy()
    btc = df["pair_close"].to_numpy()
    log_rets = np.diff(np.log(prices))

    garch = fit_garch11(log_rets)
    assert garch.next_daily_vol > 0
    assert garch.next_annual_vol > 0
    assert garch.alpha + garch.beta < 1.0

    hmm = fit_and_filter_hmm(log_rets[:200], log_rets)
    assert hmm.filtered_probs.shape == (log_rets.size, 2)
    assert np.allclose(hmm.filtered_probs.sum(axis=1), 1.0)
    assert 0.0 <= hmm.bull_prob_latest <= 1.0
    # Calm/bull state must ALWAYS have lower or equal volatility than stress/bear state
    assert hmm.stds[hmm.bull_state_idx] <= hmm.stds[hmm.bear_state_idx]

    spr = analyze_mstr_btc_spread(prices[-120:], btc[-120:])
    assert spr.beta > 0.5
    assert spr.correlation > 0.3
    assert spr.adf_crit_5pct == ENGLE_GRANGER_CRIT_5PCT
    assert np.isfinite(spr.latest_zscore)


def test_danish_broker_fee_profiles_saxo_and_nordnet():
    # Saxo Bank DKK/ASK: 0.08% (min 1 USD) + 0.25% FX
    saxo_small = calculate_broker_fee_dkk(2_000.0, usddkk=6.90, broker_id="saxo_auto")
    assert saxo_small["min_commission_applied"] is True
    assert abs(saxo_small["commission_dkk"] - 6.90) < 1e-6
    assert abs(saxo_small["fx_fee_dkk"] - 5.0) < 1e-6

    # Saxo USD sub-account: 0% ongoing FX
    saxo_usd = calculate_broker_fee_dkk(2_000.0, usddkk=6.90, broker_id="saxo_usd")
    assert saxo_usd["fx_fee_dkk"] == 0.0
    assert abs(saxo_usd["commission_dkk"] - 6.90) < 1e-6

    # Nordnet DKK/ASK: 0.15% (min 25 DKK) + 0.25% FX
    nn_small = calculate_broker_fee_dkk(2_000.0, usddkk=6.90, broker_id="nordnet_auto")
    assert nn_small["min_commission_applied"] is True
    assert abs(nn_small["commission_dkk"] - 25.0) < 1e-6
    assert abs(nn_small["fx_fee_dkk"] - 5.0) < 1e-6

    # Nordnet large order exceeds 25 DKK min (25 / 0.0015 = 16,666.67 DKK)
    nn_large = calculate_broker_fee_dkk(30_000.0, usddkk=6.90, broker_id="nordnet_auto")
    assert nn_large["min_commission_applied"] is False
    assert abs(nn_large["commission_dkk"] - 45.0) < 1e-6
    assert abs(nn_large["fx_fee_dkk"] - 75.0) < 1e-6

    # Nordnet USD account: 25 DKK min, 0% ongoing FX
    nn_usd = calculate_broker_fee_dkk(5_000.0, usddkk=6.90, broker_id="nordnet_usd")
    assert nn_usd["fx_fee_dkk"] == 0.0
    assert abs(nn_usd["commission_dkk"] - 25.0) < 1e-6


def test_strategies_and_backtest_strictly_long_only_and_zero_lookahead():
    df = generate_synthetic_market_data(n_days=360, seed=7)
    cfg = BotConfig(initial_capital_dkk=10_000.0, broker_profile="saxo_auto")
    weights = generate_all_strategy_weights(df, cfg)

    for sid in STRATEGY_IDS:
        w = weights[sid]
        assert w.shape == (len(df),)
        assert np.all(np.isfinite(w))
        assert float(np.min(w)) >= 0.0, f"{sid} produced negative weight (shorting)"
        assert float(np.max(w)) <= 1.0, f"{sid} exceeded 100% weight (leverage)"

    # Causality check 1: modifying the final bar close MUST NOT change weights before the final bar
    df_perturbed = df.copy()
    df_perturbed.iloc[-1, df_perturbed.columns.get_loc("mstr_close")] *= 1.35
    df_perturbed.iloc[-1, df_perturbed.columns.get_loc("mstr_dkk")] *= 1.35
    w_perturbed = generate_all_strategy_weights(df_perturbed, cfg)

    for sid in STRATEGY_IDS:
        np.testing.assert_allclose(
            weights[sid][:-1],
            w_perturbed[sid][:-1],
            atol=1e-9,
            err_msg=f"Look-ahead bias detected in signal {sid}!",
        )

    # Causality check 2 (Anti-C2): perturbing Close on an eval bar k (AFTER Open[k])
    # MUST NOT change executed_w[k] in Next-Day Open backtest!
    bt_base = run_backtest_suite(df, config=cfg, include_broker_comparison=False)
    df_bar_shock = df.copy()
    shock_idx = 220  # Inside eval period
    df_bar_shock.iloc[shock_idx, df_bar_shock.columns.get_loc("mstr_close")] *= 0.50
    df_bar_shock.iloc[shock_idx, df_bar_shock.columns.get_loc("mstr_dkk")] *= 0.50
    bt_shock = run_backtest_suite(df_bar_shock, config=cfg, include_broker_comparison=False)

    # Eval bar index corresponding to shock_idx
    eval_dates = bt_base["strategies"]["ensemble"]["dates"]
    shock_date = df.index[shock_idx].strftime("%Y-%m-%d")
    k_shock = eval_dates.index(shock_date)
    for sid in STRATEGY_IDS:
        assert bt_base["strategies"][sid]["weights"][k_shock] == bt_shock["strategies"][sid]["weights"][k_shock], (
            f"Same-bar look-ahead detected in backtest for {sid} at bar {k_shock}!"
        )


def test_backtest_suite_outputs_broker_comparison_and_honest_audit():
    df = generate_synthetic_market_data(n_days=400, seed=21)
    cfg = BotConfig(initial_capital_dkk=10_000.0, broker_profile="nordnet_auto")
    suite = run_backtest_suite(df, config=cfg, include_broker_comparison=True)

    assert suite["execution_model"] == "next_day_open_zero_lookahead"
    assert suite["eval_days"] > 100
    assert suite["best_active_strategy"] in STRATEGY_IDS
    assert set(suite["broker_comparison"].keys()) == set(BROKER_PROFILE_IDS)

    # Verify strict JSON serializability (no NaN/Infinity)
    json.dumps(suite, allow_nan=False)

    for sid in STRATEGY_IDS:
        strat = suite["strategies"][sid]
        m = strat["metrics"]
        assert m["final_equity_dkk"] > 0
        assert 0.0 <= m["max_drawdown_pct"] <= 100.0
        assert m["daily_var_95_dkk"] >= 0.0
        assert m["daily_es_95_dkk"] >= m["daily_var_95_dkk"] - 1e-6
        assert m["dsr_trials_assumed"] >= 20
        assert strat["total_cost_dkk"] >= strat["total_commission_dkk"] + strat["total_fx_fee_dkk"] - 1e-6
        assert "qtmath.research.deflated_sharpe_ratio" in m["formulas_used"]["deflated_sharpe_pct"]

    # Nordnet auto costs should exceed Saxo USD costs for an active trading strategy with trades
    comp = suite["broker_comparison"]
    if comp["nordnet_auto"]["strategies"]["mstr_btc_spread"]["total_trades"] > 0:
        assert (
            comp["nordnet_auto"]["strategies"]["mstr_btc_spread"]["total_cost_dkk"]
            > comp["saxo_usd"]["strategies"]["mstr_btc_spread"]["total_cost_dkk"]
        )


def test_audit_day0_cost_and_cash_win_rate():
    # Equity starts at 10,000, pays 100 DKK Day-0 fee (9,900), then stays in cash (0% return)
    eq = np.array([9900.0, 9900.0, 9900.0, 9900.0, 9900.0])
    rets = np.array([-0.01, 0.0, 0.0, 0.0, 0.0])
    w = np.array([0.0, 0.0, 0.0, 0.0, 0.0])
    m = compute_strategy_audit(eq, rets, np.zeros(5), initial_capital_dkk=10_000.0, executed_weights=w)
    # Day-0 fee MUST show as -1.0% total return, not 0.0%
    assert abs(m["total_return_pct"] - (-1.0)) < 1e-6
    # 100% cash days MUST NOT count as winning days
    assert m["active_win_rate_pct"] == 0.0


def test_paper_trading_engine_10k_dkk_lifecycle_and_brokers(tmp_path):
    df = generate_synthetic_market_data(n_days=320, seed=5)
    db_file = tmp_path / "paper.db"
    engine = PaperTradingEngine(db_path=db_file)

    st0 = engine.get_status(market_df=df)
    assert st0["initial_capital_dkk"] == 10_000.0
    assert st0["cash_dkk"] == 10_000.0
    assert st0["shares"] == 0.0
    assert st0["broker_profile"] == "saxo_auto"
    assert st0["long_only"] is True

    # Switch to Nordnet DKK/ASK and force a buy via buy_and_hold
    engine.update_config(broker_profile="nordnet_auto", market_df=df)
    res1 = engine.run_rebalance(market_df=df, override_strategy="buy_and_hold")
    assert res1["trade_executed"] is not None
    assert res1["trade_executed"]["side"] == "buy"
    assert res1["trade_executed"]["commission_dkk"] >= 25.0  # Nordnet 25 DKK min kurtage
    assert res1["trade_executed"]["fx_fee_dkk"] > 0.0  # 0.25% auto FX
    st1 = res1["status"]
    assert st1["shares"] > 0.0
    assert st1["cash_dkk"] >= 0.0  # Strictly no margin
    assert st1["total_commission_dkk"] >= 25.0
    assert st1["total_fx_fee_dkk"] > 0.0

    # Reset back to 10.000 DKK with Saxo
    st_reset = engine.reset(capital_dkk=10_000.0, strategy="ensemble", broker_profile="saxo_auto", market_df=df)
    assert st_reset["cash_dkk"] == 10_000.0
    assert st_reset["shares"] == 0.0
    assert st_reset["broker_profile"] == "saxo_auto"
    assert st_reset["trades"] == []


def test_fastapi_endpoints_security_headers_and_validation(tmp_path):
    df = generate_synthetic_market_data(n_days=340, seed=99)
    engine = PaperTradingEngine(db_path=tmp_path / "api_paper.db")
    app = create_app(engine=engine, market_df_override=df)
    client = TestClient(app)

    r_html = client.get("/")
    assert r_html.status_code == 200
    assert r_html.headers.get("x-content-type-options") == "nosniff"
    assert r_html.headers.get("x-frame-options") == "DENY"
    assert "MSTR Quant" in r_html.text

    # Reject unknown broker profile
    r_bad_broker = client.get("/api/backtest?broker_profile=evil_broker")
    assert r_bad_broker.status_code == 400

    # Reject invalid capital (> 100M)
    r_bad_cap = client.get("/api/backtest?capital_dkk=1e12")
    assert r_bad_cap.status_code == 422

    r_sig = client.get("/api/signal?strategy=ensemble&broker_profile=saxo_auto")
    assert r_sig.status_code == 200
    assert 0.0 <= r_sig.json()["target_weight"] <= 1.0

    r_bt = client.get("/api/backtest?period=3y&capital_dkk=10000&broker_profile=nordnet_auto")
    assert r_bt.status_code == 200
    bt = r_bt.json()
    assert bt["broker_profile"] == "nordnet_auto"
    assert set(bt["strategies"].keys()) == set(STRATEGY_IDS)

    r_reb = client.post("/api/paper/rebalance", json={"strategy": "buy_and_hold", "broker_profile": "saxo_auto"})
    assert r_reb.status_code == 200
    assert r_reb.json()["status"]["shares"] > 0

    r_rst = client.post("/api/paper/reset", json={"capital_dkk": 10000, "strategy": "ensemble", "broker_profile": "saxo_auto"})
    assert r_rst.status_code == 200
    assert r_rst.json()["cash_dkk"] == 10_000.0


def test_latest_signal_snapshot_fields():
    df = generate_synthetic_market_data(n_days=300, seed=3)
    sig = generate_latest_signal(df, strategy="ensemble", fetch_iv=False)
    d = sig.to_dict()
    assert 0.0 <= d["target_weight"] <= 1.0
    assert d["garch_annual_vol_pct"] > 0.0
    assert d["vix_close"] > 0.0
    assert d["macro_label"]
    assert d["rationale"]


def test_daily_overview_returns_all_four_strategy_cards_and_fees(tmp_path):
    df = generate_synthetic_market_data(n_days=320, seed=13)
    engine = PaperTradingEngine(db_path=tmp_path / "daily.db")
    payload = build_daily_overview(engine=engine, market_df=df, fetch_iv=False, broker_profile="nordnet_auto")

    json.dumps(payload, allow_nan=False)
    assert len(payload["strategies"]) == 4
    assert payload["broker"]["id"] == "nordnet_auto"
    assert set(payload["broker_comparison"].keys()) == set(BROKER_PROFILE_IDS)
    assert payload["paper"]["equity_dkk"] == 10_000.0
    assert payload["quant"]["vix_close"] > 0.0
    assert payload["quant"]["iv_available"] is False
    assert payload["quant"]["atm_iv_pct"] is None
    for card in payload["strategies"]:
        assert card["signal"] in {"BUY", "HOLD", "REDUCE", "SELL", "CASH"}
        assert 0.0 <= card["target_weight_pct"] <= 100.0
        assert card["est_total_fee_dkk"] >= 0.0
        assert card["backtest_total_cost_dkk"] >= 0.0
        assert card["guide_action_da"]

    briefing = generate_daily_briefing(payload, api_key="")
    assert briefing["source"] == "qtmath"
    assert "-1.0%" not in briefing["text"]
    assert briefing["text"]
