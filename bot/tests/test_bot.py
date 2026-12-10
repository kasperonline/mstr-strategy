"""Unit and integration tests for MSTR Quant Bot."""

from __future__ import annotations

import numpy as np
from fastapi.testclient import TestClient

from mstr_bot.backtest import run_backtest_suite
from mstr_bot.briefing import generate_daily_briefing
from mstr_bot.config import STRATEGY_IDS, BotConfig
from mstr_bot.daily import build_daily_overview
from mstr_bot.data import generate_synthetic_market_data
from mstr_bot.paper import PaperTradingEngine
from mstr_bot.quant import analyze_mstr_btc_spread, fit_and_filter_hmm, fit_garch11
from mstr_bot.strategies import generate_all_strategy_weights, generate_latest_signal
from mstr_bot.web.app import create_app


def test_quant_wrappers_produce_finite_metrics():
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

    spr = analyze_mstr_btc_spread(prices[-80:], btc[-80:])
    assert spr.beta > 0.5
    assert spr.correlation > 0.3
    assert np.isfinite(spr.latest_zscore)


def test_strategies_strictly_long_only_and_causal():
    df = generate_synthetic_market_data(n_days=360, seed=7)
    cfg = BotConfig(initial_capital_dkk=10_000.0)
    weights = generate_all_strategy_weights(df, cfg)

    for sid in STRATEGY_IDS:
        w = weights[sid]
        assert w.shape == (len(df),)
        assert np.all(np.isfinite(w))
        assert float(np.min(w)) >= 0.0, f"{sid} produced negative weight (shorting)"
        assert float(np.max(w)) <= 1.0, f"{sid} exceeded 100% weight (leverage)"

    # Causality check: modifying the final bar MUST NOT change weights before the final bar
    df_perturbed = df.copy()
    df_perturbed.iloc[-1, df_perturbed.columns.get_loc("mstr_close")] *= 1.35
    df_perturbed.iloc[-1, df_perturbed.columns.get_loc("mstr_dkk")] *= 1.35
    w_perturbed = generate_all_strategy_weights(df_perturbed, cfg)

    for sid in STRATEGY_IDS:
        np.testing.assert_allclose(
            weights[sid][:-1],
            w_perturbed[sid][:-1],
            atol=1e-9,
            err_msg=f"Look-ahead bias detected in {sid}!",
        )


def test_backtest_suite_outputs_all_strategies_and_qtmath_audit():
    df = generate_synthetic_market_data(n_days=400, seed=21)
    cfg = BotConfig(initial_capital_dkk=10_000.0)
    suite = run_backtest_suite(df, config=cfg)

    assert suite["eval_days"] > 100
    assert suite["best_active_strategy"] in STRATEGY_IDS
    for sid in STRATEGY_IDS:
        strat = suite["strategies"][sid]
        m = strat["metrics"]
        assert m["final_equity_dkk"] > 0
        assert 0.0 <= m["max_drawdown_pct"] <= 100.0
        assert m["daily_var_95_dkk"] >= 0.0
        assert m["daily_es_95_dkk"] >= m["daily_var_95_dkk"] - 1e-6
        assert "qtmath.research.deflated_sharpe_ratio" in m["formulas_used"]["deflated_sharpe_pct"]


def test_paper_trading_engine_10k_dkk_lifecycle(tmp_path):
    df = generate_synthetic_market_data(n_days=320, seed=5)
    db_file = tmp_path / "paper.db"
    engine = PaperTradingEngine(db_path=db_file)

    st0 = engine.get_status(market_df=df)
    assert st0["initial_capital_dkk"] == 10_000.0
    assert st0["cash_dkk"] == 10_000.0
    assert st0["shares"] == 0.0
    assert st0["long_only"] is True

    # Force a buy via buy_and_hold, then switch to ensemble and rebalance
    res1 = engine.run_rebalance(market_df=df, override_strategy="buy_and_hold")
    assert res1["trade_executed"] is not None
    assert res1["trade_executed"]["side"] == "buy"
    st1 = res1["status"]
    assert st1["shares"] > 0.0
    assert st1["cash_dkk"] >= 0.0  # No margin/borrowing
    assert st1["equity_dkk"] <= 10_000.0  # Paid realistic execution costs

    # Reset back to 10.000 DKK
    st_reset = engine.reset(capital_dkk=10_000.0, strategy="ensemble")
    assert st_reset["cash_dkk"] == 10_000.0
    assert st_reset["shares"] == 0.0
    assert st_reset["trades"] == []


def test_fastapi_endpoints_and_dashboard(tmp_path):
    df = generate_synthetic_market_data(n_days=340, seed=99)
    engine = PaperTradingEngine(db_path=tmp_path / "api_paper.db")
    app = create_app(engine=engine, market_df_override=df)
    client = TestClient(app)

    r_html = client.get("/")
    assert r_html.status_code == 200
    assert "MSTR Quant" in r_html.text

    r_sig = client.get("/api/signal?strategy=ensemble")
    assert r_sig.status_code == 200
    sig = r_sig.json()
    assert 0.0 <= sig["target_weight"] <= 1.0

    r_bt = client.get("/api/backtest?period=3y&capital_dkk=10000")
    assert r_bt.status_code == 200
    bt = r_bt.json()
    assert set(bt["strategies"].keys()) == set(STRATEGY_IDS)

    r_reb = client.post("/api/paper/rebalance", json={"strategy": "buy_and_hold"})
    assert r_reb.status_code == 200
    assert r_reb.json()["status"]["shares"] > 0

    r_rst = client.post("/api/paper/reset", json={"capital_dkk": 10000, "strategy": "ensemble"})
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


def test_daily_overview_returns_all_four_strategy_cards(tmp_path):
    df = generate_synthetic_market_data(n_days=320, seed=13)
    engine = PaperTradingEngine(db_path=tmp_path / "daily.db")
    payload = build_daily_overview(engine=engine, market_df=df, fetch_iv=False)
    assert len(payload["strategies"]) == 4
    assert payload["paper"]["equity_dkk"] == 10_000.0
    assert payload["quant"]["vix_close"] > 0.0
    assert payload["quant"]["macro_da"]
    for card in payload["strategies"]:
        assert card["signal"] in {"BUY", "HOLD", "REDUCE", "SELL", "CASH"}
        assert 0.0 <= card["target_weight_pct"] <= 100.0
        assert card["target_mstr_dkk"] >= 0.0
        assert card["target_cash_dkk"] >= 0.0
        assert card["guide_action_da"]

    briefing = generate_daily_briefing(payload, api_key="")
    assert briefing["source"] == "qtmath"
    assert briefing["text"]


