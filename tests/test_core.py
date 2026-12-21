import json
import math
import time
from types import SimpleNamespace

import pytest

from bot import indicators
from bot.agents import Committee, rules_committee
from bot.config import Config
from bot.engine import Engine
from bot.market import parse_rss, parse_yahoo_chart, top_binance_rows
from bot.portfolio import Holdings, PaperPortfolio, exit_signals, raise_stop
from bot.screener import final_score, score_asset, stop_and_target


def cfg(tmp_path=None, **kw):
    c = Config(**kw)
    if tmp_path is not None:
        c.data_dir = str(tmp_path)
    c.validate()
    return c


def series(n=300, start=100.0, drift=0.002, wiggle=0.01):
    out, px = [], start
    t0 = int(time.time()) - n * 86400
    for i in range(n):
        o = px
        px = px * (1 + drift + wiggle * math.sin(i / 3))
        out.append({"t": t0 + i * 86400, "o": o, "h": max(o, px) * 1.01, "l": min(o, px) * 0.99, "c": px, "v": 1000 + i})
    return out


# ------------------------------------------------------------- indicadores
def test_rsi_extremes_and_sma():
    up = [float(i) for i in range(1, 40)]
    assert indicators.rsi(up) == 100.0
    assert indicators.rsi(up[::-1]) < 1
    assert indicators.sma([1, 2, 3, 4], 2) == 3.5
    assert indicators.sma([1], 5) is None


def test_compute_uptrend_has_positive_signals():
    ind = indicators.compute(series(), kind="stock")
    assert ind["price"] > ind["sma50"] > ind["sma200"]
    assert ind["ret_3m"] > 0 and ind["atr"] > 0 and ind["drawdown"] <= 0


# --------------------------------------------------------------- screener
def test_uptrend_scores_higher_than_downtrend():
    up, _ = score_asset(indicators.compute(series(drift=0.003)))
    down, reasons = score_asset(indicators.compute(series(drift=-0.003)))
    assert up > 65 > 35 > down
    assert any("abaixo" in r for r in reasons)


def test_stop_below_and_target_above_price():
    c = cfg()
    ind = indicators.compute(series())
    stop, target = stop_and_target(ind["price"], ind, c)
    assert stop < ind["price"] < target
    assert target - ind["price"] == pytest.approx(c.reward_risk * (ind["price"] - stop))


def test_final_score_blends_ai():
    assert final_score(70, None) == 70
    assert final_score(70, {"action": "buy", "confidence": 1}) == pytest.approx(77.5)
    assert final_score(70, {"action": "sell", "confidence": 1}) == pytest.approx(42.5)


# ------------------------------------------------------------ regras venda
def test_exit_rules():
    c = cfg()
    ind = {"atr": 2.0, "sma50": 90, "macd_hist": 1, "price": 100}
    pos = {"entry": 100, "highest": 100, "stop": 95, "target": 120}
    assert exit_signals(pos, 94, {**ind, "price": 94}, 50, None, c)[0]["rule"] == "stop"
    rules = [s["rule"] for s in exit_signals(pos, 121, {**ind, "price": 121}, 50, None, c)]
    assert rules == ["target"]
    # em lucro, caiu 3×ATR desde o máximo → trailing
    assert exit_signals({**pos, "highest": 130}, 123, ind, 50, None, c)[0]["rule"] == "trailing"
    broken = {"atr": 2.0, "sma50": 110, "macd_hist": -1, "price": 100}
    assert [s["rule"] for s in exit_signals(pos, 100, broken, 20, None, c)] == ["trend"]
    ai = {"mode": "ai", "manager": {"action": "sell", "confidence": 0.8, "sell_when": "já"}}
    assert exit_signals(pos, 100, ind, 50, ai, c)[0]["rule"] == "ai"


def test_stop_only_rises():
    p = {"stop": 90}
    raise_stop(p, 85)
    assert p["stop"] == 90
    raise_stop(p, 95)
    assert p["stop"] == 95


