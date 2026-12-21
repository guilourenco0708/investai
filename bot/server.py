"""API + site com FastAPI (modo servidor). O motor corre em threads em background."""
from __future__ import annotations

import hmac
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import Config
from .engine import Engine

APP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")


class Command(BaseModel):
    action: str
    key: str | None = None


class NewHolding(BaseModel):
    symbol: str = Field(min_length=1, max_length=24)
    kind: str = Field(pattern="^(stock|crypto)$")
    qty: float = Field(gt=0)
    entry: float = Field(gt=0)
    stop: float | None = Field(default=None, gt=0)
    target: float | None = Field(default=None, gt=0)
    note: str = Field(default="", max_length=200)


def create_app(cfg: Config, engine: Engine | None = None, start: bool = True) -> FastAPI:
    engine = engine or Engine(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start:
            threading.Thread(target=engine.run_forever, name="engine", daemon=True).start()
        yield
        engine.stop()

    app = FastAPI(title="InvestAI", lifespan=lifespan, docs_url=None, redoc_url=None)

    def check(token: str | None) -> None:
        if cfg.dashboard_token and not hmac.compare_digest(token or "", cfg.dashboard_token):
            raise HTTPException(status_code=401, detail="token inválido")

    @app.get("/api/state")
    def state(x_token: str | None = Header(default=None)):
        check(x_token)
        return engine.snapshot()

    @app.get("/api/asset/{key}")
    def asset(key: str, x_token: str | None = Header(default=None)):
        check(x_token)
        try:
            return engine.asset_detail(key.upper())
        except KeyError:
            raise HTTPException(status_code=404, detail="ativo sem dados") from None

    @app.post("/api/control")
    def control(cmd: Command, x_token: str | None = Header(default=None)):
        check(x_token)
        try:
            return {"result": engine.command(cmd.action, cmd.key.upper() if cmd.key else None)}
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.post("/api/holdings")
    def add_holding(h: NewHolding, x_token: str | None = Header(default=None)):
        check(x_token)
        try:
            return engine.add_holding(h.symbol, h.kind, h.qty, h.entry, h.stop, h.target, h.note)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.delete("/api/holdings/{hid}")
    def remove_holding(hid: str, x_token: str | None = Header(default=None)):
        check(x_token)
        if not engine.remove_holding(hid):
            raise HTTPException(status_code=404, detail="posição não encontrada")
        return {"result": "ok"}

    @app.get("/")
    def index():
        return FileResponse(os.path.join(APP_DIR, "index.html"))

    @app.get("/sw.js")
    def sw():
        # só apaga o service worker antigo (quando isto era uma app instalável)
        return FileResponse(os.path.join(APP_DIR, "sw.js"), media_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=APP_DIR), name="app")
    app.state.engine = engine
    return app
