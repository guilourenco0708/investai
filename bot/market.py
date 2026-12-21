"""Dados de mercado públicos, sem chave:

- Ações: Yahoo Finance (gráfico diário, preço atual, horário da bolsa, notícias RSS).
- Cripto: Binance (mirror público de dados de mercado), com Yahoo como alternativa.

Os ativos são identificados por uma "key": ações pelo ticker do Yahoo (AAPL, EDP.LS),
cripto por BASE-USD (BTC-USD), para nunca colidirem.
"""
from __future__ import annotations

import logging
import threading
import time
from email.utils import parsedate_to_datetime

import requests
from defusedxml import ElementTree

log = logging.getLogger("market")

UA = {"User-Agent": "Mozilla/5.0 (compatible; investai/1.0)"}
YAHOO = "https://query1.finance.yahoo.com"
# Ações/ETFs tokenizados na Binance têm o ticker + "B" (NVDAB, SOXLB): não são cripto.
TOKENIZED_EXTRA = {"SOXL", "TQQQ", "SQQQ", "QQQ", "SPY", "MSTR", "HOOD", "CRCL", "GLD", "SLV", "IWM", "ARKK"}
STABLES = {"USDT", "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDP", "USDD", "EUR", "EURI", "AEUR",
           "PYUSD", "USDE", "USD1", "XUSD", "BFUSD", "RLUSD", "GBP", "TRY", "BRL"}
LEVERAGED_SUFFIXES = ("UP", "DOWN", "BULL", "BEAR")


def crypto_key(base: str) -> str:
    return f"{base.upper()}-USD"


def is_crypto(key: str) -> bool:
    return key.endswith("-USD")


def display(key: str) -> str:
    return key[:-4] if is_crypto(key) else key


class MarketData:
    def __init__(self, binance_base: str = "https://data-api.binance.vision", timeout: float = 15):
        self.binance = binance_base.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(UA)
        self._fx: dict[str, tuple[float, float]] = {}
        self._fx_lock = threading.Lock()
        self.binance_ok = True

    def _get(self, url: str, **params) -> requests.Response:
        r = self.session.get(url, params=params or None, timeout=self.timeout)
        r.raise_for_status()
        return r

    # ------------------------------------------------------------- Yahoo
    def yahoo_chart(self, symbol: str, rng: str = "2y", interval: str = "1d") -> dict:
        data = self._get(f"{YAHOO}/v8/finance/chart/{symbol}", range=rng, interval=interval,
                         includePrePost="false").json()
        return parse_yahoo_chart(data)

    def fx_to_usd(self, currency: str) -> float:
        """Quantos USD vale 1 unidade da moeda (cache de 1 h)."""
        cur = (currency or "USD").strip()
        if cur.upper() == "USD":
            return 1.0
        pence = cur in ("GBp", "GBX", "ILA", "ZAc")
        base = {"GBp": "GBP", "GBX": "GBP", "ILA": "ILS", "ZAc": "ZAR"}.get(cur, cur.upper())
        with self._fx_lock:
            hit = self._fx.get(base)
        if hit and time.time() - hit[1] < 3600:
            rate = hit[0]
        else:
            rate = self.yahoo_chart(f"{base}USD=X", rng="5d")["price"]
            with self._fx_lock:
                self._fx[base] = (rate, time.time())
        return rate / 100 if pence else rate

    def news(self, key: str, limit: int = 8) -> list[dict]:
        r = self._get("https://feeds.finance.yahoo.com/rss/2.0/headline", s=key, region="US", lang="en-US")
        return parse_rss(r.content, limit)

    # ------------------------------------------------------------ Binance
    def binance_top(self, n: int, stock_tickers: list[str] | None = None) -> list[dict]:
        """As N moedas com mais volume em USDT, sem stablecoins, tokens alavancados nem ações tokenizadas."""
        rows = self._get(f"{self.binance}/api/v3/ticker/24hr").json()
        return top_binance_rows(rows, n, stock_tickers)

    def binance_klines(self, base: str, limit: int = 400) -> list[dict]:
        rows = self._get(f"{self.binance}/api/v3/klines", symbol=f"{base}USDT", interval="1d", limit=limit).json()
        return [{"t": int(k[0]) // 1000, "o": float(k[1]), "h": float(k[2]), "l": float(k[3]),
                 "c": float(k[4]), "v": float(k[7])} for k in rows]

    # ----------------------------------------------------------- unificado
    def history(self, key: str) -> dict:
        """Velas diárias + preço atual em USD, com nome, moeda e estado da bolsa."""
        if is_crypto(key):
            base = display(key)
            if self.binance_ok:
                try:
                    candles = self.binance_klines(base)
                    if candles:
                        return {"key": key, "name": base, "currency": "USD", "candles": candles,
                                "price": candles[-1]["c"], "market_open": True, "source": "binance"}
                except requests.HTTPError as e:
                    # 451 = Binance indisponível na tua região: passa a usar só o Yahoo
                    if e.response is not None and e.response.status_code in (403, 451):
                        self.binance_ok = False
                    if e.response is None or e.response.status_code != 400:  # 400 = par não existe
                        log.warning("Binance %s: %s", base, e)
                except requests.RequestException as e:
                    log.warning("Binance %s: %s", base, e)
            h = self.yahoo_chart(key)
            h.update(key=key, name=base, market_open=True, source="yahoo")
            return h
        h = self.yahoo_chart(key)
        rate = self.fx_to_usd(h["currency"])
        if rate != 1.0:
            for c in h["candles"]:
                for f in ("o", "h", "l", "c"):
                    c[f] *= rate
            h["price"] *= rate
        h.update(key=key, source="yahoo")
        return h


