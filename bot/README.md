# MSTR Quant Bot

Long-only aktiehandelsbot til **MicroStrategy (`MSTR`)** i **DKK** (standard startkapital **10.000 DKK**), bygget direkte oven på [`qtmath`](https://github.com/51bodila/quant-trading-math).

> **Bemærk:** Kun til uddannelse, backtesting og paper trading. Ikke finansiel rådgivning.

## Strategier (alle long-only: 0% til 100% i MSTR, resten i DKK-kontanter)

1. **Regime + GARCH Kelly (`regime_garch_kelly`)**
   - Kalibrerer 2-tilstands Gaussian HMM (`qtmath.research.fit_gaussian_hmm` + kausal `hmm_filter`) og GARCH(1,1) (`garch_neg_loglik`, `garch_variance_path`, `garch_forecast`) i walk-forward vinduer.
   - Beregner positionsstørrelse med Fractional Kelly (`kelly_continuous`), volatilitetsmål og `volatility_drag_growth` (`mu - sigma^2/2`).
2. **MSTR/BTC Spread Mean-Reversion (`mstr_btc_spread`)**
   - Måler kointegration og spreadet mellem `MSTR` og `BTC-USD` (`hedge_ratio`, `spread`, `adf_test`, `half_life_from_series`, `correlation`, `ols_fit`).
   - Akkumulerer `MSTR` ved rabat ift. Bitcoin og reducerer til kontanter ved overstrakt præmie eller korrelationsbrud.
3. **Kombineret Quant-Ensemble (`ensemble`)**
   - Kombinerer strategi 1 og 2 kausalt med Ledoit-Wolf kovarians-shrinkage (`ledoit_wolf_covariance`) og `min_variance_weights`.
4. **MSTR Buy & Hold (`buy_and_hold`)**
   - 100% investeret reference-benchmark med identiske omkostninger og DKK-valutakurs (`DKK=X`).

## Statistisk validering, makro og risikomotor (`qtmath`)

- **Fuld Bitcoin-cyklus (5 år):** Standard backtest-periode er `5y` (begrænset til MSTR's Bitcoin-æra fra august 2020 og frem).
- **Anti-look-ahead:** `lag_signal(lag=1)` og udvidende `walk_forward_splits` med 5 dages purge.
- **Makro & options-data:** `^VIX` og `QQQ` 50-dages trend (risk-off filter), `BTC-USD` weekend-gap samt live ATM Implied Volatility via `qtmath.derivatives.implied_vol` (Level 7).
- **Overfitting-audit:** `sharpe_t_stat`, `sharpe_p_value`, `probabilistic_sharpe_ratio`, `deflated_sharpe_ratio` og `prob_at_least_one_false_win`.
- **Mikrostruktur og omkostninger (Level 9):** `half_spread_cost_bps`, `sqrt_impact`, `implementation_shortfall` samt konfigurerbart veksel- og kurtagegebyr og bredere rebalanceringsbuffer (`12%`) mod unødig handel.
- **Risikostyring (Level 8):** Daglig 95% `parametric_var`, `parametric_es`, `max_drawdown` og automatisk drawdown kill-switch (standard 28%).

## Kom i gang

```bash
cd /home/kasper/Work/mstr-quant-bot
uv sync --extra dev
```

### Kør walk-forward backtest på rigtige MSTR-data
```bash
uv run mstr-bot backtest --period 3y --capital 10000
```

### Se dagens kvant-signal
```bash
uv run mstr-bot signal --strategy ensemble
```

### Paper trading (10.000 DKK i lokal SQLite-database)
```bash
uv run mstr-bot paper status
uv run mstr-bot paper run
uv run mstr-bot paper reset --capital 10000 --strategy ensemble
```

### Start lokalt web-dashboard
```bash
uv run mstr-bot serve --port 8080
# Åbn http://127.0.0.1:8080
```

### Kør tests
```bash
uv run pytest -q
```
