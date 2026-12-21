"""Modo site: uma ronda completa e exporta tudo para ficheiros JSON estáticos.

Usado pelo GitHub Actions (a cada 10 min) para publicar o site no GitHub Pages:
  python -m bot --once --out _site/data

O estado (carteira simulada, análises, histórico) fica em DATA_DIR entre rondas.
As tuas posições reais (registadas pelo Telegram) ficam cifradas em holdings.enc com o
segredo HOLDINGS_KEY: nunca ficam legíveis no repositório nem no site público.
"""
from __future__ import annotations

import json
import os
import re
import time

from .config import Config
from . import vault
from .analysis import analyze_asset
from .engine import Engine
from .telegram_bot import TelegramCommands, commands_path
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


def run_once(cfg: Config, out_dir: str, engine: Engine | None = None, interval_minutes: int = 10,
             holdings_key: str | None = None) -> dict:
    key = holdings_key if holdings_key is not None else os.environ.get("HOLDINGS_KEY", "")
    enc_path = os.path.join(cfg.data_dir, "holdings.enc")
    plain_path = os.path.join(cfg.data_dir, "holdings.json")
    os.makedirs(cfg.data_dir, exist_ok=True)
    if key:  # decifra as tuas posições para esta ronda
        with open(plain_path, "w", encoding="utf-8") as f:
            json.dump(vault.load(enc_path, key), f)
    elif os.path.exists(plain_path):
        os.remove(plain_path)  # sem chave, nunca guardar posições em claro

    eng = engine or Engine(cfg)
    if engine is not None and key:
        eng.holdings.items = vault.load(enc_path, key)
    eng.notifier.sync = True              # o processo termina logo a seguir: envia já
    tg = TelegramCommands(eng, commands_path(cfg.data_dir))
    tg.can_store = bool(key)
    try:
        eng.refresh_universe()
        eng.tick()                        # preços, indicadores
        tg.poll()                         # /comprei, /vendi, /posicoes… do teu Telegram
        eng.analysis_cycle()              # análise completa (notícias incluídas)
        eng.tick()                        # alertas das tuas posições + compras simuladas
        state = _export(eng, cfg, out_dir, interval_minutes)
    finally:
        mine = list(eng.holdings.items)
        if key:
            vault.save(enc_path, mine, key)
            if out_dir:
                os.makedirs(out_dir, exist_ok=True)
                vault.save(os.path.join(out_dir, "holdings.enc"), mine, key)
        for p in (plain_path, plain_path + ".tmp"):
            if os.path.exists(p):
                os.remove(p)
    return state


def _export(eng: Engine, cfg: Config, out_dir: str, interval_minutes: int) -> dict:
    """Exporta a versão pública: como se não tivesses posições reais."""
    mine = eng.holdings.items
    only_mine = {h["key"] for h in mine} - set(eng.paper.pos)
    eng.holdings.items = []
    try:
        for k in only_mine:  # análise sem a tua posição (não revela lucro, stop nem que a tens)
            if k in eng.assets:
                eng.analyses[k] = analyze_asset(eng.build_context(k, (eng.news.get(k) or (0, []))[1]), cfg)
        eng._save()
        state = eng.snapshot()
        details = {k: eng.asset_detail(k) for k in list(eng.assets)}
    finally:
        eng.holdings.items = mine
    now = time.time()
    state["site"] = {"generated": now, "next": now + interval_minutes * 60,
                     "repo": os.environ.get("GITHUB_REPOSITORY", ""), "interval_minutes": interval_minutes}
    state["analysis"]["next_cycle"] = now + interval_minutes * 60
    state["settings"]["analysis_minutes"] = interval_minutes
    state["settings"]["poll_seconds"] = interval_minutes * 60
    state["events"] = [e for e in state["events"] if not e.get("private")]
    # o que o site precisa para vigiar no browser as posições que lá registas
    for r in state["signals"]:
        ind = eng.assets[r["key"]]["ind"]
        r["atr"] = ind.get("atr")
        r["trend_broken"] = trend_broken(ind)
    state["settings"].update(atr_trail_mult=cfg.atr_trail_mult, exit_score=cfg.exit_score,
                             atr_stop_mult=cfg.atr_stop_mult, reward_risk=cfg.reward_risk)
    state["holdings"] = []
    state["alerts"] = [a for a in state["alerts"] if a["owner"] != "tua"]

    os.makedirs(os.path.join(out_dir, "asset"), exist_ok=True)
    _dump(os.path.join(out_dir, "state.json"), _clean(state))
    for key, d in details.items():
        d["position"] = d["position"] if (d.get("position") or {}).get("source") == "simulada" else None
        _dump(os.path.join(out_dir, "asset", asset_file(key) + ".json"), _clean(d))
    return state