# --------------------------------------------------------------- carteiras
def test_paper_roundtrip(tmp_path):
    c = cfg(fee_stock=0.0)
    pf = PaperPortfolio(c, str(tmp_path / "p.json"))
    pf.buy("AAPL", 1000, 100, 90, 120)
    assert pf.pos["AAPL"]["qty"] == pytest.approx(10)
    assert pf.equity({"AAPL": 110}) == pytest.approx(10_100)
    r = pf.sell("AAPL", 0.5, 110)
    assert r["realized"] == pytest.approx(50)
    pf.sell("AAPL", 1.0, 110)
    assert "AAPL" not in pf.pos and pf.cash == pytest.approx(10_100)
    pf.save()
    assert PaperPortfolio(c, str(tmp_path / "p.json")).cash == pytest.approx(10_100)


def test_holdings_validation(tmp_path):
    h = Holdings(str(tmp_path / "h.json"))
    item = h.add("BTC-USD", 0.1, 60_000)
    with pytest.raises(ValueError):
        h.add("AAPL", 0, 100)
    assert Holdings(str(tmp_path / "h.json")).keys() == {"BTC-USD"}
    assert h.remove(item["id"]) and not h.items


# ---------------------------------------------------------------- parsers
def test_parse_yahoo_chart_skips_nulls():
    data = {"chart": {"result": [{"meta": {"currency": "EUR", "regularMarketPrice": 5.5, "longName": "EDP",
                                           "currentTradingPeriod": {"regular": {"start": 0, "end": 1}}},
                                  "timestamp": [1, 2, 3],
                                  "indicators": {"quote": [{"open": [1, None, 3], "high": [1, 2, 3], "low": [1, 2, 3],
                                                            "close": [1, 2, 3], "volume": [10, 20, 30]}]}}], "error": None}}
    h = parse_yahoo_chart(data)
    assert len(h["candles"]) == 2 and h["price"] == 5.5 and h["currency"] == "EUR" and h["market_open"] is False
    with pytest.raises(ValueError):
        parse_yahoo_chart({"chart": {"result": None, "error": {"description": "No data found"}}})


def test_binance_top_filters_stables_and_leveraged():
    rows = [{"symbol": s, "quoteVolume": str(v), "lastPrice": "1", "priceChangePercent": "1"}
            for s, v in [("BTCUSDT", 9e9), ("USDCUSDT", 8e9), ("ETHUSDT", 5e9), ("BTCUPUSDT", 4e9),
                         ("SOLBTC", 3e9), ("NVDABUSDT", 2e9), ("BNBUSDT", 1.5e9), ("SOLUSDT", 1e9)]]
    assert [r["base"] for r in top_binance_rows(rows, 5, ["NVDA"])] == ["BTC", "ETH", "BNB", "SOL"]


def test_parse_rss():
    xml = b"""<?xml version="1.0"?><rss><channel>
      <item><title>Apple beats estimates</title><link>http://x</link><pubDate>Mon, 21 Dec 2026 10:00:00 GMT</pubDate></item>
      <item><title></title></item></channel></rss>"""
    items = parse_rss(xml)
    assert len(items) == 1 and items[0]["title"].startswith("Apple") and items[0]["t"] > 0


# ------------------------------------------------------------------ agentes
def ctx(price=100.0, position=None):
    ind = indicators.compute(series(), price, "stock")
    q, reasons = score_asset(ind)
    return {"key": "AAPL", "name": "Apple", "kind": "stock", "price": price, "date": "2026-12-21",
            "indicators": ind, "quant_score": q, "reasons": reasons, "news": [{"title": "Apple beats", "date": None}],
            "position": position, "weekly_closes_usd": [], "market_context": {}}


def test_rules_committee_without_key():
    res = Committee(cfg()).analyze(ctx())
    assert res["mode"] == "rules" and "sem ANTHROPIC_API_KEY" in res["note"]
    m = res["manager"]
    assert m["stop_loss"] < 100 < m["take_profit"]
    assert set(res["analysts"]) == {"technical", "news", "risk"}


