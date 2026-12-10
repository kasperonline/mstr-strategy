"""Daily AI briefing generator using Google Gemini API with deterministic qtmath fallback."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

import requests

logger = logging.getLogger(__name__)
GEMINI_MODELS = ("gemini-4-neon", "gemini-3.5-flash", "gemini-3.5-flash-lite")


def _format_iv_text(q: dict) -> str:
    iv_avail = bool(q.get("iv_available")) and q.get("atm_iv_pct") is not None and float(q.get("atm_iv_pct") or 0) > 0
    if iv_avail:
        vrp = float(q.get("iv_vrp_pct") or 0.0)
        return (
            f"Optionsmarkedet priser {float(q['atm_iv_pct']):.0f}% årlig IV "
            f"(VRP {vrp:+.1f}% ift. GARCH {q['garch_ann_vol_pct']:.0f}%)."
        )
    return f"GARCH(1,1) måler {q['garch_ann_vol_pct']:.0f}% årlig volatilitet (options-IV ikke tilgængelig)."


def _fallback_briefing(daily: dict) -> dict:
    """Clean deterministic Danish briefing built straight from qtmath numbers when no API key is set."""
    m = daily["market"]
    q = daily["quant"]
    broker = daily.get("broker") or {}
    broker_name = broker.get("name_da", "Saxo Bank (DKK / ASK)")
    strats = daily["strategies"]
    ens = next((s for s in strats if s["id"] == "ensemble"), strats[0])
    best = max(
        (s for s in strats if s["id"] != "buy_and_hold"),
        key=lambda s: float(s.get("backtest_sharpe", 0.0)),
    )

    iv_line = _format_iv_text(q)
    best_cost = float(best.get("backtest_total_cost_dkk", 0.0))

    text = "\n".join(
        [
            f"**Dagens fokus ({m['date']}):** {ens['guide_action_da']}",
            f"- **Marked og makro:** MSTR handles i ${m['mstr_usd']:.2f} ({m['mstr_dkk']:.0f} kr.), Bitcoin i ${m['btc_usd']:,.0f} og VIX i {q['vix_close']:.1f} ({q['macro_da']}).",
            f"- **Volatilitet og spread:** {iv_line} 120d MSTR/BTC-spread ligger på z = {q['spread_zscore']:+.2f} (half-life {q['half_life_days']:.1f} dage).",
            f"- **Bedste aktive 5-års strategi ({broker_name}):** {best['name']} har givet {best['backtest_return_pct']:+.1f}% efter {best_cost:.0f} kr. i kurtage/FX/slippage (Sharpe {best['backtest_sharpe']:.2f}, MaxDD -{best['backtest_max_dd_pct']:.1f}%).",
            f"- **Næste signal at holde øje med:** {ens['guide_watch_da']}",
        ]
    )
    return {
        "source": "qtmath",
        "model": "qtmath-summary",
        "date": m["date"],
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "text": text,
    }


def _build_prompt(daily: dict) -> str:
    m = daily["market"]
    q = daily["quant"]
    broker = daily.get("broker") or {}
    broker_name = broker.get("name_da", "Saxo Bank (DKK / ASK)")
    broker_note = broker.get("note_da", "0,08% kurtage (min. 1 USD) + 0,25% FX")
    iv_str = (
        f"{float(q['atm_iv_pct']):.1f}% (VRP {float(q.get('iv_vrp_pct') or 0.0):+.1f}%)"
        if bool(q.get("iv_available")) and q.get("atm_iv_pct") is not None and float(q.get("atm_iv_pct") or 0) > 0
        else "ikke tilgængelig"
    )
    lines = [
        "Du er en rolig, skarp og ærlig dansk kvant-rådgiver for appen 'MSTR Strategy'.",
        "Skriv dagens korte, overskuelige rådgivning på dansk (maks 5 korte punkter med **fed** indledning).",
        "Forklar helt konkret:",
        "1) Hvad man bør gøre med 10.000 kr. ved næste Nasdaq-åbning (long-only).",
        "2) Hvorfor modellerne siger det (HMM lav-vol vs stress, GARCH vol, evt. Options IV, VIX, 120d MSTR/BTC spread z-score).",
        "3) Hvad danske omkostninger (kurtage + FX-gebyr hos Saxo/Nordnet) betyder for de aktive strategier over 5 år.",
        "4) Præcis hvad man skal holde øje med i morgen.",
        "Brug almindeligt dansk uden unødig jargon. Ingen kodeblokke.",
        "",
        f"Dato: {m['date']} | MSTR: ${m['mstr_usd']:.2f} ({m['mstr_dkk']:.0f} kr.) | BTC: ${m['btc_usd']:,.0f} | USD/DKK: {m['usddkk']:.4f} | VIX: {q['vix_close']:.1f} ({q['macro_da']})",
        f"Valgt mæglerprofil: {broker_name} ({broker_note})",
        f"HMM: {q['regime_da']} ({q['bull_prob_pct']:.0f}% lav-vol) | GARCH vol: {q['garch_ann_vol_pct']:.1f}% | Options IV: {iv_str} | Spread z: {q['spread_zscore']:+.2f} | Half-life: {q['half_life_days']:.1f}d",
        "",
        "Strategier (5-års ærlig Next-Day Open out-of-sample efter danske gebyrer):",
    ]
    for s in daily["strategies"]:
        lines.append(
            f"- {s['name']}: {s['action_da']} ({s['target_weight_pct']:.0f}% MSTR = {s['target_mstr_dkk']:.0f} kr.) | "
            f"5 år: {s['backtest_final_dkk']:.0f} kr. ({s['backtest_return_pct']:+.1f}%, Sharpe {s['backtest_sharpe']:.2f}, "
            f"MaxDD -{s['backtest_max_dd_pct']:.1f}%, gebyrer {s.get('backtest_total_cost_dkk', 0):.0f} kr. over {s.get('backtest_trades', 0)} handler)"
        )
    return "\n".join(lines)


def generate_daily_briefing(daily: dict, api_key: str | None = None, timeout: int = 30) -> dict:
    """Generate today's AI briefing via Google Gemini API using x-goog-api-key header (never URL query)."""
    key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
    if not key:
        return _fallback_briefing(daily)

    prompt = _build_prompt(daily)
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 2048},
    }

    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            resp = requests.post(
                url,
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json=payload,
                timeout=timeout,
            )
            if resp.status_code != 200:
                logger.warning("Gemini model %s returned HTTP %s", model, resp.status_code)
                continue
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                continue
            parts = candidates[0].get("content", {}).get("parts") or []
            text = "".join(str(p.get("text", "")) for p in parts if not p.get("thought")).strip()
            if text:
                return {
                    "source": "gemini",
                    "model": model,
                    "date": daily["market"]["date"],
                    "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "text": text,
                }
        except Exception as exc:
            logger.warning("Gemini model %s request failed: %s", model, exc)
            continue

    return _fallback_briefing(daily)