# ---------------------------------------------------------------- parsers
def parse_yahoo_chart(data: dict) -> dict:
    res = (data.get("chart") or {}).get("result") or []
    if not res:
        err = (data.get("chart") or {}).get("error") or {}
        raise ValueError(err.get("description") or "sem dados no Yahoo")
    r = res[0]
    meta = r.get("meta") or {}
    q = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    candles = []
    for i, t in enumerate(r.get("timestamp") or []):
        try:
            o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        except (KeyError, IndexError):
            continue
        if None in (o, h, l, c):
            continue
        candles.append({"t": int(t), "o": float(o), "h": float(h), "l": float(l), "c": float(c),
                        "v": float((q.get("volume") or [0] * (i + 1))[i] or 0)})
    price = meta.get("regularMarketPrice") or (candles[-1]["c"] if candles else None)
    if not price:
        raise ValueError("sem preço no Yahoo")
    period = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    now = time.time()
    market_open = bool(period) and period.get("start", 0) <= now < period.get("end", 0)
    return {"price": float(price), "candles": candles, "currency": meta.get("currency") or "USD",
            "name": meta.get("longName") or meta.get("shortName") or meta.get("symbol", ""),
            "exchange": meta.get("fullExchangeName") or meta.get("exchangeName", ""),
            "market_open": market_open}


def top_binance_rows(rows: list[dict], n: int, stock_tickers: list[str] | None = None) -> list[dict]:
    tokenized = TOKENIZED_EXTRA | {t.upper() for t in (stock_tickers or [])}
    out = []
    for r in rows:
        sym = r.get("symbol", "")
        if not sym.endswith("USDT"):
            continue
        base = sym[:-4]
        if base in STABLES or any(base.endswith(s) and len(base) > len(s) for s in LEVERAGED_SUFFIXES):
            continue
        if base.endswith("B") and base[:-1] in tokenized:
            continue
        try:
            qv = float(r.get("quoteVolume") or 0)
            if qv <= 0 or float(r.get("lastPrice") or 0) <= 0:
                continue
        except ValueError:
            continue
        out.append({"base": base, "quote_volume": qv, "change_pct": float(r.get("priceChangePercent") or 0)})
    out.sort(key=lambda x: -x["quote_volume"])
    return out[:n]


def parse_rss(xml: bytes, limit: int = 8) -> list[dict]:
    root = ElementTree.fromstring(xml)
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        ts = None
        pub = it.findtext("pubDate")
        if pub:
            try:
                ts = parsedate_to_datetime(pub).timestamp()
            except (TypeError, ValueError):
                ts = None
        items.append({"title": title, "link": (it.findtext("link") or "").strip(), "t": ts,
                      "summary": (it.findtext("description") or "").strip()[:300]})
        if len(items) >= limit:
            break
    return items
