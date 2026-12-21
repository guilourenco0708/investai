"""Modo site: uma ronda completa e exporta tudo para ficheiros JSON estáticos.

Usado pelo GitHub Actions (a cada 30 min) para publicar o site no GitHub Pages:
  python -m bot --once --out _site/data

O estado (carteira simulada, análises, histórico) fica em DATA_DIR entre rondas.
"""
from __future__ import annotations

import json
import os
import re
import time

from .config import Config
from .engine import Engine
from .screener import trend_broken


def asset_file(key: str) -> str:
    """Nome de ficheiro seguro para uma key (EURONEXT:EDP → EURONEXT_EDP)."""
    return re.sub(r"[^A-Za-z0-9.-]", "_", key)


def _dump(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"), allow_nan=False, default=str)
    os.replace(tmp, path)


def _clean(x):
    """JSON estrito: NaN/inf passam a null."""
    if isinstance(x, float):
        return x if x == x and abs(x) != float("inf") else None
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    return x


def run_once(cfg: Config, out_dir: str, engine: Engine | None = None, interval_minutes: int = 30) -> dict:
    eng = engine or Engine(cfg)
    eng.notifier.sync = True              # o processo termina logo a seguir: envia já
    eng.refresh_universe()
    eng.tick()                            # preços, indicadores, regras de venda
    eng.analysis_cycle()                  # análise completa (notícias incluídas)
    eng.tick()                            # compras simuladas com a análise nova
    state = eng.snapshot()
    now = time.time()
    state["site"] = {"generated": now, "next": now + interval_minutes * 60,
                     "repo": os.environ.get("GITHUB_REPOSITORY", ""), "interval_minutes": interval_minutes}
    state["analysis"]["next_cycle"] = now + interval_minutes * 60
    state["settings"]["analysis_minutes"] = interval_minutes
    state["settings"]["poll_seconds"] = interval_minutes * 60
    # o que o site precisa para vigiar no browser as posições que lá registas
    for r in state["signals"]:
        ind = eng.assets[r["key"]]["ind"]
        r["atr"] = ind.get("atr")
        r["trend_broken"] = trend_broken(ind)
    state["settings"].update(atr_trail_mult=cfg.atr_trail_mult, exit_score=cfg.exit_score,
                             atr_stop_mult=cfg.atr_stop_mult, reward_risk=cfg.reward_risk)
    state["holdings"] = []                # as tuas posições ficam no teu browser, não no site público
    state["alerts"] = [a for a in state["alerts"] if a["owner"] != "tua"]

    os.makedirs(os.path.join(out_dir, "asset"), exist_ok=True)
    _dump(os.path.join(out_dir, "state.json"), _clean(state))
    for key in list(eng.assets):
        d = eng.asset_detail(key)
        d["position"] = d["position"] if (d.get("position") or {}).get("source") == "simulada" else None
        _dump(os.path.join(out_dir, "asset", asset_file(key) + ".json"), _clean(d))
    return state