class FakeMessages:
    def __init__(self, replies):
        self.replies, self.calls = replies, []

    def create(self, **kw):
        self.calls.append(kw)
        system = kw["system"]
        role = next(r for r in ("TÉCNICO", "NOTÍCIAS", "RISCO", "CARTEIRA") if r in system)
        text = json.dumps(self.replies[role])
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn",
                               model=kw["model"], usage=SimpleNamespace(input_tokens=1000, output_tokens=200))


def fake_committee(replies):
    c = Committee(cfg())
    msgs = FakeMessages(replies)
    c.client = SimpleNamespace(messages=msgs, beta=SimpleNamespace(messages=msgs))
    return c, msgs


ANALYST = {"stance": "bullish", "score": 140, "confidence": 0.7, "summary": "ok", "points": ["a"]}
REPLIES = {"TÉCNICO": ANALYST, "NOTÍCIAS": ANALYST,
           "RISCO": {"risk_level": "medium", "stop_loss": 90, "take_profit": 130, "max_position_pct": 0.9,
                     "confidence": 0.6, "summary": "ok", "points": []},
           "CARTEIRA": {"action": "buy", "confidence": 0.8, "horizon": "medium", "entry_low": 101, "entry_high": 98,
                        "stop_loss": 150, "take_profit": 130, "sell_when": "abaixo de 90", "thesis": "boa", "risks": []}}


def test_ai_committee_calls_four_agents_and_sanitizes():
    c, msgs = fake_committee(REPLIES)
    res = c.analyze(ctx())
    assert res["mode"] == "ai" and len(msgs.calls) == 4
    call = msgs.calls[-1]
    assert call["model"] == "claude-opus-5-5" and call["fallbacks"] == "default"
    assert call["output_config"]["effort"] == "medium" and call["output_config"]["format"]["type"] == "json_schema"
    assert "analysts" in json.loads(call["messages"][0]["content"])
    m = res["manager"]
    assert m["stop_loss"] < 100            # stop inválido (acima do preço) foi substituído
    assert m["entry_low"] == 98 and m["entry_high"] == 101
    assert res["analysts"]["technical"]["score"] == 100
    assert res["analysts"]["risk"]["max_position_pct"] == 0.2
    assert c.usage.snapshot("claude-opus-5-5")["calls"] == 4


def test_ai_buy_becomes_add_when_held_and_limit_falls_back_to_rules():
    c, _ = fake_committee(REPLIES)
    assert c.analyze(ctx(position={"entry": 80}))["manager"]["action"] == "add"
    c.cfg.ai_daily_call_limit = 0
    res = c.analyze(ctx())
    assert res["mode"] == "rules" and "limite" in res["note"]


def test_refusal_falls_back_to_rules():
    c, msgs = fake_committee(REPLIES)
    orig = msgs.create
    msgs.create = lambda **kw: SimpleNamespace(**{**vars(orig(**kw)), "stop_reason": "refusal"})
    res = c.analyze(ctx())
    assert res["mode"] == "rules" and "recusou" in res["note"]


# ------------------------------------------------------------------- motor
class FakeMarket:
    binance_ok = True

    def __init__(self):
        self.px = {"AAPL": series(drift=0.003), "XOM": series(drift=-0.003), "SPY": series(),
                   "BTC-USD": series(start=60000), "ETH-USD": series(start=3000, drift=0.003)}

    def binance_top(self, n, stocks=None):
        return [{"base": "BTC"}, {"base": "ETH"}][:n]

    def history(self, key):
        if key not in self.px:
            raise ValueError("desconhecido")
        c = self.px[key]
        return {"key": key, "name": key, "currency": "USD", "candles": c, "price": c[-1]["c"], "market_open": True}

    def fx_to_usd(self, cur):
        return 1.1

    def news(self, key):
        return []


