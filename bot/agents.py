"""Comité de agentes de IA (Claude) que analisa cada ativo.

Três analistas trabalham em paralelo, cada um com o seu papel:
  - Técnico: tendência, momento, suportes, sobrecompra/sobrevenda.
  - Notícias: lê as manchetes recentes e avalia o sentimento e os catalisadores.
  - Risco: volatilidade, onde pôr o stop, alvo realista e tamanho máximo da posição.
Depois o Gestor lê os três pareceres e decide: comprar, reforçar, manter, vender parte,
vender tudo ou evitar, com zona de entrada, stop, alvo e *quando vender*.

Sem ANTHROPIC_API_KEY (ou se o limite diário de chamadas for atingido) o comité usa
regras determinísticas com o mesmo formato, para a app funcionar sempre.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .config import Config
from .screener import stop_and_target

log = logging.getLogger("agents")

ACTIONS = ["buy", "add", "hold", "trim", "sell", "avoid"]

# Preço por milhão de tokens (entrada, saída) para estimar o custo na app.
PRICES = {
    "claude-fable-5-2": (8, 40), "claude-opus-5-5": (4, 20), "claude-opus-5": (5, 25),
    "claude-sonnet-5-5": (2, 10), "claude-sonnet-5": (2, 10), "claude-haiku-5-5": (0.10, 0.50),
}
# Modelos com fallback no servidor quando um classificador de segurança recusa o pedido.
FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}

COMMON = """Trabalhas numa equipa de análise de investimentos para um investidor particular em Portugal \
que compra ações e criptomoedas à vista (sem alavancagem e sem vendas a descoberto). \
Recebes um JSON com os dados de um ativo: preços em USD, indicadores calculados, \
pontuação de um screener quantitativo, manchetes recentes e, se existir, a posição que o investidor já tem. \
Não tens acesso a mais nada: não inventes números, notícias ou eventos que não estejam nos dados. \
Sê honesto sobre a incerteza: "manter" ou "neutro" é uma resposta válida e frequente. \
Escreve em português de Portugal, de forma curta e concreta, para alguém que lê no telemóvel."""

TECHNICAL = COMMON + """

O teu papel: ANALISTA TÉCNICO. Avalia a tendência (médias de 20/50/200 dias), o momento \
(retornos 1 semana a 1 ano, MACD), o RSI, a distância ao máximo de 52 semanas, o volume e a \
forma da série de fechos semanais. Diz se o gráfico favorece comprar agora, esperar ou sair. \
score vai de -100 (muito negativo) a +100 (muito positivo)."""

NEWS = COMMON + """

O teu papel: ANALISTA DE NOTÍCIAS E SENTIMENTO. Lê só as manchetes fornecidas (com datas). \
Identifica catalisadores (resultados, regulação, produtos, processos, macro) e se o sentimento é \
positivo, negativo ou misto. Manchetes antigas ou irrelevantes valem pouco. Se não houver notícias \
úteis, diz isso e fica neutro com confiança baixa. score vai de -100 a +100."""

RISK = COMMON + """

O teu papel: GESTOR DE RISCO. Com base no ATR, na volatilidade, nos suportes implícitos nas médias \
e na queda máxima recente, propõe: stop_loss (preço em USD abaixo do atual, onde a tese deixa de \
fazer sentido), take_profit (alvo realista em USD acima do atual), max_position_pct (fração máxima \
da carteira para este ativo, entre 0.01 e 0.2; cripto e ativos voláteis devem ter menos) e risk_level. \
Se o investidor já tiver posição, considera o preço de entrada e o lucro já acumulado."""

MANAGER = COMMON + """

