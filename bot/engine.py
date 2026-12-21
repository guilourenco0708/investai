"""Motor: dados de mercado → screener → análise → sinais, alertas e carteira simulada.

Duas threads:
  - preços (a cada POLL_SECONDS): atualiza todos os ativos, pontua-os, verifica as regras de
    venda das tuas posições e da carteira simulada, e executa as compras/vendas simuladas;
  - análise (a cada ANALYSIS_MINUTES, ou quando pedes "analisar agora"): lê as notícias e
    produz para cada ativo a recomendação, o stop, o alvo e quando vender.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import indicators
from .analysis import analyze_asset
from .config import Config
from .market import MarketData, crypto_key, display, is_crypto, stock_key, tv_rating_label
from .notifier import Notifier
from .portfolio import Holdings, PaperPortfolio, exit_signals, raise_stop
from .screener import final_score, quant_action, score_asset, stop_and_target

log = logging.getLogger("engine")

ACTION_PT = {"buy": "COMPRAR", "add": "REFORÇAR", "hold": "MANTER", "trim": "VENDER PARTE",
             "sell": "VENDER", "avoid": "EVITAR"}
CONTEXT_KEYS = ("SPY", "BTC-USD")
UNIVERSE_REFRESH = 6 * 3600
NEWS_TTL = 2 * 3600
ANALYSIS_TTL = 36 * 3600


def _now() -> float:
    return time.time()


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _f(x, sig=6):
    """Arredonda a algarismos significativos (casas decimais fixas apagavam moedas de preço minúsculo)."""
    return None if x is None else float(f"{float(x):.{sig}g}")


class Engine:
    def __init__(self, cfg: Config, market: MarketData | None = None, notifier: Notifier | None = None):
        self.cfg = cfg
        os.makedirs(cfg.data_dir, exist_ok=True)
        p = lambda name: os.path.join(cfg.data_dir, name)  # noqa: E731
        self.market = market or MarketData(cfg.binance_base)
        self.notifier = notifier or Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        self.paper = PaperPortfolio(cfg, p("paper.json"))
        self.holdings = Holdings(p("holdings.json"))

        self.lock = threading.RLock()
        self.paused = False
        self.universe: list[str] = []
        self.universe_updated = 0.0
        self.assets: dict[str, dict] = {}
        self.candles: dict[str, list] = {}
        self.context: dict[str, dict] = {}
        self.analyses: dict[str, dict] = {}
        self.news: dict[str, tuple[float, list]] = {}
        self.alerts: list[dict] = []
        self.sent: dict[str, str] = {}
        self.events: deque = deque(maxlen=200)
        self.trades: deque = deque(maxlen=300)
        self.equity_history: deque = deque(maxlen=6000)
        self.eurusd = 0.0
        self.day = _today()
        self.day_start_equity: float | None = None
        self.last_tick = 0.0
        self.last_error = ""
        self.last_cycle = 0.0
        self.running = False
        self.current = ""
        self.queue: deque = deque()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._paths = {"analyses": p("analyses.json"), "history": p("history.json")}
        self._load()
        self._migrate_keys()

    # ------------------------------------------------------------- persistência
    def _load(self) -> None:
        for name, attr in (("analyses", "analyses"),):
            try:
                with open(self._paths[name], encoding="utf-8") as f:
                    setattr(self, attr, json.load(f))
            except (OSError, ValueError):
                pass
        try:
            with open(self._paths["history"], encoding="utf-8") as f:
                h = json.load(f)
            self.equity_history.extend(h.get("equity", []))
            self.trades.extend(h.get("trades", []))
            self.sent = h.get("sent", {})
            self.last_cycle = h.get("last_cycle", 0.0)
        except (OSError, ValueError):
            pass

    def _migrate_keys(self) -> None:
        """Tickers antigos ao estilo Yahoo (EDP.LS, BRK-B) passam ao formato da TradingView."""
        for h in self.holdings.items:
            if not is_crypto(h["key"]):
                h["key"] = stock_key(h["key"])
        for k in [k for k in self.paper.pos if not is_crypto(k) and stock_key(k) != k]:
            self.paper.pos[stock_key(k)] = self.paper.pos.pop(k)

    def _save(self) -> None:
        def dump(path, data):
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, path)

        with self.lock:
            dump(self._paths["analyses"], self.analyses)
            dump(self._paths["history"], {"equity": list(self.equity_history), "trades": list(self.trades),
                                          "sent": self.sent, "last_cycle": self.last_cycle})
            self.paper.save()
            self.holdings.save()

    # ------------------------------------------------------------------- util
    def event(self, level: str, msg: str, key: str | None = None, private: bool = False) -> None:
        """private=True: diz respeito às tuas posições reais (o site público não o mostra)."""
        getattr(log, "warning" if level == "warn" else "info", log.info)(msg)
        with self.lock:
            self.events.appendleft({"t": _now(), "level": level, "msg": msg, "key": key, "private": private})

    def notify_once(self, dedupe: str, text: str) -> bool:
        """Envia no máximo um alerta por dia para cada (dono, ativo, regra)."""
        with self.lock:
            if self.sent.get(dedupe) == _today():
                return False
            self.sent[dedupe] = _today()
            if len(self.sent) > 2000:
                self.sent = {k: v for k, v in self.sent.items() if v == _today()}
        self.notifier.send(text)
        return True

    # ---------------------------------------------------------------- universo
    def refresh_universe(self) -> None:
        cfg = self.cfg
        stocks = [stock_key(s) for s in cfg.stocks]
        if cfg.stocks_top_n > 0:
            try:
                stocks += self.market.top_stocks(cfg.stocks_top_n)
            except Exception as e:  # noqa: BLE001
                log.warning("Ranking TradingView: %s", e)
                self.event("warn", "Não consegui ler o ranking de ações da TradingView; uso só a tua lista.")
        crypto: list[str] = []
        if cfg.crypto_top_n > 0:
            try:
                crypto = [r["base"] for r in self.market.binance_top(cfg.crypto_top_n, [display(s) for s in stocks])]
            except Exception as e:  # noqa: BLE001
                log.warning("Ranking Binance: %s", e)
                self.event("warn", "Não consegui ler o ranking da Binance; uso a lista fixa de cripto.")
                crypto = cfg.crypto_fallback[: cfg.crypto_top_n]
        crypto += cfg.crypto_extra
        keys = list(dict.fromkeys(stocks + [crypto_key(c) for c in crypto]))
        keys += [h["key"] for h in self.holdings.items] + list(self.paper.pos)
        blocked = {stock_key(b) for b in cfg.blocklist} | {crypto_key(b) for b in cfg.blocklist}
        keys = [k for k in dict.fromkeys(keys) if k not in blocked]
        with self.lock:
            self.universe = keys
            self.universe_updated = _now()
        self.event("info", f"Universo: {sum(not is_crypto(k) for k in keys)} ações e {sum(is_crypto(k) for k in keys)} criptomoedas.")

    def _ensure_in_universe(self, key: str) -> None:
        with self.lock:
            if key not in self.universe:
                self.universe.append(key)

    # ------------------------------------------------------------------- dados
    def _fetch(self, key: str) -> tuple[str, dict | None, str]:
        try:
            return key, self.market.history(key), ""
        except Exception as e:  # noqa: BLE001
            log.warning("Dados de %s: %s", key, e)
            return key, None, type(e).__name__

    def _stocks(self, keys: list[str]) -> list[tuple[str, dict | None, str]]:
        """Todas as ações num só pedido à TradingView."""
        if not keys:
            return []
        try:
            got = self.market.stocks(keys)
        except Exception as e:  # noqa: BLE001
            log.warning("TradingView: %s", e)
            return [(k, None, type(e).__name__) for k in keys]
        return [(k, got.get(k), "" if k in got else "sem dados") for k in keys]

    def update_market(self) -> None:
        keys = list(dict.fromkeys(self.universe + list(CONTEXT_KEYS)))
        failed, young = [], []
        with ThreadPoolExecutor(max_workers=6) as ex:
            crypto = ex.map(self._fetch, [k for k in keys if is_crypto(k)])
            results = self._stocks([k for k in keys if not is_crypto(k)]) + list(crypto)
        for key, h, err in results:
            candles = (h or {}).get("candles") or []
            if h is None or (not h.get("ind") and len(candles) < 30):
                failed.append(f"{display(key)} ({err or 'histórico curto'})")
                continue
            kind = "crypto" if is_crypto(key) else "stock"
            ind = h.get("ind") or indicators.compute(candles, h["price"], kind)
            if is_crypto(key) and key not in CONTEXT_KEYS and (ind.get("vol_30d") or 0) < 0.05:
                continue  # stablecoin (preço quase fixo): nada a analisar
            if (is_crypto(key) and candles and len(candles) < self.cfg.crypto_min_days
                    and key not in self.held_keys() and key not in CONTEXT_KEYS):
                young.append(display(key))
                continue
            q, reasons = score_asset(ind)
            rec = {"key": key, "sym": display(key), "name": h.get("name") or display(key), "kind": kind,
                   "price": h["price"], "ind": ind, "quant": round(q, 1), "reasons": reasons,
                   "quant_action": quant_action(q, ind, self.cfg), "market_open": h.get("market_open", True),
                   "exchange": h.get("exchange", ""), "source": h.get("source", ""),
                   "tv_symbol": h.get("tv_symbol") or (f"BINANCE:{display(key)}USDT" if is_crypto(key) else ""),
                   "updated": _now()}
            with self.lock:
                self.candles[key] = candles[-400:]
                if key in CONTEXT_KEYS:
                    self.context[key] = rec
                if key in self.universe:
                    self.assets[key] = rec
        if young and young != getattr(self, "_young", None):
            self._young = young
            self.event("info", f"Ignorei {len(young)} cripto(s) com menos de {self.cfg.crypto_min_days} dias: {', '.join(young)}")
        if failed:
            self.event("warn", f"Sem dados para {len(failed)} ativo(s): {', '.join(failed[:6])}")
        try:
            self.eurusd = self.market.fx_to_usd("EUR")
        except Exception:  # noqa: BLE001
            pass

    def prices(self) -> dict[str, float]:
        with self.lock:
            return {k: a["price"] for k, a in self.assets.items()}

    # ---------------------------------------------------------------- análise
    def analysis(self, key: str) -> dict | None:
        a = self.analyses.get(key)
        if a and _now() - a.get("t", 0) < ANALYSIS_TTL:
            return a
        return None

    def recommendation(self, key: str, held: bool) -> dict:
        a = self.assets[key]
        an = self.analysis(key)
        m = (an or {}).get("manager")
        fs = final_score(a["quant"], m)
        if m:
            action, conf = m["action"], m["confidence"]
        else:
            qa = a["quant_action"]
            action = {"buy": "add" if held else "buy", "sell": "sell" if held else "avoid"}.get(qa, "hold")
            conf = None
        if held and action == "buy":
            action = "add"
        stop, target = (m["stop_loss"], m["take_profit"]) if m else stop_and_target(a["price"], a["ind"], self.cfg)
        return {"final": fs, "action": action, "confidence": conf, "stop": stop, "target": target,
                "analyzed_at": (an or {}).get("t")}

    def held_keys(self) -> set[str]:
        return self.holdings.keys() | set(self.paper.pos)

    def position_for(self, key: str) -> dict | None:
        """A posição a considerar na análise: a tua real tem prioridade sobre a simulada."""
        px = self.assets.get(key, {}).get("price")
        for h in self.holdings.items:
            if h["key"] == key:
                return {"source": "tua", "qty": h["qty"], "entry": h["entry"], "stop": h.get("stop"),
                        "target": h.get("target"), "days_held": round((_now() - h["added"]) / 86400, 1),
                        "pnl_pct": (px / h["entry"] - 1) if px else None, "highest": h.get("highest")}
        p = self.paper.pos.get(key)
        if p:
            return {"source": "simulada", "qty": p["qty"], "entry": p["entry"], "stop": p.get("stop"),
                    "target": p.get("target"), "days_held": round((_now() - p["opened"]) / 86400, 1),
                    "pnl_pct": (px / p["entry"] - 1) if px else None, "highest": p.get("highest")}
        return None

    def get_news(self, key: str) -> list[dict]:
        hit = self.news.get(key)
        if hit and _now() - hit[0] < NEWS_TTL:
            return hit[1]
        try:
            items = self.market.news(key)
        except Exception as e:  # noqa: BLE001
            log.info("Sem notícias para %s: %s", key, e)
            items = hit[1] if hit else []
        self.news[key] = (_now(), items)
        return items

    def build_context(self, key: str, news_items: list | None = None) -> dict:
        with self.lock:
            a = dict(self.assets[key])
            closes = [c["c"] for c in self.candles.get(key, [])]
            ctx_mkt = {k: {"price": _f(v["price"]), "ret_1m": _f(v["ind"]["ret_1m"]),
                           "above_sma200": bool(v["ind"]["sma200"] and v["price"] > v["ind"]["sma200"]),
                           "quant_score": v["quant"]} for k, v in self.context.items()}
        step = 7 if a["kind"] == "crypto" else 5
        weekly = [_f(x) for x in closes[::-1][::step][:26][::-1]]
        ind = {k: (_f(v) if isinstance(v, float) else v) for k, v in a["ind"].items()}
        news = [{"title": n["title"], "date": datetime.fromtimestamp(n["t"], timezone.utc).strftime("%Y-%m-%d")
                 if n.get("t") else None} for n in (self.get_news(key) if news_items is None else news_items)]
        return {"key": key, "name": a["name"], "kind": a["kind"], "date": _today(), "price": a["price"],
                "indicators": ind, "quant_score": a["quant"], "reasons": a["reasons"],
                "weekly_closes_usd": weekly, "news": news, "position": self.position_for(key),
                "market_context": {"SPY (S&P 500)": ctx_mkt.get("SPY"), "BTC": ctx_mkt.get("BTC-USD")}}

    def analyze(self, key: str, news: list | None = None) -> dict:
        ctx = self.build_context(key, news)
        res = analyze_asset(ctx, self.cfg)
        with self.lock:
            prev = (self.analyses.get(key) or {}).get("manager", {}).get("action")
            self.analyses[key] = res
        m = res["manager"]
        held = key in self.held_keys()
        rec = self.recommendation(key, held)
        sym = display(key)
        if m["action"] != prev and (prev or m["action"] in ("buy", "trim", "sell")):
            self.event("analysis", f"{sym}: {ACTION_PT[m['action']]} ({m['confidence']:.0%}). {m.get('thesis', '')[:160]}", key,
                       private=key in self.holdings.keys())
        if (not held and m["action"] == "buy" and rec["final"] >= self.cfg.buy_score
                and m["confidence"] >= self.cfg.min_confidence):
            self.notify_once(f"buy:{key}", (
                f"🟢 Oportunidade: COMPRAR {sym} a {ctx['price']:.4g} USD\n"
                f"Pontuação {rec['final']:.0f}/100 · confiança {m['confidence']:.0%}\n"
                f"Entrada {m['entry_low']:.4g}–{m['entry_high']:.4g} · stop {m['stop_loss']:.4g} · alvo {m['take_profit']:.4g}\n"
                f"{m.get('thesis', '')}\nQuando vender: {m.get('sell_when', '')}"))
        return res

    def analysis_cycle(self) -> None:
        """Analisa todos os ativos (os pedidos manuais e as tuas posições primeiro)."""
        with self.lock:
            held = [k for k in self.held_keys() if k in self.assets]
            keys = list(dict.fromkeys([k for k in self.queue if k in self.assets] + held + list(self.assets)))
            self.queue.clear()
            self.running = True
        if not keys:
            with self.lock:
                self.running = False
            return
        try:
            with ThreadPoolExecutor(max_workers=6) as ex:   # notícias em paralelo (cache de 2 h)
                news = dict(zip(keys, ex.map(self.get_news, keys)))
            for k in keys:
                if self._stop.is_set():
                    break
                with self.lock:
                    self.current = k
                try:
                    self.analyze(k, news.get(k, []))
                except Exception as e:  # noqa: BLE001
                    self.event("error", f"Análise de {display(k)} falhou: {e}", k)
        finally:
            with self.lock:
                self.running = False
                self.current = ""
                self.last_cycle = _now()
            self._save()

    # ------------------------------------------------------------ posições
    def _check_holdings(self) -> list[dict]:
        alerts = []
        for h in self.holdings.items:
            a = self.assets.get(h["key"])
            if not a:
                continue
            px = a["price"]
            h["highest"] = max(h.get("highest") or h["entry"], px)
            an = self.analysis(h["key"])
            if not h.get("user_stop"):
                raise_stop(h, an["manager"]["stop_loss"] if an else stop_and_target(h["entry"], a["ind"], self.cfg)[0])
            if not h.get("target"):
                h["target"] = an["manager"]["take_profit"] if an else stop_and_target(h["entry"], a["ind"], self.cfg)[1]
            for s in exit_signals(h, px, a["ind"], a["quant"], an, self.cfg):
                alert = {"owner": "tua", "id": h["id"], "key": h["key"], "sym": a["sym"], **s, "price": px,
                         "pnl_pct": px / h["entry"] - 1}
                alerts.append(alert)
                emoji = "🔴" if s["action"] == "sell" else "🟠"
                self.notify_once(f"hold:{h['id']}:{s['rule']}", (
                    f"{emoji} {a['sym']} ({'vender' if s['action'] == 'sell' else 'vender parte'}) a {px:.4g} USD\n"
                    f"{s['msg']}\nResultado: {(px / h['entry'] - 1) * 100:+.1f}% desde a entrada ({h['entry']:.4g})."))
        return alerts

    def _manage_paper(self) -> list[dict]:
        alerts = []
        trading = self.cfg.mode == "paper" and not self.paused
        for key in list(self.paper.pos):
            a = self.assets.get(key)
            if not a:
                continue
            p, px = self.paper.pos[key], a["price"]
            p["highest"] = max(p.get("highest") or px, px)
            an = self.analysis(key)
            if an:
                raise_stop(p, min(an["manager"]["stop_loss"], px * 0.999))
            sigs = exit_signals(p, px, a["ind"], a["quant"], an, self.cfg)
            for s in sigs:
                alerts.append({"owner": "simulada", "id": key, "key": key, "sym": a["sym"], **s, "price": px,
                               "pnl_pct": px / p["entry"] - 1})
            if not trading or not sigs:
                continue
            if not is_crypto(key) and not a["market_open"]:
                continue  # bolsa fechada: executa na abertura
            sell = next((s for s in sigs if s["action"] == "sell"), None)
            s = sell or sigs[0]
            if sell:
                res = self.paper.sell(key, 1.0, px)
            else:
                res = self.paper.sell(key, 0.5, px)
                if key in self.paper.pos:
                    q = self.paper.pos[key]
                    q["took_profit"] = True
                    raise_stop(q, q["entry"])
            self._record(key, "sell", res, s["rule"], s["msg"])
        return alerts

    def _paper_buys(self) -> None:
        if self.cfg.mode != "paper" or self.paused:
            return
        cfg, prices = self.cfg, self.prices()
        equity = self.paper.equity(prices)
        held = self.held_keys()
        cands = []
        for key, a in self.assets.items():
            if key in self.paper.pos:
                continue
            rec = self.recommendation(key, key in held)
            an = self.analysis(key)
            if rec["action"] != "buy" or rec["final"] < cfg.buy_score:
                continue
            if not an or rec["confidence"] < cfg.min_confidence:
                continue  # só compra o que já passou pela análise completa
            if not is_crypto(key) and not a["market_open"]:
                continue
            cands.append((rec["final"], key, rec, an))
        cands.sort(reverse=True, key=lambda c: c[0])
        bought = 0
        for _, key, rec, an in cands:
            if len(self.paper.pos) >= cfg.max_positions or bought >= cfg.max_buys_per_cycle:
                break
            a = self.assets[key]
            px = a["price"]
            stop, target = rec["stop"], rec["target"]
            risk_frac = max((px - stop) / px, 0.01)
            max_pct = cfg.max_position_pct
            if an:
                max_pct = min(max_pct, an["analysts"]["risk"]["max_position_pct"])
            usd = min(equity * max_pct, equity * cfg.risk_per_trade / risk_frac, self.paper.cash * 0.98)
            if is_crypto(key):
                usd = min(usd, equity * cfg.max_crypto_pct - self.paper.crypto_value(prices))
            if usd < cfg.min_trade_usd:
                continue
            res = self.paper.buy(key, usd, px, stop, target)
            why = (an or {}).get("manager", {}).get("thesis") or ", ".join(a["reasons"][:2])
            self._record(key, "buy", res, "entrada", why)
            bought += 1

    def _record(self, key: str, side: str, res: dict, rule: str, why: str) -> None:
        sym = display(key)
        with self.lock:
            self.trades.appendleft({"t": _now(), "key": key, "sym": sym, "side": side, "qty": res.get("qty"),
                                    "px": res.get("px"), "usd": res.get("usd"), "fee": res.get("fee"),
                                    "realized": res.get("realized"), "rule": rule, "why": why[:240]})
        verb = "Compra" if side == "buy" else "Venda"
        extra = f" · resultado {res['realized']:+,.0f} USD" if res.get("realized") is not None else ""
        self.event("trade", f"[Simulada] {verb} {sym} ≈ {res.get('usd', 0):,.0f} USD{extra}", key)

    # -------------------------------------------------------------------- tick
    def tick(self) -> None:
        if not self.universe or _now() - self.universe_updated > UNIVERSE_REFRESH:
            self.refresh_universe()
        self.update_market()
        with self.lock:
            alerts = self._check_holdings() + self._manage_paper()
            self._paper_buys()
            equity = self.paper.equity(self.prices())
            if self.day != _today() or self.day_start_equity is None:
                self.day, self.day_start_equity = _today(), equity
            self.alerts = sorted(alerts, key=lambda x: (x["urgency"] != "high", x["sym"]))
            if not self.equity_history or _now() - self.equity_history[-1][0] >= 900:
                self.equity_history.append([_now(), round(equity, 2)])
            self.last_tick = _now()
            self.last_error = ""
        self._save()

    # ------------------------------------------------------------------- loops
    def run_forever(self) -> None:
        self.event("info", f"Bot iniciado em modo {self.cfg.mode.upper()}.")
        threading.Thread(target=self._analysis_loop, name="analysis", daemon=True).start()
        while not self._stop.is_set():
            started = _now()
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001
                with self.lock:
                    self.last_error = str(e)
                self.event("error", f"Erro no ciclo: {e}")
                log.exception("tick")
            if not self.last_cycle:
                self._wake.set()  # primeira ronda de análise logo após os primeiros dados
            self._stop.wait(max(5.0, self.cfg.poll_seconds - (_now() - started)))

    def _analysis_loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(60)
            self._wake.clear()
            if self._stop.is_set():
                break
            due = _now() - self.last_cycle >= self.cfg.analysis_minutes * 60
            if self.assets and (due or self.queue) and not self.paused:
                try:
                    self.analysis_cycle()
                except Exception as e:  # noqa: BLE001
                    self.event("error", f"Erro no ciclo de análise: {e}")
                    log.exception("analysis_cycle")

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    # ----------------------------------------------------------------- comandos
    def command(self, action: str, key: str | None = None) -> str:
        if action == "pause":
            self.paused = True
            self.event("warn", "Em pausa: sem compras/vendas simuladas nem novas análises.")
        elif action == "resume":
            self.paused = False
            self.event("info", "Retomado.")
        elif action == "analyze":
            if key:
                if key not in self.assets:
                    raise ValueError("ativo desconhecido ou ainda sem dados")
                self.queue.appendleft(key)
                self.event("info", f"Análise de {display(key)} pedida.", key)
            else:
                self.last_cycle = 0.0
                self.event("info", "Nova ronda de análise pedida.")
            self._wake.set()
        elif action == "close_all":
            prices = self.prices()
            with self.lock:
                for k in list(self.paper.pos):
                    if k in prices:
                        self._record(k, "sell", self.paper.sell(k, 1.0, prices[k]), "manual", "fechar tudo")
            self.paused = True
            self.event("warn", "Carteira simulada fechada e em pausa.")
        elif action == "reset_paper":
            with self.lock:
                self.paper.pos.clear()
                self.paper.cash = self.paper.start_equity = self.cfg.paper_start_equity
                self.paper.fees_paid = self.paper.realized = 0.0
                self.equity_history.clear()
                self.trades.clear()
                self.day_start_equity = None
            self.event("warn", "Carteira simulada reiniciada.")
        else:
            raise ValueError("ação desconhecida")
        return "ok"

    def add_holding(self, symbol: str, kind: str, qty: float, entry: float, stop: float | None,
                    target: float | None, note: str = "") -> dict:
        sym = symbol.strip().upper()
        if not sym or len(sym) > 24 or not all(c.isalnum() or c in ".-=^:_" for c in sym):
            raise ValueError("símbolo inválido")
        key = crypto_key(sym.removesuffix("-USD")) if kind == "crypto" else stock_key(sym)
        with self.lock:
            h = self.holdings.add(key, qty, entry, stop, target, note)
        self._ensure_in_universe(key)
        self.queue.append(key)
        self.event("info", f"Posição registada: {qty:g} {display(key)} a {entry:.4g} USD. Vou analisá-la já.", key, private=True)
        self._wake.set()
        return h

    def remove_holding(self, hid: str) -> bool:
        with self.lock:
            return self.holdings.remove(hid)

    # ---------------------------------------------------------------- snapshot
    def _row(self, key: str, held: set[str]) -> dict:
        a = self.assets[key]
        rec = self.recommendation(key, key in held)
        an = self.analysis(key)
        m = (an or {}).get("manager") or {}
        return {"key": key, "sym": a["sym"], "name": a["name"], "kind": a["kind"], "price": a["price"],
                "ret_1d": a["ind"]["ret_1d"], "ret_1m": a["ind"]["ret_1m"], "rsi": a["ind"]["rsi"],
                "quant": a["quant"], "reasons": a["reasons"][:3], "held": key in held,
                "market_open": a["market_open"], "tv_rating": a["ind"].get("tv_rating"),
                "tv_label": tv_rating_label(a["ind"].get("tv_rating")) if a["ind"].get("tv_rating") is not None else None,
                "thesis": m.get("thesis"), "sell_when": m.get("sell_when"),
                "horizon": m.get("horizon"), **rec}

    def snapshot(self) -> dict:
        with self.lock:
            prices = self.prices()
            held = self.held_keys()
            rows = [self._row(k, held) for k in self.assets]
            rows.sort(key=lambda r: -r["final"])
            equity = self.paper.equity(prices)
            positions = []
            for p in self.paper.positions(prices):
                if p["key"] in self.assets:
                    p.update(sym=display(p["key"]), kind="crypto" if is_crypto(p["key"]) else "stock",
                             **{k: v for k, v in self.recommendation(p["key"], True).items() if k in ("action", "final", "confidence")})
                positions.append(p)
            holdings = []
            for h in self.holdings.items:
                a = self.assets.get(h["key"])
                px = a["price"] if a else h["entry"]
                row = {**h, "sym": display(h["key"]), "kind": "crypto" if is_crypto(h["key"]) else "stock",
                       "name": a["name"] if a else display(h["key"]), "price": px, "value": h["qty"] * px,
                       "pnl": h["qty"] * (px - h["entry"]), "pnl_pct": px / h["entry"] - 1, "has_data": bool(a)}
                if a:
                    rec = self.recommendation(h["key"], True)
                    an = self.analysis(h["key"])
                    row.update(action=rec["action"], final=rec["final"], confidence=rec["confidence"],
                               sell_when=(an or {}).get("manager", {}).get("sell_when"),
                               thesis=(an or {}).get("manager", {}).get("thesis"))
                row["alerts"] = [x for x in self.alerts if x["owner"] == "tua" and x["id"] == h["id"]]
                holdings.append(row)
            buys = [r for r in rows if not r["held"] and r["action"] == "buy" and r["final"] >= self.cfg.buy_score]
            sells = [r for r in rows if r["held"] and r["action"] in ("sell", "trim")]
            nxt = self.last_cycle + self.cfg.analysis_minutes * 60 if self.last_cycle else None
            return {
                "mode": self.cfg.mode, "status": "paused" if self.paused else "running",
                "last_tick": self.last_tick, "last_error": self.last_error, "eurusd": self.eurusd,
                "analysis": {"running": self.running, "current": display(self.current) if self.current else "",
                             "last_cycle": self.last_cycle, "next_cycle": nxt,
                             "analyzed": sum(1 for k in self.assets if self.analysis(k)), "total": len(self.assets),
                             "buys": len(buys), "sells": len(sells)},
                "market": {k: {"price": v["price"], "ret_1d": v["ind"]["ret_1d"], "ret_1m": v["ind"]["ret_1m"],
                               "quant": v["quant"]} for k, v in self.context.items()},
                "portfolio": {"equity": equity, "cash": self.paper.cash, "start": self.paper.start_equity,
                              "pnl_total": equity - self.paper.start_equity,
                              "pnl_day": equity - (self.day_start_equity or equity),
                              "fees": self.paper.fees_paid, "realized": self.paper.realized,
                              "positions": positions},
                "holdings": holdings,
                "alerts": self.alerts,
                "signals": rows,
                "buys": [r["key"] for r in buys[:10]],
                "sells": [r["key"] for r in sells],
                "events": list(self.events)[:80],
                "trades": list(self.trades)[:100],
                "equity_history": list(self.equity_history),
                "settings": {"buy_score": self.cfg.buy_score, "min_confidence": self.cfg.min_confidence,
                             "poll_seconds": self.cfg.poll_seconds, "analysis_minutes": self.cfg.analysis_minutes,
                             "max_positions": self.cfg.max_positions, "max_position_pct": self.cfg.max_position_pct,
                             "telegram": self.notifier.enabled},
            }

    def asset_detail(self, key: str) -> dict:
        with self.lock:
            if key not in self.assets:
                raise KeyError(key)
            held = self.held_keys()
            row = self._row(key, held)
            a = self.assets[key]
            closes = [[c["t"], round(c["c"], 8)] for c in self.candles.get(key, [])[-365:]]
            an = self.analyses.get(key)
            news = (self.news.get(key) or (0, []))[1]
        return {**row, "ind": a["ind"], "exchange": a.get("exchange"), "source": a.get("source"),
                "tv_symbol": a.get("tv_symbol", ""),
                "closes": closes, "analysis": an, "news": news, "position": self.position_for(key)}
