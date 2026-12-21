"""Comandos do bot do Telegram: registas as tuas posições reais por mensagem.

  /comprei AAPL 5 250            comprei 5 AAPL a 250 € (EUR por omissão; "$" ou "usd" para dólares)
  /comprei BTC 0,01 95000 stop 88000 alvo 120000
  /vendi AAPL                    já vendi tudo     /vendi AAPL 2   vendi só 2
  /posicoes                      as tuas posições, com stop, alvo e recomendação
  /sinais                        as melhores compras agora
  /ajuda

Só aceita mensagens do teu chat (TELEGRAM_CHAT_ID). No modo site o GitHub lê as mensagens
a cada ronda (10 min), por isso a resposta chega na ronda seguinte.
"""
from __future__ import annotations

import json
import logging
import os
import re

import requests

from .market import crypto_key, display, is_crypto, stock_key

log = logging.getLogger("telegram")

ACTION_PT = {"buy": "comprar", "add": "reforçar", "hold": "manter", "trim": "vender parte",
             "sell": "VENDER", "avoid": "evitar"}
HELP = (
    "📒 Comandos do InvestAI\n\n"
    "/comprei AAPL 5 250 — comprei 5 AAPL a 250 €\n"
    "/comprei BTC 0,01 95000 stop 88000 alvo 120000\n"
    "   (preços em euros; junta $ ou usd para dólares)\n"
    "/vendi AAPL — já vendi tudo · /vendi AAPL 2 — vendi 2\n"
    "/posicoes — as tuas posições e quando vender\n"
    "/sinais — as melhores compras agora\n\n"
    "Ações europeias: EURONEXT:EDP, XETR:SAP. Respondo na próxima ronda (até ~10 min)."
)


def _num(tok: str) -> float | None:
    t = tok.replace("€", "").replace("$", "").replace(" ", "")
    if t.count(",") == 1 and t.count(".") == 0:
        t = t.replace(",", ".")
    else:
        t = t.replace(",", "")
    try:
        v = float(t)
    except ValueError:
        return None
    return v if v > 0 else None


def parse_buy(args: list[str]) -> dict:
    """['AAPL', '5', '250', 'stop', '240', '$'] → {sym, qty, price, stop, target, currency}."""
    if len(args) < 3:
        raise ValueError("faltam dados. Exemplo: /comprei AAPL 5 250")
    low = [a.lower() for a in args]
    currency = "USD" if any("$" in a or a in ("usd", "dolares", "dólares") for a in low) else "EUR"
    sym = args[0].upper()
    if not re.fullmatch(r"[A-Z0-9.:_=^-]{1,24}", sym):
        raise ValueError("símbolo inválido")
    qty, price = _num(args[1]), _num(args[2])
    if not qty or not price:
        raise ValueError("quantidade e preço têm de ser números maiores que zero. Exemplo: /comprei AAPL 5 250")
    extra: dict[str, float | None] = {"stop": None, "alvo": None}
    for i, a in enumerate(low[3:], start=3):
        if a in extra and i + 1 < len(args):
            extra[a] = _num(args[i + 1])
    if extra["stop"] and extra["stop"] >= price:
        raise ValueError("o stop tem de ficar abaixo do preço de compra")
    if extra["alvo"] and extra["alvo"] <= price:
        raise ValueError("o alvo tem de ficar acima do preço de compra")
    return {"sym": sym, "qty": qty, "price": price, "stop": extra["stop"], "target": extra["alvo"], "currency": currency}


