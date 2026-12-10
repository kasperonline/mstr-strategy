# MSTR Strategy

Long-only kvantitativ aktiehandelsbot til **MicroStrategy (`MSTR`)** i **DKK** (10.000 DKK startkapital), bygget direkte oven på [`qtmath`](https://github.com/51bodila/quant-trading-math).

**Live web-app (automatisk opdateret hver børsdag efter US børsluk):**
**[https://kasperonline.github.io/mstr-strategy/](https://kasperonline.github.io/mstr-strategy/)**

> **Bemærk:** Kun til uddannelse, backtesting og paper trading. Ikke finansiel rådgivning.

## Indhold i repoet

| Mappe | Beskrivelse |
|---|---|
| `site/` | Live Strategy & Bitcoin web-app på GitHub Pages (daglige købs-/salgsanbefalinger, 3-trins instruktion, 5-års interaktive grafer, `qtmath`-audit og browser paper-simulator i DKK) |
| `bot/` | Python quant-motor (`mstr-quant-bot`) med 4 long-only strategier, 5-års walk-forward backtester, VIX/QQQ makrofilter, BTC weekend-gap, MSTR options IV (`qtmath.derivatives.implied_vol`), SQLite paper trading og lokalt FastAPI-dashboard |
| `desktop/` | Native Omarchy Linux desktop-app (`mstrbot`, C++ & Qt Quick) med Strategy/Bitcoin-design, tastaturgenveje og lokal Neon-rådgiverchat |
| `.github/workflows/` | Daglig GitHub Action (`deploy-pages.yml`) der beregner friske signaler efter US børsluk og deployer direkte til GitHub Pages |

## Strategier (long-only: 0% til 100% MSTR, resten i DKK-kontanter)

1. **Kombineret Quant-Ensemble** — Kausal kombination af strategi 2 og 3 med Ledoit-Wolf shrinkage (`ledoit_wolf_covariance`, `min_variance_weights`).
2. **Regime + GARCH Kelly** — 2-tilstands Gaussian HMM (`fit_gaussian_hmm`, kausal `hmm_filter`), GARCH(1,1) volatilitet, 0,25x Kelly (`kelly_continuous`) og VIX/QQQ makrofilter.
3. **MSTR/BTC Spread Mean-Reversion** — Rullende kointegration, hedge ratio, ADF-test, half-life (`hedge_ratio`, `spread`, `adf_test`, `half_life_from_series`), korrelationsfilter og udglattet rebalancering.
4. **MSTR Buy & Hold** — Reference-benchmark med identiske omkostninger og USD/DKK-kurs.

## Kør lokalt

### Python CLI & lokalt dashboard
```bash
cd bot
uv sync --extra dev
uv run mstr-bot backtest --period 5y --capital 10000
uv run mstr-bot daily
uv run mstr-bot serve --port 8080
```

### Native Omarchy desktop-app (`mstrbot`)
```bash
cd desktop
./bin/build
./bin/test
cmake --install build --prefix ~/.local
```
