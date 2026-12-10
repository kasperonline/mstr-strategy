"""Daily AI briefing generator using Google Gemini API with deterministic qtmath fallback."""

from __future__ import annotations

import os
from datetime import datetime, timezone

import requests

GEMINI_MODELS = ("gemini-2.5-flash", "gemini-2.0-flash")


def _fallback_briefing(daily: dict) -> dict:
    """Clean deterministic Danish briefing built straight from qtmath numbers when no API key is set."""
    m = daily["market"]
    q = daily["quant"]
    strats = daily["strategies"]
    ens = next((s for s in strats if s["id"] == "ensemble"), strats[0])
    best = max(
        (s for s in strats if s["id"] != "buy_and_hold"),
        key=lambda s: float(s.get("backtest_sharpe", 0.0)),
    )

    iv_line = (
        f"Optionsmarkedet priser {q['atm_iv_pct']:.0f}% årlig IV (VRP {q['iv_vrp_pct']:+.1f}% ift. GARCH {q['garch_ann_vol_pct']:.0f}%)."
        if float(q.get("atm_iv_pct", -1)) > 0
        else f"GARCH(1,1) måler {q['garch_ann_vol_pct']:.0f}% årlig volatilitet."
    )

    text = "\n".join(
        [
            f"**Dagens fokus ({m['date']}):** {ens['guide_action_da']}",
            f"- **Marked og makro:** MSTR handles i ${m['mstr_usd']:.2f} ({m['mstr_dkk']:.0f} kr.), Bitcoin i ${m['btc_usd']:,.0f} og VIX i {q['vix_close']:.1f} ({q['macro_da']} makro).",
            f"- **Volatilitet og spread:** {iv_line} MSTR/BTC-spreadet ligger på z = {q['spread_zscore']:+.2f} (half-life {q['half_life_days']:.1f} dage).",
            f"- **Stærkeste 5-års strategi:** {best['name']} har givet {best['backtest_return_pct']:+.1f}% (Sharpe {best['backtest_sharpe']:.2f}, DSR {best['backtest_dsr_pct']:.0f}%) over 5-års cyklusen.",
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
    lines = [
        "Du er en rolig, skarp og ærlig dansk kvant-rådgiver for appen 'MSTR Strategy'.",
        "Skriv dagens korte, overskuelige rådgivning på dansk (maks 5 korte punkter med **fed** indledning).",
        "Forklar helt konkret:",
        "1) Hvad man bør gøre med 10.000 kr. i dag (long-only).",
        "2) Hvorfor modellerne siger det (GARCH vol, Options IV, VIX, MSTR/BTC spread z-score).",
        "3) Hvilken strategi der er stærkest over 5-års cyklusen.",
        "4) Præcis hvad man skal holde øje med i morgen.",
        "Brug almindeligt dansk uden unødig jargon. Ingen kodeblokke.",
        "",
        f"Dato: {m['date']} | MSTR: ${m['mstr_usd']:.2f} ({m['mstr_dkk']:.0f} kr.) | BTC: ${m['btc_usd']:,.0f} | USD/DKK: {m['usddkk']:.4f} | VIX: {q['vix_close']:.1f} ({q['macro_da']})",
        f"HMM: {q['regime_da']} ({q['bull_prob_pct']:.0f}% bull) | GARCH vol: {q['garch_ann_vol_pct']:.1f}% | Options IV: {q['atm_iv_pct']}% (VRP {q['iv_vrp_pct']:+.1f}%) | Spread z: {q['spread_zscore']:+.2f} | Half-life: {q['half_life_days']:.1f}d",
        "",
        "Strategier (5-års out-of-sample):",
    ]
    for s in daily["strategies"]:
        lines.append(
            f"- {s['name']}: {s['action_da']} ({s['target_weight_pct']:.0f}% MSTR = {s['target_mstr_dkk']:.0f} kr.) | "
            f"5 år: {s['backtest_final_dkk']:.0f} kr. ({s['backtest_return_pct']:+.1f}%, Sharpe {s['backtest_sharpe']:.2f}, DSR {s['backtest_dsr_pct']:.0f}%, MaxDD -{s['backtest_max_dd_pct']:.1f}%)"
        )
    return "\n".join(lines)


def generate_daily_briefing(daily: dict, api_key: str | None = None, timeout: int = 30) -> dict:
    """Generate today's AI briefing via Google Gemini API if GEMINI_API_KEY is available."""
    key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
    if not key:
        return _fallback_briefing(daily)

    prompt = _build_prompt(daily)
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 600},
    }

    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            resp = requests.post(
                url,
                params={"key": key},
                json=payload,
                timeout=timeout,
            )
            if resp.status_code != 200:
                continue
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                continue
            parts = candidates[0].get("content", {}).get("parts") or []
            text = "".join(str(p.get("text", "")) for p in parts).strip()
            if text:
                return {
                    "source": "gemini",
                    "model": model,
                    "date": daily["market"]["date"],
                    "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "text": text,
                }
        except Exception:
            continue

    return _fallback_briefing(daily)