class TelegramCommands:
    def __init__(self, engine, state_path: str):
        self.eng = engine
        self.cfg = engine.cfg
        self.path = state_path
        self.enabled = bool(self.cfg.telegram_token and self.cfg.telegram_chat_id)
        self.can_store = True   # no modo site só com o segredo HOLDINGS_KEY (para cifrar)
        try:
            with open(state_path, encoding="utf-8") as f:
                self.offset = int(json.load(f).get("offset", 0))
        except (OSError, ValueError):
            self.offset = 0

    # ------------------------------------------------------------ Telegram
    def fetch(self) -> list[dict]:
        r = requests.get(f"https://api.telegram.org/bot{self.cfg.telegram_token}/getUpdates",
                         params={"offset": self.offset, "timeout": 0, "allowed_updates": '["message"]'}, timeout=15)
        r.raise_for_status()
        return r.json().get("result") or []

    def _save(self) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"offset": self.offset}, f)

    def poll(self) -> int:
        """Lê as mensagens novas, executa os comandos e responde. Devolve quantos comandos tratou."""
        if not self.enabled:
            return 0
        try:
            updates = self.fetch()
        except requests.RequestException as e:
            log.warning("Telegram getUpdates: %s", type(e).__name__)
            return 0
        n = 0
        for u in updates:
            self.offset = max(self.offset, int(u.get("update_id", 0)) + 1)
            msg = u.get("message") or {}
            if str((msg.get("chat") or {}).get("id")) != str(self.cfg.telegram_chat_id):
                continue  # só o teu chat manda no bot
            text = (msg.get("text") or "").strip()
            if not text:
                continue
            self.eng.notifier.send(self.handle(text))
            n += 1
        self._save()
        return n

    # ------------------------------------------------------------- comandos
    def handle(self, text: str) -> str:
        parts = text.split()
        cmd = parts[0].lower().split("@")[0].lstrip("/")
        args = parts[1:]
        try:
            if cmd in ("comprei", "compra", "buy"):
                return self.buy(args)
            if cmd in ("vendi", "venda", "sell"):
                return self.sell(args)
            if cmd in ("posicoes", "posições", "posicao", "carteira"):
                return self.positions()
            if cmd in ("sinais", "comprar", "top"):
                return self.signals()
            return HELP
        except ValueError as e:
            return f"⚠️ {e}"

    def _eurusd(self) -> float:
        if not self.eng.eurusd:
            try:
                self.eng.eurusd = self.eng.market.fx_to_usd("EUR")
            except Exception:  # noqa: BLE001
                pass
        return self.eng.eurusd or 0.0

    def _money(self, usd: float | None) -> str:
        if usd is None:
            return "—"
        r = self._eurusd()
        v, sym = (usd / r, "€") if r else (usd, "$")
        d = 0 if v >= 1000 else 2 if v >= 1 else 6
        return f"{v:,.{d}f} {sym}".replace(",", " ").replace(".", ",")

    def _resolve(self, sym: str) -> tuple[str, str]:
        """Ação ou cripto? Procura nos ativos que o bot acompanha."""
        if sym.endswith("-USD"):
            return crypto_key(sym[:-4]), "crypto"
        sk, ck = stock_key(sym), crypto_key(sym)
        if sk in self.eng.assets:
            return sk, "stock"
        if ck in self.eng.assets or sym in self.cfg.crypto_fallback or sym in self.cfg.crypto_extra:
            return ck, "crypto"
        return sk, "stock"

    def buy(self, args: list[str]) -> str:
        if not self.can_store:
            raise ValueError("falta o segredo HOLDINGS_KEY no GitHub (Settings → Secrets → Actions). "
                             "Sem ele não guardo as tuas posições, para não ficarem à vista no repositório público.")
        b = parse_buy(args)
        key, kind = self._resolve(b["sym"])
        rate = 1.0
        if b["currency"] == "EUR":
            rate = self._eurusd()
            if not rate:
                raise ValueError("não consegui o câmbio EUR/USD agora. Tenta com $ (ex.: /comprei AAPL 5 270 $)")
        usd = lambda v: v * rate if v else None  # noqa: E731
        h = self.eng.add_holding(key if kind == "stock" else display(key), kind, b["qty"], b["price"] * rate,
                                 usd(b["stop"]), usd(b["target"]), "Telegram")
        a = self.eng.assets.get(key)
        tail = (f"Preço atual {self._money(a['price'])}." if a else
                "Ainda não tenho dados deste ativo: começo a segui-lo já.")
        return (f"✅ Registado: {b['qty']:g} {display(key)} a {self._money(h['entry'])}"
                + (f" ({h['entry']:.4g} USD)" if b["currency"] == "EUR" else "") + f".\n{tail}\n"
                "Vou vigiar e aviso-te aqui quando for altura de vender.")

    def sell(self, args: list[str]) -> str:
        if not args:
            raise ValueError("diz qual. Exemplo: /vendi AAPL ou /vendi AAPL 2")
        sym = args[0].upper()
        keys = {stock_key(sym), crypto_key(sym.removesuffix("-USD"))}
        mine = [h for h in self.eng.holdings.items if h["key"] in keys]
        if not mine:
            raise ValueError(f"não tens {sym} registado. Vê /posicoes")
        qty = _num(args[1]) if len(args) > 1 else None
        total = sum(h["qty"] for h in mine)
        if qty and qty < total - 1e-12:
            left = qty
            for h in mine:  # tira primeiro das posições mais antigas
                take = min(left, h["qty"])
                h["qty"] -= take
                left -= take
                if left <= 0:
                    break
            for h in [h for h in mine if h["qty"] <= 1e-12]:
                self.eng.remove_holding(h["id"])
            self.eng.holdings.save()
            return f"✅ Vendeste {qty:g} {display(mine[0]['key'])}. Ficas com {total - qty:g}."
        for h in mine:
            self.eng.remove_holding(h["id"])
        return f"✅ {display(mine[0]['key'])} removido. Deixo de vigiar esta posição."

    def positions(self) -> str:
        items = self.eng.holdings.items
        if not items:
            return "Ainda não tens posições registadas.\nExemplo: /comprei AAPL 5 250"
        lines = ["📊 As tuas posições"]
        for h in items:
            a = self.eng.assets.get(h["key"])
            sym = display(h["key"])
            if not a:
                lines.append(f"\n{sym}: {h['qty']:g} a {self._money(h['entry'])} · ainda sem dados")
                continue
            px = a["price"]
            rec = self.eng.recommendation(h["key"], True)
            lines.append(
                f"\n{sym}: {h['qty']:g} × {self._money(h['entry'])} → {self._money(px)} ({(px / h['entry'] - 1) * 100:+.1f}%)\n"
                f"   valor {self._money(h['qty'] * px)} · stop {self._money(h.get('stop'))} · alvo {self._money(h.get('target'))}\n"
                f"   recomendação: {ACTION_PT.get(rec['action'], rec['action'])}")
        return "\n".join(lines)

    def signals(self) -> str:
        s = self.eng.snapshot()
        by = {r["key"]: r for r in s["signals"]}
        rows = [by[k] for k in s["buys"] if k in by][:6]
        if not rows:
            return "Agora não há compras claras. Volta a perguntar mais tarde."
        lines = ["🟢 Melhores para comprar agora"]
        for r in rows:
            lines.append(f"\n{r['sym']} · {r['final']:.0f}/100 · {self._money(r['price'])}\n"
                         f"   stop {self._money(r['stop'])} · alvo {self._money(r['target'])}")
        return "\n".join(lines)


def commands_path(data_dir: str) -> str:
    return os.path.join(data_dir, "telegram.json")
