"""Indicadores técnicos em Python puro (sem numpy), sobre velas diárias.

Uma vela é um dict {t, o, h, l, c, v} com t em segundos.
"""
from __future__ import annotations

import math


def sma(xs: list[float], n: int) -> float | None:
    if len(xs) < n or n <= 0:
        return None
    return sum(xs[-n:]) / n


def ema_series(xs: list[float], n: int) -> list[float]:
    if not xs:
        return []
    k = 2 / (n + 1)
    out = [xs[0]]
    for x in xs[1:]:
        out.append(x * k + out[-1] * (1 - k))
    return out


def rsi(xs: list[float], n: int = 14) -> float | None:
    """RSI de Wilder."""
    if len(xs) < n + 1:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = xs[i] - xs[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(xs)):
        d = xs[i] - xs[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def macd(xs: list[float], fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[float, float, float] | None:
    if len(xs) < slow + signal:
        return None
    ef, es = ema_series(xs, fast), ema_series(xs, slow)
    line = [a - b for a, b in zip(ef, es)]
    sig = ema_series(line[slow - 1:], signal)
    return line[-1], sig[-1], line[-1] - sig[-1]


def atr(candles: list[dict], n: int = 14) -> float | None:
    if len(candles) < n + 1:
        return None
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i]["h"], candles[i]["l"], candles[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    a = sum(trs[:n]) / n
    for tr in trs[n:]:
        a = (a * (n - 1) + tr) / n
    return a


def ret(xs: list[float], days: int) -> float | None:
    if len(xs) <= days or xs[-days - 1] <= 0:
        return None
    return xs[-1] / xs[-days - 1] - 1


def volatility(xs: list[float], days: int = 30, periods_per_year: int = 252) -> float | None:
    """Volatilidade anualizada dos retornos diários."""
    if len(xs) < days + 1:
        return None
    rets = [math.log(xs[i] / xs[i - 1]) for i in range(len(xs) - days, len(xs)) if xs[i - 1] > 0 and xs[i] > 0]
    if len(rets) < 2:
        return None
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(periods_per_year)


def compute(candles: list[dict], price: float | None = None, kind: str = "stock") -> dict:
    """Todos os indicadores usados pelo screener e pelos agentes."""
    closes = [c["c"] for c in candles]
    if price:
        closes = closes[:-1] + [price] if closes else [price]
    px = closes[-1] if closes else 0.0
    year = 365 if kind == "crypto" else 252
    window = closes[-year:]
    hi = max(window) if window else px
    vols = [c.get("v") or 0 for c in candles]
    v20 = sma(vols[:-1], 20) if len(vols) > 21 else None
    m = macd(closes)
    a = atr(candles)
    return {
        "price": px,
        "sma20": sma(closes, 20),
        "sma50": sma(closes, 50),
        "sma200": sma(closes, 200),
        "rsi": rsi(closes),
        "macd": m[0] if m else None,
        "macd_signal": m[1] if m else None,
        "macd_hist": m[2] if m else None,
        "atr": a,
        "atr_pct": a / px if a and px else None,
        "ret_1d": ret(closes, 1),
        "ret_1w": ret(closes, 7 if kind == "crypto" else 5),
        "ret_1m": ret(closes, 30 if kind == "crypto" else 21),
        "ret_3m": ret(closes, 90 if kind == "crypto" else 63),
        "ret_6m": ret(closes, 180 if kind == "crypto" else 126),
        "ret_1y": ret(closes, year),
        "vol_30d": volatility(closes, 30, year),
        "high_52w": hi,
        "drawdown": px / hi - 1 if hi else None,
        "volume_ratio": (vols[-1] / v20) if v20 else None,
        "bars": len(closes),
    }
