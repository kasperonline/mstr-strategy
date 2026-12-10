"""Configuration model for the MSTR Quant Bot."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
CACHE_DIR = DATA_DIR / "market_cache"
DEFAULT_DB_PATH = DATA_DIR / "paper_trading.db"

STRATEGY_IDS = (
    "regime_garch_kelly",
    "mstr_btc_spread",
    "ensemble",
    "buy_and_hold",
)

STRATEGY_LABELS = {
    "regime_garch_kelly": "Regime + GARCH Kelly",
    "mstr_btc_spread": "MSTR/BTC Spread Mean-Reversion",
    "ensemble": "Kombineret Quant-Ensemble",
    "buy_and_hold": "MSTR Buy & Hold (Benchmark)",
}


@dataclass(frozen=True)
class BotConfig:
    """All tunable parameters for backtesting, risk management, and paper trading."""

    ticker: str = "MSTR"
    pair_ticker: str = "BTC-USD"
    fx_ticker: str = "DKK=X"
    vix_ticker: str = "^VIX"
    macro_ticker: str = "QQQ"
    fallback_usddkk: float = 6.85
    default_period: str = "5y"

    initial_capital_dkk: float = 10_000.0
    long_only: bool = True
    fractional_shares: bool = True

    # Execution & microstructure cost parameters (Level 9)
    spread_bps: float = 6.0
    fx_fee_bps: float = 15.0
    commission_bps: float = 10.0
    impact_y: float = 0.5
    min_rebalance_delta: float = 0.12  # Wider buffer saves FX/spread churn on 10,000 DKK

    # Strategy & risk parameters (Levels 4, 5, 8, 10)
    target_annual_vol: float = 0.65
    kelly_fraction_scale: float = 0.25
    max_weight: float = 1.0
    min_weight: float = 0.0
    risk_free_annual: float = 0.03
    var_confidence: float = 0.95

    # Macro stress filter thresholds (VIX + QQQ)
    vix_caution: float = 25.0
    vix_stress: float = 32.0

    # Drawdown kill-switch
    use_kill_switch: bool = True
    max_drawdown_limit: float = 0.28

    # Walk-forward calibration settings (Level 10)
    train_window: int = 160
    test_window: int = 42
    purge_days: int = 5

    # Spread strategy parameters (Level 5)
    spread_window: int = 60
    spread_entry_z: float = -0.85
    spread_exit_z: float = 1.25
    min_btc_correlation: float = 0.35

    def to_dict(self) -> dict:
        return asdict(self)
