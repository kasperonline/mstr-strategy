"""Configuration model and Danish broker fee profiles for the MSTR Quant Bot."""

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
class BrokerProfile:
    """Official Danish retail broker tariff for US Nasdaq stocks (MSTR)."""

    id: str
    name_da: str
    name_en: str
    commission_bps: float
    min_commission_dkk: float
    min_commission_usd: float
    fx_fee_bps: float
    spread_bps: float
    note_da: str
    note_en: str

    def to_dict(self) -> dict:
        return asdict(self)


# Verified 2025/2026 Danish retail broker tariffs for US stocks (Nasdaq):
# - Saxo Bank Classic: 0.08% commission (min. 1 USD) + 0.25% auto FX (standard/ASK), or 0% ongoing FX on USD sub-account.
# - Nordnet Standard:  0.15% commission (min. 25 DKK) + 0.25% auto FX (standard/ASK), or 0% ongoing FX on USD currency account.
BROKER_PROFILES: dict[str, BrokerProfile] = {
    "saxo_auto": BrokerProfile(
        id="saxo_auto",
        name_da="Saxo Bank (DKK / ASK)",
        name_en="Saxo Bank (DKK / ASK)",
        commission_bps=8.0,
        min_commission_dkk=0.0,
        min_commission_usd=1.0,
        fx_fee_bps=25.0,
        spread_bps=6.0,
        note_da="0,08% kurtage (min. 1 USD) + 0,25% automatisk FX pr. handel (gælder også ASK)",
        note_en="0.08% commission (min. $1) + 0.25% auto FX per trade (also applies to ASK)",
    ),
    "saxo_usd": BrokerProfile(
        id="saxo_usd",
        name_da="Saxo Bank (USD-konto)",
        name_en="Saxo Bank (USD account)",
        commission_bps=8.0,
        min_commission_dkk=0.0,
        min_commission_usd=1.0,
        fx_fee_bps=0.0,
        spread_bps=6.0,
        note_da="0,08% kurtage (min. 1 USD) + 0% løbende FX (USD-underkonto; 0,25% engangsveksling)",
        note_en="0.08% commission (min. $1) + 0% ongoing FX (USD sub-account; 0.25% one-time FX)",
    ),
    "nordnet_auto": BrokerProfile(
        id="nordnet_auto",
        name_da="Nordnet (DKK / ASK)",
        name_en="Nordnet (DKK / ASK)",
        commission_bps=15.0,
        min_commission_dkk=25.0,
        min_commission_usd=0.0,
        fx_fee_bps=25.0,
        spread_bps=6.0,
        note_da="0,15% kurtage (min. 25 kr.) + 0,25% automatisk FX pr. handel (gælder også ASK)",
        note_en="0.15% commission (min. 25 DKK) + 0.25% auto FX per trade (also applies to ASK)",
    ),
    "nordnet_usd": BrokerProfile(
        id="nordnet_usd",
        name_da="Nordnet (USD-konto)",
        name_en="Nordnet (USD account)",
        commission_bps=15.0,
        min_commission_dkk=25.0,
        min_commission_usd=0.0,
        fx_fee_bps=0.0,
        spread_bps=6.0,
        note_da="0,15% kurtage (min. 25 kr.) + 0% løbende FX (USD-valutakonto; 0,15% manuel veksling)",
        note_en="0.15% commission (min. 25 DKK) + 0% ongoing FX (USD currency account; 0.15% manual FX)",
    ),
}

BROKER_PROFILE_IDS = tuple(BROKER_PROFILES.keys())
DEFAULT_BROKER_PROFILE = "saxo_auto"


def get_broker_profile(broker_id: str | None) -> BrokerProfile:
    """Return a validated Danish BrokerProfile (falls back to saxo_auto if unknown)."""
    if broker_id and broker_id in BROKER_PROFILES:
        return BROKER_PROFILES[broker_id]
    return BROKER_PROFILES[DEFAULT_BROKER_PROFILE]


def calculate_broker_fee_dkk(
    notional_dkk: float,
    usddkk: float,
    broker_id: str = DEFAULT_BROKER_PROFILE,
) -> dict[str, float | bool]:
    """Compute exact one-way Danish broker commission (with minimum) and FX fee in DKK."""
    if notional_dkk <= 0.0:
        return {
            "commission_dkk": 0.0,
            "fx_fee_dkk": 0.0,
            "total_broker_fee_dkk": 0.0,
            "min_commission_applied": False,
            "effective_bps": 0.0,
        }

    prof = get_broker_profile(broker_id)
    pct_comm = notional_dkk * (prof.commission_bps / 1e4)
    min_comm = max(prof.min_commission_dkk, prof.min_commission_usd * max(usddkk, 1.0))
    commission_dkk = max(pct_comm, min_comm)
    fx_fee_dkk = notional_dkk * (prof.fx_fee_bps / 1e4)
    total_fee = commission_dkk + fx_fee_dkk
    return {
        "commission_dkk": float(commission_dkk),
        "fx_fee_dkk": float(fx_fee_dkk),
        "total_broker_fee_dkk": float(total_fee),
        "min_commission_applied": bool(min_comm > pct_comm),
        "effective_bps": float((total_fee / notional_dkk) * 1e4),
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
    fractional_shares: bool = False  # Real Danish brokers (Saxo/Nordnet) trade whole US shares

    # Danish broker & execution cost parameters (Level 9)
    broker_profile: str = DEFAULT_BROKER_PROFILE
    spread_bps: float = 6.0
    impact_y: float = 0.5
    min_rebalance_delta: float = 0.15  # Protects 10,000 DKK accounts from commission/FX churn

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

    # Drawdown kill-switch (unified across backtest, SQLite paper, desktop & web)
    use_kill_switch: bool = True
    max_drawdown_limit: float = 0.28

    # Walk-forward calibration settings (Level 10)
    train_window: int = 160
    test_window: int = 42
    purge_days: int = 5

    # Spread strategy parameters (Level 5) — 120d reduces Hurwicz small-sample bias
    spread_window: int = 120
    spread_entry_z: float = -0.85
    spread_exit_z: float = 1.25
    min_btc_correlation: float = 0.35

    @property
    def broker(self) -> BrokerProfile:
        return get_broker_profile(self.broker_profile)

    @property
    def commission_bps(self) -> float:
        return self.broker.commission_bps

    @property
    def fx_fee_bps(self) -> float:
        return self.broker.fx_fee_bps

    def to_dict(self) -> dict:
        data = asdict(self)
        data["broker"] = self.broker.to_dict()
        return data
