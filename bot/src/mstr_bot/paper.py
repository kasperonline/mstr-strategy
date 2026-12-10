"""SQLite-backed long-only DKK paper trading engine with Danish broker fees & concurrency safety."""

from __future__ import annotations

import contextlib
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import qtmath as qm

from .config import (
    BROKER_PROFILES,
    DEFAULT_BROKER_PROFILE,
    DEFAULT_DB_PATH,
    STRATEGY_LABELS,
    BotConfig,
    calculate_broker_fee_dkk,
    get_broker_profile,
)
from .data import get_latest_quote, load_market_data
from .strategies import SignalSnapshot, generate_latest_signal


class PaperTradingEngine:
    """Persistent long-only MSTR paper account denominated in DKK with Saxo/Nordnet fees."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH, config: BotConfig | None = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.default_config = config or BotConfig()
        self._init_db()

    @contextlib.contextmanager
    def _connect(self, write: bool = False):
        """Open a WAL-mode SQLite connection and guarantee close() on exit (prevents FD leaks)."""
        conn = sqlite3.connect(self.db_path, timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=15000")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write and conn.in_transaction:
                conn.execute("COMMIT")
        except Exception:
            if write and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect(write=True) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS account (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    initial_capital_dkk REAL NOT NULL,
                    cash_dkk REAL NOT NULL,
                    shares REAL NOT NULL,
                    avg_entry_dkk REAL NOT NULL,
                    peak_equity_dkk REAL NOT NULL,
                    active_strategy TEXT NOT NULL,
                    broker_profile TEXT NOT NULL DEFAULT 'saxo_auto',
                    fractional_shares INTEGER NOT NULL,
                    use_kill_switch INTEGER NOT NULL,
                    max_drawdown_limit REAL NOT NULL,
                    kill_switch_active INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    executed_at TEXT NOT NULL,
                    market_date TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    broker_profile TEXT NOT NULL DEFAULT 'saxo_auto',
                    side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
                    shares REAL NOT NULL,
                    decision_price_usd REAL NOT NULL,
                    fill_price_usd REAL NOT NULL,
                    usddkk REAL NOT NULL,
                    notional_dkk REAL NOT NULL,
                    commission_dkk REAL NOT NULL DEFAULT 0.0,
                    fx_fee_dkk REAL NOT NULL DEFAULT 0.0,
                    cost_dkk REAL NOT NULL,
                    shortfall_dkk REAL NOT NULL,
                    target_weight REAL NOT NULL,
                    resulting_weight REAL NOT NULL,
                    reason TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at TEXT NOT NULL,
                    market_date TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    mstr_usd REAL NOT NULL,
                    usddkk REAL NOT NULL,
                    cash_dkk REAL NOT NULL,
                    position_value_dkk REAL NOT NULL,
                    equity_dkk REAL NOT NULL,
                    drawdown_pct REAL NOT NULL,
                    current_weight REAL NOT NULL,
                    target_weight REAL NOT NULL,
                    var_95_dkk REAL NOT NULL,
                    es_95_dkk REAL NOT NULL,
                    regime_label TEXT NOT NULL,
                    garch_ann_vol_pct REAL NOT NULL
                );
                """
            )
            # Safe schema migrations for existing SQLite databases
            acc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(account)").fetchall()}
            if "broker_profile" not in acc_cols:
                conn.execute(
                    f"ALTER TABLE account ADD COLUMN broker_profile TEXT NOT NULL DEFAULT '{DEFAULT_BROKER_PROFILE}'"
                )
            tr_cols = {r["name"] for r in conn.execute("PRAGMA table_info(trades)").fetchall()}
            if "broker_profile" not in tr_cols:
                conn.execute(
                    f"ALTER TABLE trades ADD COLUMN broker_profile TEXT NOT NULL DEFAULT '{DEFAULT_BROKER_PROFILE}'"
                )
            if "commission_dkk" not in tr_cols:
                conn.execute("ALTER TABLE trades ADD COLUMN commission_dkk REAL NOT NULL DEFAULT 0.0")
            if "fx_fee_dkk" not in tr_cols:
                conn.execute("ALTER TABLE trades ADD COLUMN fx_fee_dkk REAL NOT NULL DEFAULT 0.0")

            row = conn.execute("SELECT id FROM account WHERE id = 1").fetchone()
            if row is None:
                now = datetime.now(timezone.utc).isoformat()
                cfg = self.default_config
                conn.execute(
                    """
                    INSERT INTO account (
                        id, initial_capital_dkk, cash_dkk, shares, avg_entry_dkk,
                        peak_equity_dkk, active_strategy, broker_profile, fractional_shares,
                        use_kill_switch, max_drawdown_limit, kill_switch_active,
                        created_at, updated_at
                    ) VALUES (1, ?, ?, 0.0, 0.0, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        cfg.initial_capital_dkk,
                        cfg.initial_capital_dkk,
                        cfg.initial_capital_dkk,
                        "ensemble",
                        cfg.broker_profile,
                        1 if cfg.fractional_shares else 0,
                        1 if cfg.use_kill_switch else 0,
                        cfg.max_drawdown_limit,
                        now,
                        now,
                    ),
                )

    def _get_account_row(self, conn: sqlite3.Connection) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM account WHERE id = 1").fetchone()
        assert row is not None
        return row

    def reset(
        self,
        capital_dkk: float = 10_000.0,
        strategy: str = "ensemble",
        broker_profile: str | None = None,
        fractional_shares: bool = False,
        use_kill_switch: bool = True,
        max_drawdown_limit: float = 0.28,
        market_df: pd.DataFrame | None = None,
    ) -> dict:
        if not math.isfinite(capital_dkk) or capital_dkk <= 0 or capital_dkk > 100_000_000:
            raise ValueError("Startkapital skal være et endeligt tal mellem 1 og 100.000.000 DKK")
        if strategy not in STRATEGY_LABELS:
            raise ValueError(f"Ukendt strategi: {strategy}")
        if not math.isfinite(max_drawdown_limit) or not 0.05 <= max_drawdown_limit <= 0.90:
            raise ValueError("max_drawdown_limit skal være mellem 0.05 og 0.90")
        if broker_profile is not None and broker_profile not in BROKER_PROFILES:
            raise ValueError(f"Ukendt mæglerprofil: {broker_profile}")

        now = datetime.now(timezone.utc).isoformat()
        with self._connect(write=True) as conn:
            acc = self._get_account_row(conn)
            chosen_broker = broker_profile or str(acc["broker_profile"] or self.default_config.broker_profile)
            conn.execute("DELETE FROM trades")
            conn.execute("DELETE FROM snapshots")
            conn.execute(
                """
                UPDATE account SET
                    initial_capital_dkk = ?,
                    cash_dkk = ?,
                    shares = 0.0,
                    avg_entry_dkk = 0.0,
                    peak_equity_dkk = ?,
                    active_strategy = ?,
                    broker_profile = ?,
                    fractional_shares = ?,
                    use_kill_switch = ?,
                    max_drawdown_limit = ?,
                    kill_switch_active = 0,
                    created_at = ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (
                    float(capital_dkk),
                    float(capital_dkk),
                    float(capital_dkk),
                    strategy,
                    chosen_broker,
                    1 if fractional_shares else 0,
                    1 if use_kill_switch else 0,
                    float(max_drawdown_limit),
                    now,
                    now,
                ),
            )
        return self.get_status(market_df=market_df)

    def update_config(
        self,
        strategy: str | None = None,
        broker_profile: str | None = None,
        fractional_shares: bool | None = None,
        use_kill_switch: bool | None = None,
        max_drawdown_limit: float | None = None,
        reset_kill_switch: bool = False,
        market_df: pd.DataFrame | None = None,
    ) -> dict:
        if strategy is not None and strategy not in STRATEGY_LABELS:
            raise ValueError(f"Ukendt strategi: {strategy}")
        if broker_profile is not None and broker_profile not in BROKER_PROFILES:
            raise ValueError(f"Ukendt mæglerprofil: {broker_profile}")
        if max_drawdown_limit is not None and (
            not math.isfinite(max_drawdown_limit) or not 0.05 <= max_drawdown_limit <= 0.90
        ):
            raise ValueError("max_drawdown_limit skal være mellem 0.05 og 0.90")

        # Resolve live equity BEFORE write transaction if resetting kill-switch (so peak resets properly!)
        reset_equity: float | None = None
        if reset_kill_switch:
            pre_status = self.get_status(market_df=market_df)
            reset_equity = float(pre_status["equity_dkk"])

        with self._connect(write=True) as conn:
            acc = self._get_account_row(conn)
            new_strat = strategy if strategy is not None else acc["active_strategy"]
            new_broker = broker_profile if broker_profile is not None else (acc["broker_profile"] or DEFAULT_BROKER_PROFILE)
            new_frac = (1 if fractional_shares else 0) if fractional_shares is not None else acc["fractional_shares"]
            new_ks = (1 if use_kill_switch else 0) if use_kill_switch is not None else acc["use_kill_switch"]
            new_mdd = float(max_drawdown_limit) if max_drawdown_limit is not None else float(acc["max_drawdown_limit"])
            new_ks_active = 0 if reset_kill_switch else int(acc["kill_switch_active"])
            new_peak = reset_equity if (reset_kill_switch and reset_equity is not None and reset_equity > 0) else float(acc["peak_equity_dkk"])
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                UPDATE account SET
                    active_strategy = ?,
                    broker_profile = ?,
                    fractional_shares = ?,
                    use_kill_switch = ?,
                    max_drawdown_limit = ?,
                    kill_switch_active = ?,
                    peak_equity_dkk = ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (new_strat, new_broker, new_frac, new_ks, new_mdd, new_ks_active, new_peak, now),
            )
        return self.get_status(market_df=market_df)

    def get_status(self, market_df: pd.DataFrame | None = None) -> dict:
        """Return full account state marked to latest market price, plus trade log & snapshots."""
        with self._connect(write=False) as conn:
            acc = self._get_account_row(conn)
            trades = [
                dict(r)
                for r in conn.execute("SELECT * FROM trades ORDER BY id DESC LIMIT 50").fetchall()
            ]
            # Fetch LATEST 500 snapshots (DESC) then reverse to chronological order (never freezes after 500 runs!)
            snapshots = list(
                reversed(
                    [
                        dict(r)
                        for r in conn.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 500").fetchall()
                    ]
                )
            )
            fee_totals = conn.execute(
                """
                SELECT
                    COALESCE(SUM(commission_dkk), 0.0) AS total_commission_dkk,
                    COALESCE(SUM(fx_fee_dkk), 0.0) AS total_fx_fee_dkk,
                    COALESCE(SUM(cost_dkk), 0.0) AS total_cost_dkk,
                    COUNT(*) AS trade_count
                FROM trades
                """
            ).fetchone()

        quote = None
        if market_df is not None:
            quote = get_latest_quote(df=market_df, config=self.default_config)
        else:
            try:
                quote = get_latest_quote(config=self.default_config)
            except Exception:
                quote = None

        shares = float(acc["shares"])
        cash_dkk = float(acc["cash_dkk"])
        initial_dkk = float(acc["initial_capital_dkk"])
        avg_entry_dkk = float(acc["avg_entry_dkk"])
        broker_id = str(acc["broker_profile"] or DEFAULT_BROKER_PROFILE)
        broker = get_broker_profile(broker_id)

        if quote is not None:
            mstr_usd = quote.mstr_usd
            usddkk = quote.usddkk
            mstr_dkk = quote.mstr_dkk
            market_date = quote.date
        elif snapshots:
            mstr_usd = float(snapshots[-1]["mstr_usd"])
            usddkk = float(snapshots[-1]["usddkk"])
            mstr_dkk = mstr_usd * usddkk
            market_date = str(snapshots[-1]["market_date"])
        else:
            mstr_usd = 0.0
            usddkk = self.default_config.fallback_usddkk
            mstr_dkk = 0.0
            market_date = ""

        position_dkk = shares * mstr_dkk
        equity_dkk = cash_dkk + position_dkk
        peak_dkk = max(float(acc["peak_equity_dkk"]), equity_dkk)
        drawdown_pct = ((peak_dkk - equity_dkk) / peak_dkk * 100.0) if peak_dkk > 0 else 0.0
        pnl_dkk = equity_dkk - initial_dkk
        pnl_pct = (pnl_dkk / initial_dkk * 100.0) if initial_dkk > 0 else 0.0
        unrealized_dkk = (mstr_dkk - avg_entry_dkk) * shares if shares > 0 and avg_entry_dkk > 0 else 0.0
        current_weight = (position_dkk / equity_dkk) if equity_dkk > 0 else 0.0

        daily_vol = 0.045
        if snapshots:
            daily_vol = qm.time_series.deannualize_vol(float(snapshots[-1]["garch_ann_vol_pct"]) / 100.0)
        port_daily_vol = daily_vol * current_weight
        var_95_dkk = qm.risk.parametric_var(port_daily_vol, equity_dkk, self.default_config.var_confidence)
        es_95_dkk = qm.risk.parametric_es(port_daily_vol, equity_dkk, self.default_config.var_confidence)

        return {
            "initial_capital_dkk": round(initial_dkk, 2),
            "cash_dkk": round(cash_dkk, 2),
            "shares": round(shares, 6),
            "avg_entry_dkk": round(avg_entry_dkk, 2),
            "position_value_dkk": round(position_dkk, 2),
            "equity_dkk": round(equity_dkk, 2),
            "equity_usd": round(equity_dkk / usddkk, 2) if usddkk > 0 else 0.0,
            "peak_equity_dkk": round(peak_dkk, 2),
            "drawdown_pct": round(drawdown_pct, 2),
            "pnl_dkk": round(pnl_dkk, 2),
            "pnl_pct": round(pnl_pct, 2),
            "unrealized_pnl_dkk": round(unrealized_dkk, 2),
            "current_weight": round(current_weight, 4),
            "current_weight_pct": round(current_weight * 100.0, 1),
            "active_strategy": acc["active_strategy"],
            "active_strategy_label": STRATEGY_LABELS.get(acc["active_strategy"], acc["active_strategy"]),
            "broker_profile": broker.id,
            "broker": broker.to_dict(),
            "total_commission_dkk": round(float(fee_totals["total_commission_dkk"]), 2) if fee_totals else 0.0,
            "total_fx_fee_dkk": round(float(fee_totals["total_fx_fee_dkk"]), 2) if fee_totals else 0.0,
            "total_cost_dkk": round(float(fee_totals["total_cost_dkk"]), 2) if fee_totals else 0.0,
            "trade_count": int(fee_totals["trade_count"]) if fee_totals else 0,
            "long_only": True,
            "fractional_shares": bool(acc["fractional_shares"]),
            "use_kill_switch": bool(acc["use_kill_switch"]),
            "max_drawdown_limit": float(acc["max_drawdown_limit"]),
            "kill_switch_active": bool(acc["kill_switch_active"]),
            "market_date": market_date,
            "mstr_usd": round(mstr_usd, 2),
            "mstr_dkk": round(mstr_dkk, 2),
            "usddkk": round(usddkk, 4),
            "daily_var_95_dkk": round(var_95_dkk, 2),
            "daily_es_95_dkk": round(es_95_dkk, 2),
            "updated_at": acc["updated_at"],
            "trades": trades,
            "snapshots": snapshots,
        }

    def run_rebalance(
        self,
        market_df: pd.DataFrame | None = None,
        force_refresh: bool = False,
        override_strategy: str | None = None,
        override_broker: str | None = None,
    ) -> dict:
        """Evaluate latest signal OUTSIDE DB lock, then execute atomic long-only rebalance with Danish fees."""
        if override_strategy is not None and override_strategy not in STRATEGY_LABELS:
            raise ValueError(f"Ukendt strategi: {override_strategy}")
        if override_broker is not None and override_broker not in BROKER_PROFILES:
            raise ValueError(f"Ukendt mæglerprofil: {override_broker}")

        # 1. Read config snapshot & perform all network/compute I/O BEFORE acquiring SQLite write lock
        with self._connect(write=False) as conn:
            pre_acc = dict(self._get_account_row(conn))

        strategy = override_strategy or str(pre_acc["active_strategy"])
        broker_id = override_broker or str(pre_acc["broker_profile"] or DEFAULT_BROKER_PROFILE)
        cfg = BotConfig(
            initial_capital_dkk=float(pre_acc["initial_capital_dkk"]),
            broker_profile=broker_id,
            fractional_shares=bool(pre_acc["fractional_shares"]),
            use_kill_switch=bool(pre_acc["use_kill_switch"]),
            max_drawdown_limit=float(pre_acc["max_drawdown_limit"]),
        )

        df = (
            market_df
            if market_df is not None
            else load_market_data(period="5y", config=cfg, force_refresh=force_refresh)
        )
        sig: SignalSnapshot = generate_latest_signal(
            df, strategy=strategy, config=cfg, fetch_iv=(market_df is None)
        )

        # Precompute SMA20/SMA60 & VIX for unified kill-switch re-entry rule (matches backtest.py!)
        mstr_series = df["mstr_close"].to_numpy(dtype=float)
        sma20_val = float(pd.Series(mstr_series).rolling(20, min_periods=10).mean().iloc[-1])
        sma60_val = float(pd.Series(mstr_series).rolling(60, min_periods=20).mean().iloc[-1])
        vix_now = float(df["vix_close"].iloc[-1]) if "vix_close" in df.columns else 20.0

        last = df.iloc[-1]
        mstr_usd = float(last["mstr_close"])
        usddkk = float(last["usddkk"])
        mstr_dkk = mstr_usd * usddkk
        daily_volume = float(last["mstr_volume"])
        daily_vol = sig.garch_daily_vol_pct / 100.0

        # 2. Acquire atomic BEGIN IMMEDIATE write lock to prevent concurrent double-spend
        with self._connect(write=True) as conn:
            acc = self._get_account_row(conn)
            fractional = bool(acc["fractional_shares"])
            use_ks = bool(acc["use_kill_switch"])
            mdd_limit = float(acc["max_drawdown_limit"])
            ks_active = bool(acc["kill_switch_active"])

            shares = float(acc["shares"])
            cash_dkk = float(acc["cash_dkk"])
            avg_entry_dkk = float(acc["avg_entry_dkk"])
            equity_dkk = cash_dkk + shares * mstr_dkk
            peak_dkk = max(float(acc["peak_equity_dkk"]), equity_dkk)
            drawdown_frac = (peak_dkk - equity_dkk) / peak_dkk if peak_dkk > 0 else 0.0

            target_w = sig.target_weight
            reason = sig.rationale

            # Unified kill-switch logic matching backtest.py
            if use_ks and strategy != "buy_and_hold":
                if not ks_active and drawdown_frac >= mdd_limit:
                    ks_active = True
                    reason = (
                        f"KILL-SWITCH AKTIVERET: Drawdown {drawdown_frac * 100:.1f}% "
                        f">= grænse {mdd_limit * 100:.0f}%. Lukker til DKK-kontanter."
                    )
                elif ks_active:
                    s20_ok = math.isfinite(sma20_val) and mstr_usd > sma20_val
                    s60_ok = math.isfinite(sma60_val) and math.isfinite(sma20_val) and sma20_val > sma60_val
                    calm_vol = (sig.garch_annual_vol_pct <= cfg.target_annual_vol * 145.0) and s20_ok
                    bull_breakout = s20_ok and s60_ok and vix_now < cfg.vix_caution
                    if calm_vol or bull_breakout:
                        ks_active = False
                        peak_dkk = equity_dkk
                    else:
                        reason = "Kill-switch stadig aktiv: afventer lavere volatilitet og optrend over SMA20."
                if ks_active:
                    target_w = 0.0

            target_w = float(max(0.0, min(1.0, target_w)))
            current_w = (shares * mstr_dkk / equity_dkk) if equity_dkk > 0 else 0.0
            delta_w = target_w - current_w

            trade_executed: dict | None = None
            now = datetime.now(timezone.utc).isoformat()

            should_trade = (
                abs(delta_w) >= cfg.min_rebalance_delta
                or (target_w == 0.0 and shares > 1e-8)
                or (current_w == 0.0 and target_w >= 0.05)
            )

            if should_trade and equity_dkk > 0 and mstr_dkk > 0:
                target_position_dkk = equity_dkk * target_w
                target_shares = target_position_dkk / mstr_dkk
                if not fractional:
                    target_shares = float(math.floor(target_shares))

                delta_shares = target_shares - shares
                if delta_shares < -shares:
                    delta_shares = -shares

                is_full_exit = target_w == 0.0 and shares > 1e-8
                if abs(delta_shares) * mstr_dkk >= 100.0 or is_full_exit:
                    side = "buy" if delta_shares > 0 else "sell"
                    qty = abs(delta_shares)

                    half_spread = cfg.broker.spread_bps / 2.0
                    bid = mstr_usd * (1.0 - half_spread / 1e4)
                    ask = mstr_usd * (1.0 + half_spread / 1e4)
                    half_spread_bps = float(qm.microstructure.half_spread_cost_bps(bid, ask))
                    impact_frac = float(
                        qm.microstructure.sqrt_impact(
                            sigma=max(daily_vol, 0.005),
                            order_size=qty,
                            daily_volume=max(daily_volume, 100_000.0),
                            y=cfg.impact_y,
                        )
                    )
                    slippage_frac = half_spread_bps / 1e4 + impact_frac
                    fill_price_usd = (
                        mstr_usd * (1.0 + slippage_frac) if side == "buy" else mstr_usd * (1.0 - slippage_frac)
                    )
                    fill_price_dkk = fill_price_usd * usddkk

                    if side == "buy":
                        prof = cfg.broker
                        min_comm_dkk = max(prof.min_commission_dkk, prof.min_commission_usd * max(usddkk, 1.0))
                        prop_rate = (prof.commission_bps + prof.fx_fee_bps) / 1e4
                        max_q_prop = cash_dkk / (fill_price_dkk * (1.0 + prop_rate))
                        max_q_min = max(0.0, cash_dkk - min_comm_dkk) / (fill_price_dkk * (1.0 + prof.fx_fee_bps / 1e4))
                        max_affordable_qty = min(max_q_prop, max_q_min)
                        if not fractional:
                            max_affordable_qty = float(math.floor(max_affordable_qty))
                        qty = min(qty, max(0.0, max_affordable_qty))

                    if qty > 1e-8:
                        notional_dkk = qty * fill_price_dkk
                        fee = calculate_broker_fee_dkk(notional_dkk, usddkk, broker_id)
                        comm_dkk = float(fee["commission_dkk"])
                        fx_dkk = float(fee["fx_fee_dkk"])
                        broker_fee_dkk = float(fee["total_broker_fee_dkk"])

                        shortfall_usd = qm.microstructure.implementation_shortfall(
                            side=side,
                            decision_price=mstr_usd,
                            fill_prices=[fill_price_usd],
                            fill_quantities=[qty],
                        )
                        shortfall_dkk = shortfall_usd * usddkk
                        total_cost_dkk = broker_fee_dkk + max(shortfall_dkk, 0.0)

                        if side == "buy":
                            total_outflow = notional_dkk + broker_fee_dkk
                            if total_outflow <= cash_dkk + 1e-6:
                                old_cost_basis = shares * avg_entry_dkk
                                shares += qty
                                cash_dkk = max(0.0, cash_dkk - total_outflow)
                                avg_entry_dkk = (old_cost_basis + total_outflow) / shares if shares > 0 else 0.0
                            else:
                                qty = 0.0
                        else:
                            proceeds = max(0.0, notional_dkk - broker_fee_dkk)
                            shares = max(0.0, shares - qty)
                            cash_dkk += proceeds
                            if shares < 1e-8:
                                shares = 0.0
                                avg_entry_dkk = 0.0

                        if qty > 1e-8:
                            new_equity = cash_dkk + shares * mstr_dkk
                            resulting_w = (shares * mstr_dkk / new_equity) if new_equity > 0 else 0.0

                            conn.execute(
                                """
                                INSERT INTO trades (
                                    executed_at, market_date, strategy, broker_profile, side, shares,
                                    decision_price_usd, fill_price_usd, usddkk,
                                    notional_dkk, commission_dkk, fx_fee_dkk, cost_dkk, shortfall_dkk,
                                    target_weight, resulting_weight, reason
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    now,
                                    sig.date,
                                    strategy,
                                    broker_id,
                                    side,
                                    qty,
                                    mstr_usd,
                                    fill_price_usd,
                                    usddkk,
                                    notional_dkk,
                                    comm_dkk,
                                    fx_dkk,
                                    total_cost_dkk,
                                    shortfall_dkk,
                                    target_w,
                                    resulting_w,
                                    reason,
                                ),
                            )
                            trade_executed = {
                                "side": side,
                                "broker_profile": broker_id,
                                "shares": round(qty, 6),
                                "fill_price_usd": round(fill_price_usd, 2),
                                "notional_dkk": round(notional_dkk, 2),
                                "commission_dkk": round(comm_dkk, 2),
                                "fx_fee_dkk": round(fx_dkk, 2),
                                "cost_dkk": round(total_cost_dkk, 2),
                                "shortfall_dkk": round(shortfall_dkk, 2),
                            }

            pos_val_dkk = shares * mstr_dkk
            final_equity = cash_dkk + pos_val_dkk
            peak_dkk = max(peak_dkk, final_equity)
            final_dd_pct = ((peak_dkk - final_equity) / peak_dkk * 100.0) if peak_dkk > 0 else 0.0
            final_weight = (pos_val_dkk / final_equity) if final_equity > 0 else 0.0

            port_vol = daily_vol * final_weight
            var_95_dkk = qm.risk.parametric_var(port_vol, final_equity, cfg.var_confidence)
            es_95_dkk = qm.risk.parametric_es(port_vol, final_equity, cfg.var_confidence)

            conn.execute(
                """
                UPDATE account SET
                    cash_dkk = ?,
                    shares = ?,
                    avg_entry_dkk = ?,
                    peak_equity_dkk = ?,
                    active_strategy = ?,
                    broker_profile = ?,
                    kill_switch_active = ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (cash_dkk, shares, avg_entry_dkk, peak_dkk, strategy, broker_id, 1 if ks_active else 0, now),
            )
            conn.execute(
                """
                INSERT INTO snapshots (
                    recorded_at, market_date, strategy, mstr_usd, usddkk,
                    cash_dkk, position_value_dkk, equity_dkk, drawdown_pct,
                    current_weight, target_weight, var_95_dkk, es_95_dkk,
                    regime_label, garch_ann_vol_pct
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    sig.date,
                    strategy,
                    mstr_usd,
                    usddkk,
                    cash_dkk,
                    pos_val_dkk,
                    final_equity,
                    final_dd_pct,
                    final_weight,
                    target_w,
                    var_95_dkk,
                    es_95_dkk,
                    sig.regime_label,
                    sig.garch_annual_vol_pct,
                ),
            )

        return {
            "trade_executed": trade_executed,
            "signal": sig.to_dict(),
            "status": self.get_status(market_df=df),
        }
