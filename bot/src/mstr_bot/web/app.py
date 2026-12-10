"""FastAPI app serving the MSTR Quant Bot API and local web dashboard."""

from __future__ import annotations

import math
import time
from collections import OrderedDict
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..backtest import run_backtest_suite
from ..config import (
    BROKER_PROFILE_IDS,
    BROKER_PROFILES,
    DEFAULT_BROKER_PROFILE,
    STRATEGY_IDS,
    STRATEGY_LABELS,
    BotConfig,
)
from ..data import load_market_data
from ..paper import PaperTradingEngine
from ..strategies import generate_latest_signal

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_CACHE_ENTRIES = 32


class RebalanceRequest(BaseModel):
    strategy: str | None = Field(default=None)
    broker_profile: str | None = Field(default=None)
    force_refresh: bool = Field(default=False)


class ResetPaperRequest(BaseModel):
    capital_dkk: float = Field(default=10_000.0, gt=0, le=100_000_000)
    strategy: str = Field(default="ensemble")
    broker_profile: str | None = Field(default=None)
    fractional_shares: bool = Field(default=False)
    use_kill_switch: bool = Field(default=True)
    max_drawdown_limit: float = Field(default=0.28, ge=0.05, le=0.90)


class ConfigPaperRequest(BaseModel):
    strategy: str | None = None
    broker_profile: str | None = None
    fractional_shares: bool | None = None
    use_kill_switch: bool | None = None
    max_drawdown_limit: float | None = Field(default=None, ge=0.05, le=0.90)
    reset_kill_switch: bool = False


def create_app(engine: PaperTradingEngine | None = None, market_df_override=None) -> FastAPI:
    """Create the FastAPI app (accepts optional overrides for fast offline testing)."""
    app = FastAPI(title="MSTR Quant Bot", version="2.0.0")
    paper_engine = engine or PaperTradingEngine()
    bt_cache: OrderedDict[tuple, tuple[float, dict]] = OrderedDict()
    sig_cache: OrderedDict[tuple, tuple[float, dict]] = OrderedDict()

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    def _get_df(period: str = "5y", force_refresh: bool = False):
        if market_df_override is not None:
            return market_df_override
        return load_market_data(period=period, force_refresh=force_refresh)

    def _put_cache(cache: OrderedDict, key: tuple, val: dict) -> None:
        cache[key] = (time.time(), val)
        cache.move_to_end(key)
        while len(cache) > MAX_CACHE_ENTRIES:
            cache.popitem(last=False)

    @app.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "strategies": STRATEGY_LABELS,
            "broker_profiles": {k: v.to_dict() for k, v in BROKER_PROFILES.items()},
        }

    @app.get("/api/backtest")
    def api_backtest(
        period: Literal["1y", "2y", "3y", "5y"] = Query(default="5y"),
        capital_dkk: float = Query(default=10_000.0, gt=0, le=100_000_000),
        broker_profile: str = Query(default=DEFAULT_BROKER_PROFILE),
        target_vol: float = Query(default=0.65, ge=0.15, le=1.50),
        max_dd: float = Query(default=0.28, ge=0.05, le=0.90),
        use_kill_switch: bool = Query(default=True),
        fractional_shares: bool = Query(default=False),
        refresh: bool = Query(default=False),
    ) -> dict:
        if not (math.isfinite(capital_dkk) and math.isfinite(target_vol) and math.isfinite(max_dd)):
            raise HTTPException(status_code=400, detail="Numeriske parametre skal være endelige tal.")
        if broker_profile not in BROKER_PROFILE_IDS:
            raise HTTPException(status_code=400, detail=f"Ukendt mæglerprofil: {broker_profile}")
        try:
            key = (
                period,
                round(capital_dkk, 2),
                broker_profile,
                round(target_vol, 3),
                round(max_dd, 3),
                use_kill_switch,
                fractional_shares,
            )
            now = time.time()
            if not refresh and key in bt_cache and (now - bt_cache[key][0]) < 300:
                bt_cache.move_to_end(key)
                return bt_cache[key][1]
            cfg = BotConfig(
                initial_capital_dkk=capital_dkk,
                broker_profile=broker_profile,
                target_annual_vol=target_vol,
                max_drawdown_limit=max_dd,
                use_kill_switch=use_kill_switch,
                fractional_shares=fractional_shares,
            )
            df = _get_df(period=period, force_refresh=refresh)
            result = run_backtest_suite(df, config=cfg)
            _put_cache(bt_cache, key, result)
            return result
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/signal")
    def api_signal(
        strategy: str = Query(default="ensemble"),
        broker_profile: str = Query(default=DEFAULT_BROKER_PROFILE),
        refresh: bool = Query(default=False),
    ) -> dict:
        if strategy not in STRATEGY_IDS:
            raise HTTPException(status_code=400, detail=f"Ukendt strategi: {strategy}")
        if broker_profile not in BROKER_PROFILE_IDS:
            raise HTTPException(status_code=400, detail=f"Ukendt mæglerprofil: {broker_profile}")
        try:
            now = time.time()
            key = (strategy, broker_profile)
            if not refresh and key in sig_cache and (now - sig_cache[key][0]) < 300:
                sig_cache.move_to_end(key)
                return sig_cache[key][1]
            cfg = BotConfig(broker_profile=broker_profile)
            df = _get_df(period="5y", force_refresh=refresh)
            result = generate_latest_signal(
                df, strategy=strategy, config=cfg, fetch_iv=(market_df_override is None)
            ).to_dict()
            _put_cache(sig_cache, key, result)
            return result
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/paper/status")
    def api_paper_status() -> dict:
        return paper_engine.get_status(market_df=market_df_override)

    @app.post("/api/paper/rebalance")
    def api_paper_rebalance(req: RebalanceRequest) -> dict:
        if req.strategy is not None and req.strategy not in STRATEGY_IDS:
            raise HTTPException(status_code=400, detail=f"Ukendt strategi: {req.strategy}")
        if req.broker_profile is not None and req.broker_profile not in BROKER_PROFILE_IDS:
            raise HTTPException(status_code=400, detail=f"Ukendt mæglerprofil: {req.broker_profile}")
        try:
            df = _get_df(period="5y", force_refresh=req.force_refresh)
            return paper_engine.run_rebalance(
                market_df=df,
                force_refresh=req.force_refresh,
                override_strategy=req.strategy,
                override_broker=req.broker_profile,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/paper/config")
    def api_paper_config(req: ConfigPaperRequest) -> dict:
        try:
            return paper_engine.update_config(
                strategy=req.strategy,
                broker_profile=req.broker_profile,
                fractional_shares=req.fractional_shares,
                use_kill_switch=req.use_kill_switch,
                max_drawdown_limit=req.max_drawdown_limit,
                reset_kill_switch=req.reset_kill_switch,
                market_df=market_df_override,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/paper/reset")
    def api_paper_reset(req: ResetPaperRequest) -> dict:
        try:
            return paper_engine.reset(
                capital_dkk=req.capital_dkk,
                strategy=req.strategy,
                broker_profile=req.broker_profile,
                fractional_shares=req.fractional_shares,
                use_kill_switch=req.use_kill_switch,
                max_drawdown_limit=req.max_drawdown_limit,
                market_df=market_df_override,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/")
    def index():
        index_path = STATIC_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="Dashboard frontend mangler")
        return FileResponse(index_path)

    return app


app = create_app()
