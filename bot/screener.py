"""Screener quantitativo: dá uma pontuação 0–100 a cada ativo com base em tendência,
momento, MACD, RSI e distância ao máximo. Corre a cada ciclo de preços, sem custos.
"""
from __future__ import annotations

import math

from .config import Config
from .market import tv_rating_label


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:+.1f}%"


def score_asset(ind: dict) -> tuple[float, list[str]]:
    px = ind["price"]
    reasons: list[str] = []
    s = 0.0

    # Tendência (0–30)
    s50, s200 = ind.get("sma50"), ind.get("sma200")
    if s50:
        if px > s50:
            s += 10
            reasons.append("acima da média de 50 dias")
        else:
            reasons.append("abaixo da média de 50 dias")
    if s200:
        if px > s200:
            s += 10
        else:
            reasons.append("abaixo da média de 200 dias")
        if s50 and s50 > s200:
            s += 10
            reasons.append("tendência de fundo positiva (50 > 200)")
    elif s50 and px > s50:
        s += 8  # histórico curto: dá parte do crédito

    # Momento ajustado ao risco (0–30)
    r3, r6 = ind.get("ret_3m"), ind.get("ret_6m")
    rs = [r for r in (r3, r6) if r is not None]
    if rs:
        m = sum(rs) / len(rs)
        vol = max(ind.get("vol_30d") or 0.3, 0.15)
        s += 15 + 15 * math.tanh(m / vol * 1.5)
        reasons.append(f"momento 3m {_pct(r3)}, 6m {_pct(r6)}")
    else:
        s += 15

    # MACD (0–15)
    h, line = ind.get("macd_hist"), ind.get("macd")
    if h is not None:
        if h > 0:
            s += 10
            reasons.append("MACD a subir")
        else:
            reasons.append("MACD a descer")
        if line is not None and line > 0:
            s += 5

    # RSI (0–15)
    r = ind.get("rsi")
    if r is not None:
        if 45 <= r <= 65:
            s += 15
        elif 65 < r <= 75 or 38 <= r < 45:
            s += 9
        elif r > 75:
            s += 2
            reasons.append(f"sobrecomprado (RSI {r:.0f})")
        elif r < 30:
            s += 5
            reasons.append(f"sobrevendido (RSI {r:.0f})")
        else:
            s += 6

    # Distância ao máximo de 52 semanas (0–10)
    dd = ind.get("drawdown")
    if dd is not None:
        if dd > -0.10:
            s += 10
            reasons.append("perto do máximo de 52 semanas")
        elif dd > -0.25:
            s += 6
        elif dd > -0.40:
            s += 3
        else:
            reasons.append(f"{_pct(dd)} abaixo do máximo")

    if (ind.get("vol_30d") or 0) > 1.2:
        s -= 5
        reasons.append("volatilidade muito alta")

    # Resumo técnico da TradingView (-1 venda forte … +1 compra forte): pesa 20%
    tv = ind.get("tv_rating")
    if tv is not None:
        s = 0.8 * s + 0.2 * (50 + 50 * max(-1.0, min(1.0, tv)))
        reasons.insert(0, f"TradingView: {tv_rating_label(tv)}")
    return max(0.0, min(100.0, s)), reasons


def quant_action(score: float, ind: dict, cfg: Config) -> str:
    if score >= cfg.buy_score:
        return "buy"
    if trend_broken(ind) and score < cfg.exit_score:
        return "sell"
    return "hold"


def trend_broken(ind: dict) -> bool:
    s50, h = ind.get("sma50"), ind.get("macd_hist")
    return bool(s50 and ind["price"] < s50 and h is not None and h < 0)


def stop_and_target(px: float, ind: dict, cfg: Config) -> tuple[float, float]:
    atr = ind.get("atr") or px * 0.04
    stop = max(px - cfg.atr_stop_mult * atr, px * 0.5)
    target = px + cfg.reward_risk * (px - stop)
    return stop, target


def final_score(quant: float, verdict: dict | None) -> float:
    """Junta a pontuação técnica com a recomendação da análise (que inclui notícias e risco), 50/50."""
    if not verdict:
        return quant
    base = {"buy": 85, "add": 75, "hold": 55, "trim": 35, "sell": 15, "avoid": 20}.get(verdict.get("action"), 50)
    conf = max(0.0, min(1.0, float(verdict.get("confidence") or 0.5)))
    v = 50 + (base - 50) * conf
    return round(0.5 * quant + 0.5 * v, 1)
