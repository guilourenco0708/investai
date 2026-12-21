"""Análise de cada ativo por regras: grátis, determinística, sem IA.

Três leituras, cada uma com o seu parecer:
  - Técnica: tendência, momento, MACD e RSI (a pontuação do screener).
  - Notícias: conta palavras positivas e negativas nas manchetes recentes.
  - Risco: volatilidade, stop por ATR, alvo e peso máximo na carteira.
Depois uma decisão junta as três: comprar, reforçar, manter, vender parte, vender ou evitar,
com zona de entrada, stop, alvo e *quando vender*.
"""
from __future__ import annotations

import time

from .config import Config
from .market import tv_rating_label
from .screener import stop_and_target, trend_broken

ACTIONS = ["buy", "add", "hold", "trim", "sell", "avoid"]

POS_WORDS = ("beat", "beats", "surge", "soar", "record", "upgrade", "raises", "rally", "growth", "approval",
             "partnership", "buyback", "outperform", "bullish", "jumps", "gains", "strong", "tops")
NEG_WORDS = ("miss", "misses", "plunge", "falls", "downgrade", "cuts", "lawsuit", "probe", "hack",
             "ban", "recall", "bearish", "slump", "drops", "weak", "fraud", "sec charges", "layoffs", "sinks")


def _stance(score: float) -> str:
    return "bullish" if score > 20 else "bearish" if score < -20 else "neutral"


def _first_upper(t: str) -> str:
    return t[:1].upper() + t[1:]


def _fmt(x: float) -> str:
    return f"{x:,.0f}" if x >= 100 else f"{x:.4g}"


def analyze_asset(ctx: dict, cfg: Config) -> dict:
    """Devolve {t, price, analysts{technical,news,risk}, manager}."""
    ind, px, q = ctx["indicators"], ctx["price"], ctx["quant_score"]
    pos = ctx.get("position")

    # --- técnica
    tech_score = int((q - 50) * 2)
    technical = {"stance": _stance(tech_score), "score": tech_score,
                 "confidence": round(min(1.0, abs(tech_score) / 100 + 0.3), 2),
                 "summary": f"Pontuação técnica {q:.0f}/100." + (
                     f" Resumo técnico da TradingView: {tv_rating_label(ind['tv_rating'])} "
                     f"(médias móveis: {tv_rating_label(ind.get('tv_ma'))}, osciladores: {tv_rating_label(ind.get('tv_osc'))})."
                     if ind.get("tv_rating") is not None else ""),
                 "points": ctx.get("reasons", [])[:4]}

    # --- notícias
    news_items = ctx.get("news", [])
    pos_hits = neg_hits = 0
    for n in news_items:
        t = f" {n['title'].lower()} "
        pos_hits += sum(f" {w}" in t for w in POS_WORDS)
        neg_hits += sum(f" {w}" in t for w in NEG_WORDS)
    ns = int(max(-100, min(100, (pos_hits - neg_hits) * 20)))
    news = {"stance": _stance(ns), "score": ns, "confidence": 0.3 if news_items else 0.1,
            "summary": (f"{len(news_items)} manchetes recentes: {pos_hits} sinais positivos, {neg_hits} negativos."
                        if news_items else "Sem manchetes recentes."),
            "points": [n["title"] for n in news_items[:3]]}

    # --- risco
    stop, target = stop_and_target(px, ind, cfg)
    if pos and pos.get("stop") and pos["stop"] < px:
        stop = max(stop, pos["stop"])
    vol = ind.get("vol_30d") or 0.3
    level = "high" if vol > 0.8 else "medium" if vol > 0.35 else "low"
    risk = {"risk_level": level, "stop_loss": stop, "take_profit": target,
            "max_position_pct": {"low": 0.15, "medium": 0.10, "high": 0.05}[level], "confidence": 0.5,
            "summary": f"Volatilidade anual de {vol * 100:.0f}%. Stop a {cfg.atr_stop_mult:g}× ATR abaixo do preço, "
                       f"alvo com risco/retorno de {cfg.reward_risk:g}:1.",
            "points": []}

    # --- decisão
    combo = 0.7 * tech_score + 0.3 * ns
    rsi = ind.get("rsi") or 50
    above_sma50 = not ind.get("sma50") or px > ind["sma50"]
    if pos:
        pnl = pos.get("pnl_pct") or 0
        if trend_broken(ind) and q < cfg.exit_score:
            action, why = "sell", "A tendência partiu: abaixo da média de 50 dias com MACD negativo."
        elif rsi > 78 and pnl > 0.15:
            action, why = "trim", f"Subida esticada (RSI {rsi:.0f}) com {pnl:.0%} de lucro: realizar parte."
        elif q >= cfg.buy_score + 10 and combo > 25:
            action, why = "add", "Tendência e momento fortes: dá para reforçar em recuos."
        else:
            action, why = "hold", "Sem sinal de saída: manter e deixar o stop proteger."
    elif q >= cfg.buy_score and combo > 15 and not above_sma50:
        action, why = "hold", "Bom no longo prazo, mas abaixo da média de 50 dias: esperar que a recupere."
    elif q >= cfg.buy_score and combo > 15:
        action, why = "buy", "Tendência positiva com bom momento e risco controlado."
    elif q < cfg.exit_score:
        action, why = "avoid", "Tendência e momento fracos: esperar por uma base."
    else:
        action, why = "hold", "Sem vantagem clara agora: esperar por um sinal melhor."
    if rsi > 75 and action == "buy":
        why += f" Atenção: RSI {rsi:.0f}, melhor entrar num recuo."

    entry_low = max(stop * 1.01, px * 0.97) if action in ("buy", "add") else px * 0.98
    manager = {
        "action": action,
        "confidence": round(min(0.9, 0.35 + abs(combo) / 150), 2),
        "horizon": "medium",
        "entry_low": min(entry_low, px), "entry_high": px * 1.01,
        "stop_loss": stop, "take_profit": target,
        "sell_when": (f"Vende tudo se fechar abaixo de {_fmt(stop)} USD. Ao chegar a {_fmt(target)} USD vende metade "
                      f"e sobe o stop para o preço de entrada. Vende também se a tendência partir "
                      f"(abaixo da média de 50 dias com MACD negativo)."),
        "thesis": why + " " + _first_upper("; ".join(ctx.get("reasons", [])[:2])) + ".",
        "risks": [f"Risco {({'low': 'baixo', 'medium': 'médio', 'high': 'alto'})[level]} (volatilidade {vol * 100:.0f}%)."],
    }
    return {"t": time.time(), "price": px, "analysts": {"technical": technical, "news": news, "risk": risk},
            "manager": manager}
