# MSTR Strategy (`mstrbot`)

Native Omarchy desktop app displaying daily long-only buy and sell recommendations for MicroStrategy (`MSTR`) across all 4 `qtmath` strategies, styled in Strategy and Bitcoin colors with 10,000 DKK paper trading.

## Features

- Daily buy/hold/sell recommendations for **Quant-Ensemble**, **Regime + GARCH Kelly**, **MSTR/BTC Spread**, and **MSTR Buy & Hold**
- Concrete DKK allocation split (MSTR vs. cash) for your paper account
- Live `MSTR` (USD & DKK), `BTC-USD`, and `USD/DKK` ticker
- Core `qtmath` indicators: HMM regime, GARCH(1,1) annualized volatility, MSTR/BTC spread z-score, and half-life
- Instant startup from atomic local cache (`QSaveFile`), asynchronous background updates (`QProcess`)
- Adapts to Omarchy light/dark theme polarity, Hyprland window corner rounding, and Omarchy language (`en`, `da`)

## Shortcuts

| Key | Action |
|---|---|
| `1` – `4` | Select strategy |
| `Space` | Run paper rebalance for selected strategy |
| `D` | Ask Neon for today's daily briefing |
| `N` | Show or hide Neon Advisor panel |
| `R` | Refresh latest market data |
| `?` | Show or hide shortcuts |
| `Q` / `Ctrl+Q` | Quit |

## Build & Install

```bash
./bin/build
./bin/test
cmake --install build --prefix ~/.local
```

> Educational paper trading only. Not financial advice.