O teu papel: GESTOR DE CARTEIRA. Recebes também os pareceres do analista técnico, do analista de \
notícias e do gestor de risco. Pesa-os (o técnico e o risco contam mais do que manchetes soltas) e decide:
- buy: comprar agora (só se o investidor não tem posição);
- add: reforçar uma posição existente;
- hold: manter / esperar (sem posição: ainda não é altura de entrar);
- trim: vender parte (realizar lucro ou reduzir risco);
- sell: vender tudo;
- avoid: não comprar.
Dá a zona de entrada (entry_low/entry_high em USD), stop_loss e take_profit em USD, o horizonte, \
e em sell_when escreve as condições concretas em que o investidor deve vender (ex.: "fecho diário \
abaixo de 182 USD", "se atingir 240 USD vende metade e sobe o stop para o preço de entrada"). \
thesis: 2–3 frases com a razão principal. confidence entre 0 e 1."""

_analyst_props = {
    "stance": {"type": "string", "enum": ["bullish", "neutral", "bearish"]},
    "score": {"type": "integer", "description": "-100 a 100"},
    "confidence": {"type": "number", "description": "0 a 1"},
    "summary": {"type": "string", "description": "1–2 frases"},
    "points": {"type": "array", "items": {"type": "string"}, "description": "2–4 pontos curtos"},
}
ANALYST_SCHEMA = {"type": "object", "properties": _analyst_props,
                  "required": list(_analyst_props), "additionalProperties": False}

_risk_props = {
    "risk_level": {"type": "string", "enum": ["low", "medium", "high"]},
    "stop_loss": {"type": "number"},
    "take_profit": {"type": "number"},
    "max_position_pct": {"type": "number"},
    "confidence": {"type": "number"},
    "summary": {"type": "string"},
    "points": {"type": "array", "items": {"type": "string"}},
}
RISK_SCHEMA = {"type": "object", "properties": _risk_props,
               "required": list(_risk_props), "additionalProperties": False}

_mgr_props = {
    "action": {"type": "string", "enum": ACTIONS},
    "confidence": {"type": "number"},
    "horizon": {"type": "string", "enum": ["short", "medium", "long"]},
    "entry_low": {"type": "number"},
    "entry_high": {"type": "number"},
    "stop_loss": {"type": "number"},
    "take_profit": {"type": "number"},
    "sell_when": {"type": "string"},
    "thesis": {"type": "string"},
    "risks": {"type": "array", "items": {"type": "string"}},
}
MANAGER_SCHEMA = {"type": "object", "properties": _mgr_props,
                  "required": list(_mgr_props), "additionalProperties": False}


def _clamp(x, lo, hi, default):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, x))


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class Usage:
    """Contagem de chamadas e tokens, com estimativa de custo, por dia."""

    def __init__(self):
        self.lock = threading.Lock()
        self.day = _today()
        self.calls = self.input_tokens = self.output_tokens = 0
        self.total_cost = 0.0
        self.errors = 0
        self.last_error = ""

    def _roll(self):
        if self.day != _today():
            self.day = _today()
            self.calls = self.input_tokens = self.output_tokens = 0
            self.errors = 0

    def reserve(self, limit: int) -> bool:
        with self.lock:
            self._roll()
            if self.calls >= limit:
                return False
            self.calls += 1
            return True

    def add(self, model: str, inp: int, out: int) -> None:
        pin, pout = PRICES.get(model, (4, 20))
        with self.lock:
            self.input_tokens += inp
            self.output_tokens += out
            self.total_cost += inp / 1e6 * pin + out / 1e6 * pout

    def error(self, msg: str) -> None:
        with self.lock:
            self.errors += 1
            self.last_error = msg[:300]

    def snapshot(self, model: str) -> dict:
        pin, pout = PRICES.get(model, (4, 20))
        with self.lock:
            self._roll()
            return {"day": self.day, "calls": self.calls, "input_tokens": self.input_tokens,
                    "output_tokens": self.output_tokens, "errors": self.errors, "last_error": self.last_error,
                    "cost_today": round(self.input_tokens / 1e6 * pin + self.output_tokens / 1e6 * pout, 4),
                    "cost_total": round(self.total_cost, 4)}


class AIUnavailable(Exception):
    pass


class Committee:
    def __init__(self, cfg: Config, usage: Usage | None = None):
        self.cfg = cfg
        self.usage = usage or Usage()
        self.client = None
        if cfg.ai_enabled:
            import anthropic

            self.client = anthropic.Anthropic(api_key=cfg.anthropic_api_key, max_retries=3, timeout=180)

    # ------------------------------------------------------------ Claude
    def _call(self, system: str, payload: dict, schema: dict, effort: str) -> dict:
        import anthropic

        if not self.usage.reserve(self.cfg.ai_daily_call_limit):
            raise AIUnavailable("limite diário de chamadas à IA atingido")
        model = self.cfg.ai_model
        kwargs = dict(
            model=model,
            max_tokens=16000,
            system=system,
            thinking={"type": "adaptive"},
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False, default=str)}],
        )
        try:
            if model in FALLBACK_MODELS:
                resp = self.client.beta.messages.create(
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            else:
                resp = self.client.messages.create(**kwargs)
        except anthropic.AuthenticationError as e:
            raise AIUnavailable("ANTHROPIC_API_KEY inválida") from e
        except anthropic.RateLimitError as e:
            raise AIUnavailable("limite de pedidos da API atingido; tenta mais tarde") from e
        except anthropic.APIStatusError as e:
            raise AIUnavailable(f"erro da API ({e.status_code}): {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise AIUnavailable("sem ligação à API da Anthropic") from e

        u = resp.usage
        self.usage.add(getattr(resp, "model", model), u.input_tokens or 0, u.output_tokens or 0)
        if resp.stop_reason == "refusal":
            raise AIUnavailable("o modelo recusou o pedido")
        if resp.stop_reason == "max_tokens":
            raise AIUnavailable("resposta cortada (max_tokens)")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            return json.loads(text)
        except ValueError as e:
            raise AIUnavailable("resposta da IA não é JSON válido") from e

    def _ai(self, ctx: dict) -> dict:
        with ThreadPoolExecutor(max_workers=3) as ex:
            ft = ex.submit(self._call, TECHNICAL, ctx, ANALYST_SCHEMA, self.cfg.ai_effort_analysts)
            news_ctx = {k: ctx[k] for k in ("key", "name", "kind", "price", "news", "position", "date")}
            fn = ex.submit(self._call, NEWS, news_ctx, ANALYST_SCHEMA, self.cfg.ai_effort_analysts)
            fr = ex.submit(self._call, RISK, ctx, RISK_SCHEMA, self.cfg.ai_effort_analysts)
            analysts = {"technical": ft.result(), "news": fn.result(), "risk": fr.result()}
        mgr = self._call(MANAGER, {**ctx, "analysts": analysts}, MANAGER_SCHEMA, self.cfg.ai_effort_manager)
        return {"analysts": analysts, "manager": mgr}

    # ------------------------------------------------------------ público
    def analyze(self, ctx: dict) -> dict:
        """Devolve {mode, model, t, analysts{technical,news,risk}, manager, note}."""
        note = ""
        if self.client is not None:
            try:
                out = self._ai(ctx)
                res = {"mode": "ai", "model": self.cfg.ai_model, **out}
                return self._sanitize(res, ctx)
            except AIUnavailable as e:
                note = str(e)
                self.usage.error(note)
                log.warning("IA indisponível para %s: %s", ctx["key"], note)
            except Exception as e:  # noqa: BLE001
                note = f"erro inesperado: {e}"
                self.usage.error(note)
                log.exception("Falha na IA para %s", ctx["key"])
        res = {"mode": "rules", "model": "regras", **rules_committee(ctx, self.cfg)}
        res["note"] = note or ("sem ANTHROPIC_API_KEY: análise por regras" if self.client is None else "")
        return self._sanitize(res, ctx)

    def _sanitize(self, res: dict, ctx: dict) -> dict:
        px = ctx["price"]
        held = bool(ctx.get("position"))
        m = res["manager"]
        if m.get("action") not in ACTIONS:
            m["action"] = "hold"
        if held and m["action"] == "buy":
            m["action"] = "add"
        if not held and m["action"] in ("add", "trim", "sell"):
            m["action"] = "avoid" if m["action"] != "add" else "buy"
        m["confidence"] = _clamp(m.get("confidence"), 0, 1, 0.5)
        stop, target = stop_and_target(px, ctx["indicators"], self.cfg)
        if not (0 < _clamp(m.get("stop_loss"), 0, 1e12, 0) < px):
            m["stop_loss"] = stop
        if not (_clamp(m.get("take_profit"), 0, 1e12, 0) > px):
            m["take_profit"] = target
        lo, hi = _clamp(m.get("entry_low"), 0, 1e12, px), _clamp(m.get("entry_high"), 0, 1e12, px)
        m["entry_low"], m["entry_high"] = min(lo, hi), max(lo, hi)
        for a in res["analysts"].values():
            a["confidence"] = _clamp(a.get("confidence"), 0, 1, 0.5)
            if "score" in a:
                a["score"] = int(_clamp(a.get("score"), -100, 100, 0))
        r = res["analysts"].get("risk", {})
        r["max_position_pct"] = _clamp(r.get("max_position_pct"), 0.01, 0.2, 0.1)
        res["t"] = time.time()
        res["price"] = px
        return res


# --------------------------------------------------------------- regras
POS_WORDS = ("beat", "surge", "soar", "record", "upgrade", "raises", "rally", "growth", "approval",
             "partnership", "buyback", "outperform", "bullish", "jumps", "gains", "strong")
NEG_WORDS = ("miss", "plunge", "fall", "falls", "downgrade", "cuts", "lawsuit", "probe", "hack",
             "ban", "recall", "bearish", "slump", "drops", "weak", "fraud", "sec charges", "layoffs")


def _stance(score: float) -> str:
    return "bullish" if score > 20 else "bearish" if score < -20 else "neutral"


def rules_committee(ctx: dict, cfg: Config) -> dict:
    ind, px, q = ctx["indicators"], ctx["price"], ctx["quant_score"]
    pos = ctx.get("position")

    tech_score = int((q - 50) * 2)
    technical = {"stance": _stance(tech_score), "score": tech_score, "confidence": min(1, abs(tech_score) / 100 + 0.3),
                 "summary": f"Pontuação quantitativa {q:.0f}/100.", "points": ctx.get("reasons", [])[:4]}

    pos_hits = neg_hits = 0
    for n in ctx.get("news", []):
        t = n["title"].lower()
        pos_hits += sum(w in t for w in POS_WORDS)
        neg_hits += sum(w in t for w in NEG_WORDS)
    ns = int(max(-100, min(100, (pos_hits - neg_hits) * 20)))
    news = {"stance": _stance(ns), "score": ns, "confidence": 0.3 if ctx.get("news") else 0.1,
            "summary": (f"{len(ctx.get('news', []))} manchetes: {pos_hits} sinais positivos, {neg_hits} negativos."
                        if ctx.get("news") else "Sem manchetes recentes."),
            "points": [n["title"] for n in ctx.get("news", [])[:3]]}

    stop, target = stop_and_target(px, ind, cfg)
    if pos and pos.get("stop"):
        stop = max(stop, pos["stop"])
    vol = ind.get("vol_30d") or 0.3
    level = "high" if vol > 0.8 else "medium" if vol > 0.35 else "low"
    risk = {"risk_level": level, "stop_loss": stop, "take_profit": target,
            "max_position_pct": {"low": 0.15, "medium": 0.1, "high": 0.05}[level], "confidence": 0.5,
            "summary": f"Volatilidade anual {vol * 100:.0f}%. Stop a {cfg.atr_stop_mult}× ATR.",
            "points": [f"stop {stop:.4g} USD", f"alvo {target:.4g} USD"]}

    combo = 0.7 * tech_score + 0.3 * ns
    from .screener import trend_broken

    if pos:
        if trend_broken(ind) and q < cfg.exit_score:
            action = "sell"
        elif ind.get("rsi") and ind["rsi"] > 78 and pos.get("pnl_pct", 0) > 0.15:
            action = "trim"
        elif q >= cfg.buy_score + 10:
            action = "add"
        else:
            action = "hold"
    else:
        action = "buy" if q >= cfg.buy_score and combo > 15 else "avoid" if q < cfg.exit_score else "hold"
    manager = {
        "action": action, "confidence": round(min(0.9, 0.35 + abs(combo) / 150), 2),
        "horizon": "medium", "entry_low": px * 0.98, "entry_high": px * 1.01,
        "stop_loss": stop, "take_profit": target,
        "sell_when": (f"Vende se o preço fechar abaixo de {stop:.4g} USD. Ao chegar a {target:.4g} USD "
                      f"vende metade e sobe o stop para o preço de entrada."),
        "thesis": "Decisão por regras (tendência, momento e risco), sem leitura de IA.",
        "risks": ["Análise automática sem contexto fundamental."],
    }
    return {"analysts": {"technical": technical, "news": news, "risk": risk}, "manager": manager}
