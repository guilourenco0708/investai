"""Carteira simulada (paper), as tuas posições reais e as regras de venda.

As regras de venda correm a cada ciclo de preços, para a carteira simulada e para as
posições que registas na app:
  1. stop: o preço caiu abaixo do stop → vender tudo;
  2. trailing stop: estava em lucro e caiu X×ATR desde o máximo → vender tudo;
  3. alvo: chegou ao alvo → vender metade e subir o stop para o preço de entrada;
  4. tendência partida: abaixo da média de 50 dias, MACD negativo e pontuação baixa → vender;
  5. agentes de IA: o gestor recomenda vender/vender parte com confiança suficiente.
O stop nunca desce: só sobe à medida que o preço sobe.
"""
from __future__ import annotations

import json
import os
import time
import uuid

from .config import Config
from .market import is_crypto
from .screener import trend_broken


def _load(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path: str | None, data) -> None:
    if not path:
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


# ------------------------------------------------------------------ regras
def exit_signals(pos: dict, price: float, ind: dict, quant: float, analysis: dict | None, cfg: Config) -> list[dict]:
    out = []
    atr = ind.get("atr") or price * 0.04
    stop, target = pos.get("stop"), pos.get("target")
    entry, high = pos["entry"], max(pos.get("highest") or price, price)

    if stop and price <= stop:
        out.append({"rule": "stop", "action": "sell", "urgency": "high",
                    "msg": f"Stop atingido ({stop:.4g} USD). Vender tudo."})
    elif high >= entry + atr and price <= high - cfg.atr_trail_mult * atr and price > entry:
        out.append({"rule": "trailing", "action": "sell", "urgency": "high",
                    "msg": f"Caiu {cfg.atr_trail_mult:g}×ATR desde o máximo ({high:.4g}). Proteger o lucro: vender."})
    if target and price >= target and not pos.get("took_profit"):
        out.append({"rule": "target", "action": "trim", "urgency": "medium",
                    "msg": f"Alvo atingido ({target:.4g} USD). Vender metade e subir o stop para a entrada."})
    if trend_broken(ind) and quant < cfg.exit_score:
        out.append({"rule": "trend", "action": "sell", "urgency": "medium",
                    "msg": "Tendência partida: abaixo da média de 50 dias com MACD negativo."})
    m = (analysis or {}).get("manager") or {}
    if m.get("action") in ("sell", "trim") and m.get("confidence", 0) >= cfg.min_ai_confidence:
        who = "Agentes de IA" if analysis.get("mode") == "ai" else "Regras"
        verb = "vender tudo" if m["action"] == "sell" else "vender parte"
        out.append({"rule": "ai", "action": m["action"], "urgency": "medium",
                    "msg": f"{who} recomendam {verb} (confiança {m['confidence']:.0%}). {m.get('sell_when', '')}".strip()})
    return out


def raise_stop(pos: dict, new_stop: float | None) -> None:
    """O stop só sobe. Nunca acima do preço atual (seria venda imediata)."""
    if new_stop and new_stop > (pos.get("stop") or 0):
        pos["stop"] = new_stop


# --------------------------------------------------------------- simulada
class PaperPortfolio:
    """Carteira à vista (só compras e vendas, sem alavancagem), em USD."""

    def __init__(self, cfg: Config, path: str | None = None):
        self.cfg = cfg
        self.path = path
        s = _load(path, {}) if path else {}
        self.start_equity = s.get("start_equity", cfg.paper_start_equity)
        self.cash = s.get("cash", self.start_equity)
        self.pos: dict[str, dict] = s.get("pos", {})
        self.fees_paid = s.get("fees_paid", 0.0)
        self.realized = s.get("realized", 0.0)

    def save(self) -> None:
        _save(self.path, {"start_equity": self.start_equity, "cash": self.cash, "pos": self.pos,
                          "fees_paid": self.fees_paid, "realized": self.realized})

    def fee_rate(self, key: str) -> float:
        return self.cfg.fee_crypto if is_crypto(key) else self.cfg.fee_stock

    def value(self, prices: dict[str, float]) -> float:
        return sum(p["qty"] * prices.get(k, p["entry"]) for k, p in self.pos.items())

    def equity(self, prices: dict[str, float]) -> float:
        return self.cash + self.value(prices)

    def crypto_value(self, prices: dict[str, float]) -> float:
        return sum(p["qty"] * prices.get(k, p["entry"]) for k, p in self.pos.items() if is_crypto(k))

    def buy(self, key: str, usd: float, px: float, stop: float, target: float) -> dict:
        fee = usd * self.fee_rate(key)
        if usd + fee > self.cash + 1e-9:
            usd = self.cash / (1 + self.fee_rate(key))
            fee = usd * self.fee_rate(key)
        qty = usd / px
        p = self.pos.get(key)
        if p:
            p["entry"] = (p["qty"] * p["entry"] + qty * px) / (p["qty"] + qty)
            p["qty"] += qty
            raise_stop(p, stop)
            p["target"] = max(p.get("target") or 0, target)
        else:
            self.pos[key] = {"qty": qty, "entry": px, "opened": time.time(), "highest": px,
                             "stop": stop, "target": target, "took_profit": False}
        self.cash -= usd + fee
        self.fees_paid += fee
        return {"ok": True, "qty": qty, "px": px, "usd": usd, "fee": fee}

    def sell(self, key: str, fraction: float, px: float) -> dict:
        p = self.pos.get(key)
        if not p:
            return {"ok": False, "error": "sem posição"}
        qty = p["qty"] * max(0.0, min(1.0, fraction))
        usd = qty * px
        fee = usd * self.fee_rate(key)
        realized = qty * (px - p["entry"]) - fee
        self.cash += usd - fee
        self.fees_paid += fee
        self.realized += realized
        p["qty"] -= qty
        if p["qty"] * px < 1 or fraction >= 0.999:
            self.pos.pop(key, None)
        return {"ok": True, "qty": qty, "px": px, "usd": usd, "fee": fee, "realized": realized}

    def positions(self, prices: dict[str, float]) -> list[dict]:
        out = []
        for k, p in self.pos.items():
            px = prices.get(k, p["entry"])
            out.append({"key": k, **p, "price": px, "value": p["qty"] * px,
                        "pnl": p["qty"] * (px - p["entry"]), "pnl_pct": px / p["entry"] - 1})
        out.sort(key=lambda x: -x["value"])
        return out


# ------------------------------------------------------------ as tuas reais
class Holdings:
    """As posições que tens fora do bot (na tua corretora/exchange), registadas na app."""

    def __init__(self, path: str | None = None):
        self.path = path
        self.items: list[dict] = _load(path, []) if path else []

    def save(self) -> None:
        _save(self.path, self.items)

    def add(self, key: str, qty: float, entry: float, stop: float | None = None,
            target: float | None = None, note: str = "") -> dict:
        if qty <= 0 or entry <= 0:
            raise ValueError("quantidade e preço de entrada têm de ser positivos")
        if stop is not None and stop >= entry * 10:
            raise ValueError("stop inválido")
        h = {"id": uuid.uuid4().hex[:10], "key": key, "qty": qty, "entry": entry, "added": time.time(),
             "highest": entry, "stop": stop or None, "target": target or None, "user_stop": stop or None,
             "took_profit": False, "note": note[:200]}
        self.items.append(h)
        self.save()
        return h

    def remove(self, hid: str) -> bool:
        n = len(self.items)
        self.items = [h for h in self.items if h["id"] != hid]
        self.save()
        return len(self.items) != n

    def keys(self) -> set[str]:
        return {h["key"] for h in self.items}
