"""FastAPI app serving the MSTR Quant Bot API and local web dashboard."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..backtest import run_backtest_suite
from ..config import STRATEGY_IDS, STRATEGY_LABELS, BotConfig
from ..data import load_market_data
from ..paper import PaperTradingEngine
from ..strategies import generate_latest_signal

STATIC_DIR = Path(__file__).resolve().parent / "static"


class RebalanceRequest(BaseModel):
    strategy: str | None = Field(default=None)
    force_refresh: bool = Field(default=False)


class ResetPaperRequest(BaseModel):
    capital_dkk: float = Field(default=10_000.0, gt=0, le=100_000_000)
    strategy: str = Field(default="ensemble")
    fractional_shares: bool = Field(default=True)
    use_kill_switch: bool = Field(default=True)
    max_drawdown_limit: float = Field(default=0.25, ge=0.05, le=0.90)


class ConfigPaperRequest(BaseModel):
    strategy: str | None = None
    fractional_shares: bool | None = None
    use_kill_switch: bool | None = None
    max_drawdown_limit: float | None = Field(default=None, ge=0.05, le=0.90)
    reset_kill_switch: bool = False


def create_app(engine: PaperTradingEngine | None = None, market_df_override=None) -> FastAPI:
    """Create the FastAPI app (accepts optional overrides for fast offline testing)."""
    app = FastAPI(title="MSTR Quant Bot", version="1.0.0")
    paper_engine = engine or PaperTradingEngine()
    bt_cache: dict[tuple, tuple[float, dict]] = {}
    sig_cache: dict[str, tuple[float, dict]] = {}

    def _get_df(period: str = "5y", force_refresh: bool = False):
        if market_df_override is not None:
            return market_df_override
        return load_market_data(period=period, force_refresh=force_refresh)

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "strategies": STRATEGY_LABELS}

    @app.get("/api/backtest")
    def api_backtest(
        period: Literal["1y", "2y", "3y", "5y"] = Query(default="5y"),
        capital_dkk: float = Query(default=10_000.0, gt=0),
        target_vol: float = Query(default=0.65, ge=0.15, le=1.50),
        max_dd: float = Query(default=0.28, ge=0.05, le=0.90),
        use_kill_switch: bool = Query(default=True),
        fractional_shares: bool = Query(default=True),
        refresh: bool = Query(default=False),
    ) -> dict:
        try:
            key = (period, round(capital_dkk, 2), round(target_vol, 3), round(max_dd, 3), use_kill_switch, fractional_shares)
            now = time.time()
            if not refresh and key in bt_cache and (now - bt_cache[key][0]) < 300:
                return bt_cache[key][1]
            cfg = BotConfig(
                initial_capital_dkk=capital_dkk,
                target_annual_vol=target_vol,
                max_drawdown_limit=max_dd,
                use_kill_switch=use_kill_switch,
                fractional_shares=fractional_shares,
            )
            df = _get_df(period=period, force_refresh=refresh)
            result = run_backtest_suite(df, config=cfg)
            bt_cache[key] = (now, result)
            return result
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/signal")
    def api_signal(
        strategy: str = Query(default="ensemble"),
        refresh: bool = Query(default=False),
    ) -> dict:
        if strategy not in STRATEGY_IDS:
            raise HTTPException(status_code=400, detail=f"Ukendt strategi: {strategy}")
        try:
            now = time.time()
            if not refresh and strategy in sig_cache and (now - sig_cache[strategy][0]) < 300:
                return sig_cache[strategy][1]
            df = _get_df(period="5y", force_refresh=refresh)
            result = generate_latest_signal(
                df, strategy=strategy, fetch_iv=(market_df_override is None)
            ).to_dict()
            sig_cache[strategy] = (now, result)
            return result
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/paper/status")
    def api_paper_status() -> dict:
        df = market_df_override
        return paper_engine.get_status(market_df=df)

    @app.post("/api/paper/rebalance")
    def api_paper_rebalance(req: RebalanceRequest) -> dict:
        if req.strategy is not None and req.strategy not in STRATEGY_IDS:
            raise HTTPException(status_code=400, detail=f"Ukendt strategi: {req.strategy}")
        try:
            df = _get_df(period="5y", force_refresh=req.force_refresh)
            return paper_engine.run_rebalance(
                market_df=df,
                force_refresh=req.force_refresh,
                override_strategy=req.strategy,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/paper/config")
    def api_paper_config(req: ConfigPaperRequest) -> dict:
        try:
            return paper_engine.update_config(
                strategy=req.strategy,
                fractional_shares=req.fractional_shares,
                use_kill_switch=req.use_kill_switch,
                max_drawdown_limit=req.max_drawdown_limit,
                reset_kill_switch=req.reset_kill_switch,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/paper/reset")
    def api_paper_reset(req: ResetPaperRequest) -> dict:
        try:
            return paper_engine.reset(
                capital_dkk=req.capital_dkk,
                strategy=req.strategy,
                fractional_shares=req.fractional_shares,
                use_kill_switch=req.use_kill_switch,
                max_drawdown_limit=req.max_drawdown_limit,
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