def test_engine_tick_buys_uptrends_and_alerts_on_holding_stop(tmp_path):  # noqa: D103
    c = cfg(tmp_path, stocks=["AAPL", "XOM"], crypto_top_n=2, buy_score=60)
    eng = Engine(c, market=FakeMarket())
    eng.tick()
    assert {"AAPL", "XOM", "BTC-USD", "ETH-USD"} <= set(eng.assets)
    eng.ai_cycle()  # sem chave → regras
    assert eng.analyses and all(a["mode"] == "rules" for a in eng.analyses.values())
    eng.tick()
    assert "AAPL" in eng.paper.pos and "XOM" not in eng.paper.pos
    s = eng.snapshot()
    assert s["portfolio"]["equity"] == pytest.approx(10_000, rel=0.01)
    assert s["signals"][0]["final"] >= s["signals"][-1]["final"]

    # posição real comprada muito acima do preço atual da XOM → stop atingido → alerta de venda
    xom_px = eng.assets["XOM"]["price"]
    eng.add_holding("xom", "stock", 10, xom_px * 2, stop=xom_px * 1.5, target=None)
    eng.tick()
    alerts = eng.snapshot()["holdings"][0]["alerts"]
    assert alerts and alerts[0]["rule"] == "stop" and alerts[0]["action"] == "sell"
    d = eng.asset_detail("XOM")
    assert d["closes"] and d["position"]["source"] == "tua"


def test_engine_respects_pause_and_crypto_cap(tmp_path):
    c = cfg(tmp_path, stocks=[], crypto_top_n=2, buy_score=60, max_crypto_pct=0.05)
    eng = Engine(c, market=FakeMarket())
    eng.command("pause")
    eng.tick(); eng.ai_cycle(); eng.tick()
    assert not eng.paper.pos
    eng.command("resume")
    eng.tick()
    assert eng.paper.crypto_value(eng.prices()) <= 10_000 * 0.05 + 1


def test_server_endpoints(tmp_path):
    from fastapi.testclient import TestClient

    from bot.server import create_app

    c = cfg(tmp_path, stocks=["AAPL"], crypto_top_n=0, dashboard_token="segredo")
    eng = Engine(c, market=FakeMarket())
    eng.tick()
    client = TestClient(create_app(c, eng, start=False))
    assert client.get("/api/state").status_code == 401
    H = {"X-Token": "segredo"}
    assert client.get("/api/state", headers=H).json()["mode"] == "paper"
    assert client.get("/api/asset/aapl", headers=H).json()["sym"] == "AAPL"
    r = client.post("/api/holdings", json={"symbol": "eth", "kind": "crypto", "qty": 1, "entry": 3000}, headers=H)
    assert r.status_code == 200 and r.json()["key"] == "ETH-USD"
    assert client.post("/api/holdings", json={"symbol": "x", "kind": "crypto", "qty": -1, "entry": 1}, headers=H).status_code == 422
    assert client.delete(f"/api/holdings/{r.json()['id']}", headers=H).status_code == 200
    assert client.post("/api/control", json={"action": "nope"}, headers=H).status_code == 400
    assert client.get("/").status_code == 200


def test_engine_skips_stablecoins_and_limits_buys_per_cycle(tmp_path):
    m = FakeMarket()
    m.px["USDX-USD"] = series(start=1.0, drift=0.0, wiggle=0.0001)
    m.px["SOL-USD"] = series(start=150, drift=0.003)
    m.binance_top = lambda n, stocks=None: [{"base": b} for b in ("BTC", "ETH", "SOL", "USDX")]
    c = cfg(tmp_path, stocks=["AAPL"], crypto_top_n=4, buy_score=60, max_buys_per_cycle=1)
    eng = Engine(c, market=m)
    eng.tick()
    assert "USDX-USD" not in eng.assets and "SOL-USD" in eng.assets
    assert len(eng.paper.pos) == 1   # vários candidatos, mas só 1 compra por ciclo
    eng.tick()
    assert len(eng.paper.pos) == 2
