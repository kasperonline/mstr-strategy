"""Command-line interface for MSTR Quant Bot."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import uvicorn

from .backtest import run_backtest_suite
from .briefing import generate_daily_briefing
from .config import BROKER_PROFILE_IDS, DEFAULT_BROKER_PROFILE, STRATEGY_IDS, BotConfig
from .daily import build_daily_overview
from .data import load_market_data
from .paper import PaperTradingEngine
from .strategies import generate_all_strategy_weights, generate_latest_signal


def _fmt_dkk(val: float) -> str:
    return f"{val:,.2f} DKK".replace(",", "X").replace(".", ",").replace("X", ".")


def _dump_json(payload: dict) -> str:
    """Strict JSON serialization (disallows NaN/Infinity which break QJsonDocument & JSON.parse)."""
    return json.dumps(payload, ensure_ascii=False, allow_nan=False)


def cmd_backtest(args: argparse.Namespace) -> int:
    cfg = BotConfig(
        initial_capital_dkk=args.capital,
        broker_profile=args.broker,
        fractional_shares=args.fractional_shares,
        use_kill_switch=not args.no_kill_switch,
        max_drawdown_limit=args.max_dd,
        target_annual_vol=args.target_vol,
    )
    print(f"Henter markedsdata for MSTR / BTC-USD / USD-DKK ({args.period})...")
    df = load_market_data(period=args.period, config=cfg, force_refresh=args.refresh)
    suite = run_backtest_suite(df, config=cfg)

    print(
        f"\nWalk-Forward Next-Day Open Backtest ({suite['eval_start_date']} -> {suite['eval_end_date']}, "
        f"{suite['eval_days']} dage, startkapital {_fmt_dkk(cfg.initial_capital_dkk)}, {cfg.broker.name_da})\n"
    )
    header = (
        f"{'Strategi':<32} {'Slut (DKK)':>11} {'Afkast':>8} {'Sharpe':>7} "
        f"{'MaxDD':>7} {'Gebyr':>8} {'Kurtage':>8} {'FX':>7} {'Handler':>7}"
    )
    print(header)
    print("-" * len(header))

    for sid in STRATEGY_IDS:
        row = suite["strategies"][sid]
        m = row["metrics"]
        print(
            f"{row['label']:<32} {m['final_equity_dkk']:>11.2f} {m['total_return_pct']:>7.1f}% "
            f"{m['sharpe_annual']:>7.2f} {m['max_drawdown_pct']:>6.1f}% "
            f"{row['total_cost_dkk']:>7.0f} {row['total_commission_dkk']:>8.0f} "
            f"{row['total_fx_fee_dkk']:>7.0f} {row['total_trades']:>7d}"
        )

    best = suite["best_active_strategy"]
    bm = suite["strategies"][best]["metrics"]
    print(
        f"\nBedste aktive strategi (Sharpe): {suite['strategies'][best]['label']} "
        f"(Sharpe {bm['sharpe_annual']:.2f}, p-værdi {bm['sharpe_p_value']:.4f}, "
        f"DSR {bm['deflated_sharpe_pct']:.1f}% ved {bm['dsr_trials_assumed']} forsøg)"
    )
    return 0


def cmd_signal(args: argparse.Namespace) -> int:
    cfg = BotConfig(broker_profile=args.broker)
    df = load_market_data(period="5y", config=cfg, force_refresh=args.refresh)
    sig = generate_latest_signal(df, strategy=args.strategy, config=cfg)

    print(f"\nMSTR Quant Signal ({sig.date}) — {sig.strategy_label}")
    print("=" * 68)
    print(f"Handling:           {sig.action_label} (mål-eksponering: {sig.target_weight * 100:.1f}% MSTR)")
    print(f"Mæglerprofil:       {cfg.broker.name_da} ({cfg.broker.note_da})")
    print(f"MSTR kurs:          ${sig.mstr_usd:.2f}  ({_fmt_dkk(sig.mstr_dkk)} ved USD/DKK {sig.usddkk:.4f})")
    print(f"BTC-USD kurs:       ${sig.btc_usd:,.2f}  (weekend-gap: {sig.btc_gap_pct:+.2f}%)")
    print(f"Makro:              {sig.macro_label} (VIX {sig.vix_close:.1f}, QQQ {'over' if sig.qqq_above_sma50 else 'under'} SMA50)")
    print(f"HMM Regime:         {sig.regime_label} (Lav-vol {sig.bull_prob_pct:.1f}% / Stress {sig.bear_prob_pct:.1f}%)")
    iv_str = f" | Options IV ({sig.iv_expiry}): {sig.atm_iv_pct:.1f}% (VRP {sig.iv_minus_garch_pct:+.1f}%)" if sig.atm_iv_pct is not None else ""
    print(f"GARCH(1,1) vol:     {sig.garch_annual_vol_pct:.1f}% årlig ({sig.garch_daily_vol_pct:.2f}% daglig){iv_str}")
    print(f"Kelly (0.25x):      {sig.kelly_fractional_weight * 100:.1f}% (rå Kelly {sig.kelly_raw_weight:.2f}, vol-drag vækst {sig.volatility_drag_growth_pct:+.1f}%)")
    print(
        f"MSTR/BTC Spread:    z={sig.spread_zscore:+.2f} | beta={sig.spread_beta:.2f} | "
        f"corr={sig.spread_correlation:.2f} | ADF={sig.spread_adf_stat:.2f} (krit -3.45) | half-life={sig.spread_half_life_days:.1f} dage"
    )
    print(f"Begrundelse:        {sig.rationale}\n")
    return 0


def cmd_daily(args: argparse.Namespace) -> int:
    payload = build_daily_overview(period=args.period, refresh=args.refresh, broker_profile=args.broker)
    if args.json:
        print(_dump_json(payload))
        return 0
    m = payload["market"]
    b = payload["broker"]
    print(f"\nMSTR Strategy Daglige Anbefalinger ({m['date']}) · {b['name_da']}")
    print(f"MSTR: ${m['mstr_usd']:.2f} ({_fmt_dkk(m['mstr_dkk'])}) | BTC: ${m['btc_usd']:,.2f} | USD/DKK: {m['usddkk']:.4f}\n")
    for s in payload["strategies"]:
        print(
            f"  {s['name']:<24} {s['action_da']:<20} {s['target_weight_pct']:5.1f}% MSTR "
            f"({_fmt_dkk(s['target_mstr_dkk'])}, est. gebyr {s['est_total_fee_dkk']:.0f} kr.)"
        )
    return 0


def cmd_export_site(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = BotConfig(initial_capital_dkk=args.capital, broker_profile=args.broker)
    df = load_market_data(period=args.period, config=cfg, force_refresh=args.refresh)

    # Compute strategy weights and backtest ONCE (eliminates redundant multi-pass work)
    all_w = generate_all_strategy_weights(df, cfg)
    backtest_payload = run_backtest_suite(df, config=cfg, precomputed_weights=all_w, include_broker_comparison=True)

    # Fresh ephemeral paper state for public exports (never leaks local DB!)
    with tempfile.TemporaryDirectory() as td:
        clean_engine = PaperTradingEngine(db_path=Path(td) / "public.db", config=cfg)
        daily_payload = build_daily_overview(
            period=args.period,
            refresh=False,
            engine=clean_engine,
            market_df=df,
            fetch_iv=True,
            broker_profile=args.broker,
            precomputed_weights=all_w,
            precomputed_suite=backtest_payload,
        )

    daily_payload["briefing"] = generate_daily_briefing(daily_payload)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    daily_payload["generated_at_utc"] = generated_at
    backtest_payload["generated_at_utc"] = generated_at

    (out_dir / "daily.json").write_text(_dump_json(daily_payload), encoding="utf-8")
    (out_dir / "backtest.json").write_text(_dump_json(backtest_payload), encoding="utf-8")
    print(f"Eksporterede daily.json og backtest.json til {out_dir} ({generated_at}, {cfg.broker.name_da})")
    return 0


def cmd_paper(args: argparse.Namespace) -> int:
    engine = PaperTradingEngine()
    if args.paper_cmd == "reset":
        st = engine.reset(
            capital_dkk=args.capital,
            strategy=args.strategy,
            broker_profile=args.broker,
            fractional_shares=args.fractional_shares,
        )
        if getattr(args, "json", False):
            print(_dump_json(build_daily_overview(engine=engine)))
            return 0
        print(
            f"Paper-konto nulstillet til {_fmt_dkk(st['initial_capital_dkk'])} med strategi '{st['active_strategy']}' "
            f"og mægler '{st['broker']['name_da']}'."
        )
        return 0

    if args.paper_cmd == "config":
        st = engine.update_config(
            strategy=args.strategy,
            broker_profile=args.broker,
            reset_kill_switch=args.reset_kill_switch,
        )
        if getattr(args, "json", False):
            print(_dump_json(build_daily_overview(engine=engine)))
            return 0
        print(f"Paper-konto opdateret: strategi={st['active_strategy']}, mægler={st['broker']['name_da']}")
        return 0

    if args.paper_cmd == "run":
        if args.strategy is not None or args.broker is not None:
            engine.update_config(strategy=args.strategy, broker_profile=args.broker)
        out = engine.run_rebalance(
            force_refresh=args.refresh,
            override_strategy=args.strategy,
            override_broker=args.broker,
        )
        if getattr(args, "json", False):
            overview = build_daily_overview(engine=engine)
            overview["last_trade"] = out["trade_executed"]
            print(_dump_json(overview))
            return 0
        st = out["status"]
        tr = out["trade_executed"]
        if tr:
            print(
                f"HANDEL UDFØRT: {tr['side'].upper()} {tr['shares']:.4f} MSTR @ ${tr['fill_price_usd']:.2f} "
                f"({_fmt_dkk(tr['notional_dkk'])}, kurtage {_fmt_dkk(tr['commission_dkk'])}, "
                f"FX {_fmt_dkk(tr['fx_fee_dkk'])}, total omk. {_fmt_dkk(tr['cost_dkk'])})"
            )
        else:
            print("Ingen handel nødvendig (nuværende vægt ligger inden for deadband).")
        print(
            f"Saldo: {_fmt_dkk(st['equity_dkk'])} (Kontanter {_fmt_dkk(st['cash_dkk'])}, "
            f"{st['shares']:.4f} MSTR = {st['current_weight_pct']:.1f}%, P&L {st['pnl_pct']:+.2f}%)"
        )
        return 0

    # status
    st = engine.get_status()
    print(f"\nPaper-konto Status ({st['active_strategy_label']} · {st['broker']['name_da']}, long-only)")
    print("=" * 72)
    print(f"Total værdi:        {_fmt_dkk(st['equity_dkk'])}  (${st['equity_usd']:.2f})")
    print(f"Afkast siden start: {_fmt_dkk(st['pnl_dkk'])} ({st['pnl_pct']:+.2f}%)")
    print(f"Kontanter (DKK):    {_fmt_dkk(st['cash_dkk'])}")
    print(f"MSTR beholdning:    {st['shares']:.4f} stk. ({_fmt_dkk(st['position_value_dkk'])}, {st['current_weight_pct']:.1f}%)")
    print(f"Betalt kurtage/FX:  Kurtage {_fmt_dkk(st['total_commission_dkk'])} | FX {_fmt_dkk(st['total_fx_fee_dkk'])} | Total {_fmt_dkk(st['total_cost_dkk'])}")
    print(f"Drawdown / VaR 95%: {st['drawdown_pct']:.2f}% / {_fmt_dkk(st['daily_var_95_dkk'])} (ES 95%: {_fmt_dkk(st['daily_es_95_dkk'])})")
    print(f"Kill-switch:        {'AKTIV' if st['kill_switch_active'] else 'Standby'} (grænse {st['max_drawdown_limit'] * 100:.0f}%)")
    print(f"Antal handler:      {st['trade_count']}\n")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    print(f"Starter MSTR Quant Bot dashboard på http://{args.host}:{args.port}")
    uvicorn.run("mstr_bot.web.app:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mstr-bot", description="Long-only MSTR Quant Bot bygget på qtmath")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bt = sub.add_parser("backtest", help="Kør walk-forward Next-Day Open backtest på alle strategier")
    p_bt.add_argument("--period", default="5y", choices=["1y", "2y", "3y", "5y"], help="Historisk periode")
    p_bt.add_argument("--capital", type=float, default=10_000.0, help="Startkapital i DKK")
    p_bt.add_argument("--broker", default=DEFAULT_BROKER_PROFILE, choices=BROKER_PROFILE_IDS, help="Dansk mæglerprofil")
    p_bt.add_argument("--target-vol", type=float, default=0.65, help="Årligt volatilitetsmål (fx 0.65)")
    p_bt.add_argument("--max-dd", type=float, default=0.28, help="Maks drawdown kill-switch (fx 0.28)")
    p_bt.add_argument("--fractional-shares", action="store_true", help="Tillad fraktionerede aktier (standard: hele aktier)")
    p_bt.add_argument("--no-kill-switch", action="store_true", help="Slå drawdown kill-switch fra")
    p_bt.add_argument("--refresh", action="store_true", help="Hent friske data fra Yahoo Finance")
    p_bt.set_defaults(func=cmd_backtest)

    p_sig = sub.add_parser("signal", help="Vis dagens live kvant-signal for MSTR")
    p_sig.add_argument("--strategy", default="ensemble", choices=STRATEGY_IDS)
    p_sig.add_argument("--broker", default=DEFAULT_BROKER_PROFILE, choices=BROKER_PROFILE_IDS)
    p_sig.add_argument("--refresh", action="store_true")
    p_sig.set_defaults(func=cmd_signal)

    p_day = sub.add_parser("daily", help="Daglige køb/salg anbefalinger for alle strategier")
    p_day.add_argument("--period", default="5y", choices=["1y", "2y", "3y", "5y"])
    p_day.add_argument("--broker", default=None, choices=BROKER_PROFILE_IDS)
    p_day.add_argument("--refresh", action="store_true")
    p_day.add_argument("--json", action="store_true")
    p_day.set_defaults(func=cmd_daily)

    p_exp = sub.add_parser("export-site", help="Eksporter statiske JSON-data til GitHub Pages live-side")
    p_exp.add_argument("--out", required=True, help="Output-mappe til daily.json og backtest.json")
    p_exp.add_argument("--period", default="5y", choices=["1y", "2y", "3y", "5y"])
    p_exp.add_argument("--capital", type=float, default=10_000.0)
    p_exp.add_argument("--broker", default=DEFAULT_BROKER_PROFILE, choices=BROKER_PROFILE_IDS)
    p_exp.add_argument("--refresh", action="store_true")
    p_exp.set_defaults(func=cmd_export_site)

    p_pap = sub.add_parser("paper", help="Styr paper trading kontoen (10.000 DKK)")
    p_pap_sub = p_pap.add_subparsers(dest="paper_cmd", required=True)

    p_ps = p_pap_sub.add_parser("status", help="Vis paper-konto status")
    p_ps.set_defaults(func=cmd_paper)

    p_pr = p_pap_sub.add_parser("run", help="Kør rebalancering ud fra dagens signal")
    p_pr.add_argument("--strategy", default=None, choices=STRATEGY_IDS)
    p_pr.add_argument("--broker", default=None, choices=BROKER_PROFILE_IDS)
    p_pr.add_argument("--refresh", action="store_true")
    p_pr.add_argument("--json", action="store_true")
    p_pr.set_defaults(func=cmd_paper)

    p_pc = p_pap_sub.add_parser("config", help="Opdater paper-konto strategi eller mæglerprofil")
    p_pc.add_argument("--strategy", default=None, choices=STRATEGY_IDS)
    p_pc.add_argument("--broker", default=None, choices=BROKER_PROFILE_IDS)
    p_pc.add_argument("--reset-kill-switch", action="store_true")
    p_pc.add_argument("--json", action="store_true")
    p_pc.set_defaults(func=cmd_paper)

    p_preset = p_pap_sub.add_parser("reset", help="Nulstil paper-konto")
    p_preset.add_argument("--capital", type=float, default=10_000.0)
    p_preset.add_argument("--strategy", default="ensemble", choices=STRATEGY_IDS)
    p_preset.add_argument("--broker", default=None, choices=BROKER_PROFILE_IDS)
    p_preset.add_argument("--fractional-shares", action="store_true")
    p_preset.add_argument("--json", action="store_true")
    p_preset.set_defaults(func=cmd_paper)

    p_srv = sub.add_parser("serve", help="Start lokalt web-dashboard")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8080)
    p_srv.add_argument("--reload", action="store_true")
    p_srv.set_defaults(func=cmd_serve)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
