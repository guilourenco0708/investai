"""Dados de mercado públicos, sem chave:

- Ações: TradingView (scanner). Um só pedido traz preço, RSI, MACD, médias, ATR, desempenho
  e o "Resumo técnico" da TradingView para todas as ações. Câmbios e notícias também vêm daí.
- Cripto: Binance (velas diárias), com a TradingView como alternativa se a Binance estiver bloqueada.

O scanner da TradingView não é uma API oficial: é o que o site usa no "Stock Screener".
Pode mudar sem aviso, e os termos da TradingView limitam o acesso automático; o bot faz
poucos pedidos (um por ciclo para todas as ações).

Os ativos são identificados por uma "key": ações dos EUA pelo ticker (AAPL, BRK.B), outras
bolsas por BOLSA:TICKER da TradingView (EURONEXT:EDP, XETR:SAP), cripto por BASE-USD (BTC-USD).
Tickers antigos ao estilo Yahoo (EDP.LS, SAP.DE, BRK-B) são convertidos automaticamente.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger("market")

UA = {"User-Agent": "Mozilla/5.0 (compatible; investai/1.0)"}
TV_SCAN = "https://scanner.tradingview.com"
TV_NEWS = "https://news-headlines.tradingview.com/v2/headlines"
# Ações/ETFs tokenizados na Binance têm o ticker + "B" (NVDAB, SOXLB): não são cripto.
TOKENIZED_EXTRA = {"SOXL", "TQQQ", "SQQQ", "QQQ", "SPY", "MSTR", "HOOD", "CRCL", "GLD", "SLV", "IWM", "ARKK"}
STABLES = {"USDT", "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDP", "USDD", "EUR", "EURI", "AEUR",
           "PYUSD", "USDE", "USD1", "XUSD", "BFUSD", "RLUSD", "GBP", "TRY", "BRL"}
LEVERAGED_SUFFIXES = ("UP", "DOWN", "BULL", "BEAR")
US_EXCHANGES = ("NASDAQ", "NYSE", "AMEX")
# sufixos do Yahoo → bolsa na TradingView
YAHOO_SUFFIX = {"LS": "EURONEXT", "PA": "EURONEXT", "AS": "EURONEXT", "BR": "EURONEXT", "DE": "XETR",
                "F": "FWB", "L": "LSE", "MC": "BME", "MI": "MIL", "SW": "SIX", "TO": "TSX", "HK": "HKEX",
                "T": "TSE", "ST": "OMXSTO", "CO": "OMXCOP", "HE": "OMXHEX", "OL": "OSL", "VI": "VIE"}
# horário normal de cada bolsa (hora local); o resto usa 9:00–17:30
SESSIONS = {"NASDAQ": (570, 960), "NYSE": (570, 960), "AMEX": (570, 960), "TSX": (570, 960),
            "LSE": (480, 990), "TSE": (540, 930), "HKEX": (570, 960)}
TV_COLUMNS = ["name", "description", "close", "change", "RSI", "MACD.macd", "MACD.signal", "SMA20",
              "SMA50", "SMA200", "ATR", "Perf.W", "Perf.1M", "Perf.3M", "Perf.6M", "Perf.Y",
              "Volatility.M", "price_52_week_high", "volume", "average_volume_10d_calc",
              "Recommend.All", "Recommend.MA", "Recommend.Other", "exchange", "currency", "type",
              "timezone", "market_cap_basic"]


def crypto_key(base: str) -> str:
    return f"{base.upper()}-USD"


def is_crypto(key: str) -> bool:
    return key.endswith("-USD")


def display(key: str) -> str:
    if is_crypto(key):
        return key[:-4]
    return key.split(":", 1)[-1]


def stock_key(symbol: str) -> str:
    """Normaliza o que o utilizador escreve: 'edp.ls' → 'EURONEXT:EDP', 'brk-b' → 'BRK.B'."""
    s = symbol.strip().upper()
    if ":" in s:
        exch, tick = s.split(":", 1)
        return tick if exch in US_EXCHANGES else f"{exch}:{tick}"
    if "." in s:
        tick, suf = s.rsplit(".", 1)
        if suf in YAHOO_SUFFIX:
            return f"{YAHOO_SUFFIX[suf]}:{tick.replace('-', '.')}"
    return s.replace("-", ".")


def tv_candidates(key: str) -> list[str]:
    """Símbolos TradingView possíveis para uma key de ação."""
    return [key] if ":" in key else [f"{e}:{key}" for e in US_EXCHANGES]


def market_open_at(exchange: str, tz: str | None, now: float | None = None) -> bool:
    try:
        local = datetime.fromtimestamp(now or time.time(), ZoneInfo(tz or "America/New_York"))
    except Exception:  # noqa: BLE001
        return True
    if local.weekday() >= 5:
        return False
    start, end = SESSIONS.get(exchange, (540, 1050))
    minute = local.hour * 60 + local.minute
    return start <= minute < end


class MarketData:
    def __init__(self, binance_base: str = "https://data-api.binance.vision", timeout: float = 15):
        self.binance = binance_base.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(UA)
        self._fx: dict[str, tuple[float, float]] = {}
        self._fx_lock = threading.Lock()
        self._resolved: dict[str, str] = {}   # key → símbolo TradingView (NASDAQ:AAPL)
        self.binance_ok = True

    def _get(self, url: str, **params) -> requests.Response:
        r = self.session.get(url, params=params or None, timeout=self.timeout)
        r.raise_for_status()
        return r

    # -------------------------------------------------------- TradingView
    def tv_scan(self, market: str, body: dict) -> list[dict]:
        r = self.session.post(f"{TV_SCAN}/{market}/scan", json=body, timeout=self.timeout)
        r.raise_for_status()
        return r.json().get("data") or []

    def stocks(self, keys: list[str]) -> dict[str, dict]:
        """Dados e indicadores de todas as ações num só pedido. Ações sem dados ficam de fora."""
        if not keys:
            return {}
        tickers: list[str] = []
        for k in keys:
            tickers += [self._resolved[k]] if k in self._resolved else tv_candidates(k)
        rows = self.tv_scan("global", {"symbols": {"tickers": list(dict.fromkeys(tickers))}, "columns": TV_COLUMNS})
        by_key: dict[str, dict] = {}
        for row in rows:
            q = parse_tv_row(row)
            if not q:
                continue
            k = stock_key(q["tv_symbol"])
            if k not in keys:
                continue
            best = by_key.get(k)  # o mesmo ticker em várias bolsas dos EUA: fica a de mais volume
            if best is None or (q["volume_usd"] or 0) > (best["volume_usd"] or 0):
                by_key[k] = q
        out = {}
        for k, q in by_key.items():
            self._resolved[k] = q["tv_symbol"]
            try:
                rate = self.fx_to_usd(q["currency"])
            except Exception as e:  # noqa: BLE001
                log.warning("Câmbio %s: %s", q["currency"], e)
                continue
            out[k] = to_history(k, q, rate)
        return out

    def top_stocks(self, n: int) -> list[str]:
        """As N maiores empresas dos EUA por capitalização (ações comuns, bolsa principal)."""
        if n <= 0:
            return []
        rows = self.tv_scan("america", {
            "filter": [{"left": "type", "operation": "equal", "right": "stock"},
                       {"left": "is_primary", "operation": "equal", "right": True},
                       {"left": "exchange", "operation": "in_range", "right": list(US_EXCHANGES)}],
            "columns": ["name", "market_cap_basic"],
            "sort": {"sortBy": "market_cap_basic", "sortOrder": "desc"}, "range": [0, n]})
        return [stock_key(r["s"]) for r in rows if r.get("s")]

    def crypto_quote(self, base: str) -> dict:
        rows = self.tv_scan("crypto", {"symbols": {"tickers": [f"BINANCE:{base}USDT", f"CRYPTO:{base}USD"]},
                                       "columns": TV_COLUMNS})
        for row in rows:
            q = parse_tv_row(row)
            if q:
                h = to_history(crypto_key(base), q, 1.0, kind="crypto")
                h["name"] = base
                return h
        raise ValueError(f"sem dados da TradingView para {base}")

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
            rows = self.tv_scan("forex", {"symbols": {"tickers": [f"FX_IDC:{base}USD"]}, "columns": ["close"]})
            if not rows or not rows[0]["d"][0]:
                raise ValueError(f"sem câmbio {base}/USD")
            rate = float(rows[0]["d"][0])
            with self._fx_lock:
                self._fx[base] = (rate, time.time())
        return rate / 100 if pence else rate

    def tv_symbol(self, key: str) -> str:
        if is_crypto(key):
            return f"BINANCE:{display(key)}USDT"
        return self._resolved.get(key) or tv_candidates(key)[0]

    def news(self, key: str, limit: int = 8) -> list[dict]:
        r = self._get(TV_NEWS, client="web", lang="en", symbol=self.tv_symbol(key))
        return parse_tv_news(r.json(), limit)

    # ------------------------------------------------------------ Binance
    def binance_top(self, n: int, stock_tickers: list[str] | None = None) -> list[dict]:
        """As N moedas com mais volume em USDT, sem stablecoins, tokens alavancados nem ações tokenizadas."""
        rows = self._get(f"{self.binance}/api/v3/ticker/24hr").json()
        return top_binance_rows(rows, n, stock_tickers)

    def binance_klines(self, base: str, limit: int = 400) -> list[dict]:
        rows = self._get(f"{self.binance}/api/v3/klines", symbol=f"{base}USDT", interval="1d", limit=limit).json()
        return [{"t": int(k[0]) // 1000, "o": float(k[1]), "h": float(k[2]), "l": float(k[3]),
                 "c": float(k[4]), "v": float(k[7])} for k in rows]

    def history(self, key: str) -> dict:
        """Cripto: velas diárias da Binance; se a Binance falhar, indicadores da TradingView."""
        base = display(key)
        if self.binance_ok:
            try:
                candles = self.binance_klines(base)
                if candles:
                    return {"key": key, "name": base, "currency": "USD", "candles": candles,
                            "price": candles[-1]["c"], "market_open": True, "source": "binance"}
            except requests.HTTPError as e:
                # 451 = Binance indisponível na tua região: passa a usar só a TradingView
                if e.response is not None and e.response.status_code in (403, 451):
                    self.binance_ok = False
                if e.response is None or e.response.status_code != 400:  # 400 = par não existe
                    log.warning("Binance %s: %s", base, e)
            except requests.RequestException as e:
                log.warning("Binance %s: %s", base, e)
        return self.crypto_quote(base)


# ---------------------------------------------------------------- parsers
def _num(x):
    return float(x) if isinstance(x, (int, float)) and math.isfinite(x) else None


def parse_tv_row(row: dict) -> dict | None:
    """Uma linha do scanner → dicionário com nomes legíveis (valores na moeda da bolsa)."""
    d = dict(zip(TV_COLUMNS, row.get("d") or []))
    close = _num(d.get("close"))
    if not close or close <= 0:
        return None
    vol = _num(d.get("volume"))
    return {"tv_symbol": row.get("s", ""), "name": d.get("description") or d.get("name") or "",
            "ticker": d.get("name") or "", "exchange": d.get("exchange") or "", "currency": d.get("currency") or "USD",
            "type": d.get("type") or "", "timezone": d.get("timezone"), "close": close,
            "volume_usd": vol * close if vol else None, "raw": {k: d.get(k) for k in TV_COLUMNS}}


def tv_rating_label(r: float | None) -> str:
    if r is None:
        return "—"
    return ("Compra forte" if r > 0.5 else "Compra" if r > 0.1 else "Neutro" if r >= -0.1
            else "Venda" if r >= -0.5 else "Venda forte")


def tv_indicators(q: dict, rate: float = 1.0, kind: str = "stock") -> dict:
    """Indicadores da TradingView no mesmo formato de indicators.compute (preços em USD)."""
    d = q["raw"]
    usd = lambda k: (_num(d.get(k)) * rate) if _num(d.get(k)) is not None else None  # noqa: E731
    pct = lambda k: (_num(d.get(k)) / 100) if _num(d.get(k)) is not None else None  # noqa: E731
    px = q["close"] * rate
    m, sig = _num(d.get("MACD.macd")), _num(d.get("MACD.signal"))
    atr = usd("ATR")
    hi = usd("price_52_week_high")
    hi = max(hi, px) if hi else None
    # Volatility.M = amplitude diária média do último mês (%). A amplitude média é ≈ 1,6 × o
    # desvio-padrão diário, daí a conversão para volatilidade anual comparável à das velas.
    vm = _num(d.get("Volatility.M"))
    year = 365 if kind == "crypto" else 252
    vol, avg = _num(d.get("volume")), _num(d.get("average_volume_10d_calc"))
    return {
        "price": px, "sma20": usd("SMA20"), "sma50": usd("SMA50"), "sma200": usd("SMA200"),
        "rsi": _num(d.get("RSI")),
        "macd": m * rate if m is not None else None,
        "macd_signal": sig * rate if sig is not None else None,
        "macd_hist": (m - sig) * rate if m is not None and sig is not None else None,
        "atr": atr, "atr_pct": atr / px if atr and px else None,
        "ret_1d": pct("change"), "ret_1w": pct("Perf.W"), "ret_1m": pct("Perf.1M"), "ret_3m": pct("Perf.3M"),
        "ret_6m": pct("Perf.6M"), "ret_1y": pct("Perf.Y"),
        "vol_30d": vm / 100 / 1.6 * math.sqrt(year) if vm is not None else None,
        "high_52w": hi, "drawdown": px / hi - 1 if hi else None,
        "volume_ratio": vol / avg if vol and avg else None,
        "bars": None,
        "tv_rating": _num(d.get("Recommend.All")), "tv_ma": _num(d.get("Recommend.MA")),
        "tv_osc": _num(d.get("Recommend.Other")),
    }


def to_history(key: str, q: dict, rate: float, kind: str = "stock") -> dict:
    return {"key": key, "name": q["name"] or display(key), "currency": q["currency"], "candles": [],
            "price": q["close"] * rate, "ind": tv_indicators(q, rate, kind),
            "market_open": True if kind == "crypto" else market_open_at(q["exchange"], q["timezone"]),
            "exchange": q["exchange"], "tv_symbol": q["tv_symbol"], "source": "tradingview"}


def parse_tv_news(data: dict, limit: int = 8) -> list[dict]:
    items = []
    for it in (data or {}).get("items") or []:
        title = (it.get("title") or "").strip()
        if not title:
            continue
        link = it.get("link") or (f"https://www.tradingview.com{it['storyPath']}" if it.get("storyPath") else "")
        items.append({"title": title, "link": link, "t": it.get("published"), "source": it.get("source") or "",
                      "summary": ""})
        if len(items) >= limit:
            break
    return items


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
