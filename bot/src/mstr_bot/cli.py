"""Command-line interface for MSTR Quant Bot."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import uvicorn

from .backtest import run_backtest_suite
from .briefing import generate_daily_briefing
from .config import STRATEGY_IDS, BotConfig
from .daily import build_daily_overview
from .data import load_market_data
from .paper import PaperTradingEngine
from .strategies import generate_latest_signal


def _fmt_dkk(val: float) -> str:
    return f"{val:,.2f} DKK".replace(",", "X").replace(".", ",").replace("X", ".")


def cmd_backtest(args: argparse.Namespace) -> int:
    cfg = BotConfig(
        initial_capital_dkk=args.capital,
        fractional_shares=not args.whole_shares,
        use_kill_switch=not args.no_kill_switch,
        max_drawdown_limit=args.max_dd,
        target_annual_vol=args.target_vol,
    )
    print(f"Henter markedsdata for MSTR / BTC-USD / USD-DKK ({args.period})...")
    df = load_market_data(period=args.period, config=cfg, force_refresh=args.refresh)
    suite = run_backtest_suite(df, config=cfg)

    print(
        f"\nWalk-Forward Out-of-Sample Backtest ({suite['eval_start_date']} -> {suite['eval_end_date']}, "
        f"{suite['eval_days']} handelsdage, startkapital {_fmt_dkk(cfg.initial_capital_dkk)}, long-only)\n"
    )
    header = (
        f"{'Strategi':<34} {'Slut (DKK)':>12} {'Afkast':>9} {'Sharpe':>7} "
        f"{'t-stat':>7} {'DSR':>7} {'MaxDD':>8} {'VaR95':>10} {'Handler':>7}"
    )
    print(header)
    print("-" * len(header))

    for sid in STRATEGY_IDS:
        row = suite["strategies"][sid]
        m = row["metrics"]
        print(
            f"{row['label']:<34} {m['final_equity_dkk']:>12.2f} {m['total_return_pct']:>8.1f}% "
            f"{m['sharpe_annual']:>7.2f} {m['sharpe_t_stat']:>7.2f} {m['deflated_sharpe_pct']:>6.1f}% "
            f"{m['max_drawdown_pct']:>7.1f}% {m['daily_var_95_dkk']:>9.0f} {row['total_trades']:>7d}"
        )

    best = suite["best_active_strategy"]
    bm = suite["strategies"][best]["metrics"]
    print(
        f"\nBedste aktive strategi (Sharpe): {suite['strategies'][best]['label']} "
        f"(Sharpe {bm['sharpe_annual']:.2f}, p-værdi {bm['sharpe_p_value']:.4f}, "
        f"DSR {bm['deflated_sharpe_pct']:.1f}%, multiple-testing falsk vinder risiko {bm['multiple_testing_false_win_pct']:.1f}%)"
    )
    return 0


def cmd_signal(args: argparse.Namespace) -> int:
    cfg = BotConfig()
    df = load_market_data(period="5y", config=cfg, force_refresh=args.refresh)
    sig = generate_latest_signal(df, strategy=args.strategy, config=cfg)

    print(f"\nMSTR Quant Signal ({sig.date}) — {sig.strategy_label}")
    print("=" * 68)
    print(f"Handling:           {sig.action_label} (mål-eksponering: {sig.target_weight * 100:.1f}% MSTR)")
    print(f"MSTR kurs:          ${sig.mstr_usd:.2f}  ({_fmt_dkk(sig.mstr_dkk)} ved USD/DKK {sig.usddkk:.4f})")
    print(f"BTC-USD kurs:       ${sig.btc_usd:,.2f}  (weekend-gap: {sig.btc_gap_pct:+.2f}%)")
    print(f"Makro:              {sig.macro_label} (VIX {sig.vix_close:.1f}, QQQ {'over' if sig.qqq_above_sma50 else 'under'} SMA50)")
    print(f"HMM Regime:         {sig.regime_label} (Bull {sig.bull_prob_pct:.1f}% / Bear {sig.bear_prob_pct:.1f}%)")
    iv_str = f" | Options IV ({sig.iv_expiry}): {sig.atm_iv_pct:.1f}% (VRP {sig.iv_minus_garch_pct:+.1f}%)" if sig.atm_iv_pct is not None else ""
    print(f"GARCH(1,1) vol:     {sig.garch_annual_vol_pct:.1f}% årlig ({sig.garch_daily_vol_pct:.2f}% daglig){iv_str}")
    print(f"Kelly (0.25x):      {sig.kelly_fractional_weight * 100:.1f}% (rå Kelly {sig.kelly_raw_weight:.2f}, vol-drag vækst {sig.volatility_drag_growth_pct:+.1f}%)")
    print(
        f"MSTR/BTC Spread:    z={sig.spread_zscore:+.2f} | beta={sig.spread_beta:.2f} | "
        f"corr={sig.spread_correlation:.2f} | ADF={sig.spread_adf_stat:.2f} | half-life={sig.spread_half_life_days:.1f} dage"
    )
    print(f"Begrundelse:        {sig.rationale}\n")
    return 0


def cmd_daily(args: argparse.Namespace) -> int:
    payload = build_daily_overview(period=args.period, refresh=args.refresh)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    m = payload["market"]
    print(f"\nMSTR Strategy Daglige Anbefalinger ({m['date']})")
    print(f"MSTR: ${m['mstr_usd']:.2f} ({_fmt_dkk(m['mstr_dkk'])}) | BTC: ${m['btc_usd']:,.2f} | USD/DKK: {m['usddkk']:.4f}\n")
    for s in payload["strategies"]:
        print(f"  {s['name']:<24} {s['action_da']:<20} {s['target_weight_pct']:5.1f}% MSTR ({_fmt_dkk(s['target_mstr_dkk'])})")
    return 0


def cmd_export_site(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = BotConfig(initial_capital_dkk=args.capital)
    df = load_market_data(period=args.period, config=cfg, force_refresh=args.refresh)

    # Use a fresh ephemeral 10,000 DKK paper state for public exports (never leaks local DB!)
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        clean_engine = PaperTradingEngine(db_path=Path(td) / "public.db", config=cfg)
        daily_payload = build_daily_overview(
            period=args.period,
            refresh=False,
            engine=clean_engine,
            market_df=df,
            fetch_iv=True,
        )

    backtest_payload = run_backtest_suite(df, config=cfg)
    daily_payload["briefing"] = generate_daily_briefing(daily_payload)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    daily_payload["generated_at_utc"] = generated_at
    backtest_payload["generated_at_utc"] = generated_at

    (out_dir / "daily.json").write_text(json.dumps(daily_payload, ensure_ascii=False), encoding="utf-8")
    (out_dir / "backtest.json").write_text(json.dumps(backtest_payload, ensure_ascii=False), encoding="utf-8")
    print(f"Eksporterede daily.json og backtest.json til {out_dir} ({generated_at})")
    return 0


def cmd_paper(args: argparse.Namespace) -> int:
    engine = PaperTradingEngine()
    if args.paper_cmd == "reset":
        st = engine.reset(
            capital_dkk=args.capital,
            strategy=args.strategy,
            fractional_shares=not args.whole_shares,
        )
        if getattr(args, "json", False):
            print(json.dumps(build_daily_overview(engine=engine), ensure_ascii=False))
            return 0
        print(f"Paper-konto nulstillet til {_fmt_dkk(st['initial_capital_dkk'])} med strategi '{st['active_strategy']}'.")
        return 0

    if args.paper_cmd == "run":
        if args.strategy is not None:
            engine.update_config(strategy=args.strategy)
        out = engine.run_rebalance(force_refresh=args.refresh, override_strategy=args.strategy)
        if getattr(args, "json", False):
            overview = build_daily_overview(engine=engine)
            overview["last_trade"] = out["trade_executed"]
            print(json.dumps(overview, ensure_ascii=False))
            return 0
        st = out["status"]
        tr = out["trade_executed"]
        if tr:
            print(
                f"HANDEL UDFØRT: {tr['side'].upper()} {tr['shares']:.4f} MSTR @ ${tr['fill_price_usd']:.2f} "
                f"({_fmt_dkk(tr['notional_dkk'])}, omkostning {_fmt_dkk(tr['cost_dkk'])})"
            )
        else:
            print("Ingen handel nødvendig (nuværende vægt ligger tæt på målvægt).")
        print(
            f"Saldo: {_fmt_dkk(st['equity_dkk'])} (Kontanter {_fmt_dkk(st['cash_dkk'])}, "
            f"{st['shares']:.4f} MSTR = {st['current_weight_pct']:.1f}%, P&L {st['pnl_pct']:+.2f}%)"
        )
        return 0

    # status
    st = engine.get_status()
    print(f"\nPaper-konto Status ({st['active_strategy_label']}, long-only)")
    print("=" * 68)
    print(f"Total værdi:        {_fmt_dkk(st['equity_dkk'])}  (${st['equity_usd']:.2f})")
    print(f"Afkast siden start: {_fmt_dkk(st['pnl_dkk'])} ({st['pnl_pct']:+.2f}%)")
    print(f"Kontanter (DKK):    {_fmt_dkk(st['cash_dkk'])}")
    print(f"MSTR beholdning:    {st['shares']:.4f} stk. ({_fmt_dkk(st['position_value_dkk'])}, {st['current_weight_pct']:.1f}%)")
    print(f"Drawdown / VaR 95%: {st['drawdown_pct']:.2f}% / {_fmt_dkk(st['daily_var_95_dkk'])} (ES 95%: {_fmt_dkk(st['daily_es_95_dkk'])})")
    print(f"Kill-switch:        {'AKTIV' if st['kill_switch_active'] else 'Standby'} (grænse {st['max_drawdown_limit'] * 100:.0f}%)")
    print(f"Antal handler:      {len(st['trades'])}\n")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    print(f"Starter MSTR Quant Bot dashboard på http://{args.host}:{args.port}")
    uvicorn.run("mstr_bot.web.app:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mstr-bot", description="Long-only MSTR Quant Bot bygget på qtmath")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bt = sub.add_parser("backtest", help="Kør walk-forward backtest på alle strategier")
    p_bt.add_argument("--period", default="5y", choices=["1y", "2y", "3y", "5y"], help="Historisk periode")
    p_bt.add_argument("--capital", type=float, default=10_000.0, help="Startkapital i DKK")
    p_bt.add_argument("--target-vol", type=float, default=0.65, help="Årligt volatilitetsmål (fx 0.65)")
    p_bt.add_argument("--max-dd", type=float, default=0.28, help="Maks drawdown kill-switch (fx 0.28)")
    p_bt.add_argument("--whole-shares", action="store_true", help="Kun hele aktier (slår fraktionerede fra)")
    p_bt.add_argument("--no-kill-switch", action="store_true", help="Slå drawdown kill-switch fra")
    p_bt.add_argument("--refresh", action="store_true", help="Hent friske data fra Yahoo Finance")
    p_bt.set_defaults(func=cmd_backtest)

    p_sig = sub.add_parser("signal", help="Vis dagens live kvant-signal for MSTR")
    p_sig.add_argument("--strategy", default="ensemble", choices=STRATEGY_IDS)
    p_sig.add_argument("--refresh", action="store_true")
    p_sig.set_defaults(func=cmd_signal)

    p_day = sub.add_parser("daily", help="Daglige køb/salg anbefalinger for alle strategier")
    p_day.add_argument("--period", default="5y", choices=["1y", "2y", "3y", "5y"])
    p_day.add_argument("--refresh", action="store_true")
    p_day.add_argument("--json", action="store_true")
    p_day.set_defaults(func=cmd_daily)

    p_exp = sub.add_parser("export-site", help="Eksporter statiske JSON-data til GitHub Pages live-side")
    p_exp.add_argument("--out", required=True, help="Output-mappe til daily.json og backtest.json")
    p_exp.add_argument("--period", default="5y", choices=["1y", "2y", "3y", "5y"])
    p_exp.add_argument("--capital", type=float, default=10_000.0)
    p_exp.add_argument("--refresh", action="store_true")
    p_exp.set_defaults(func=cmd_export_site)

    p_pap = sub.add_parser("paper", help="Styr paper trading kontoen (10.000 DKK)")
    p_pap_sub = p_pap.add_subparsers(dest="paper_cmd", required=True)

    p_ps = p_pap_sub.add_parser("status", help="Vis paper-konto status")
    p_ps.set_defaults(func=cmd_paper)

    p_pr = p_pap_sub.add_parser("run", help="Kør rebalancering ud fra dagens signal")
    p_pr.add_argument("--strategy", default=None, choices=STRATEGY_IDS)
    p_pr.add_argument("--refresh", action="store_true")
    p_pr.add_argument("--json", action="store_true")
    p_pr.set_defaults(func=cmd_paper)

    p_preset = p_pap_sub.add_parser("reset", help="Nulstil paper-konto")
    p_preset.add_argument("--capital", type=float, default=10_000.0)
    p_preset.add_argument("--strategy", default="ensemble", choices=STRATEGY_IDS)
    p_preset.add_argument("--whole-shares", action="store_true")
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
