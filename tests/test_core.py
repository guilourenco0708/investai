import math
import time

import pytest

from bot import indicators
from bot.analysis import analyze_asset
from bot.config import Config
from bot.engine import Engine
from bot.market import (TV_COLUMNS, market_open_at, parse_tv_news, parse_tv_row, stock_key, to_history,
                        top_binance_rows, tv_indicators)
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


def test_final_score_blends_analysis():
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
    an = {"manager": {"action": "sell", "confidence": 0.8, "thesis": "já"}}
    assert exit_signals(pos, 100, ind, 50, an, c)[0]["rule"] == "analysis"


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
def tv_row(sym="NASDAQ:AAPL", **over):
    d = {"name": sym.split(":")[1], "description": "Apple Inc.", "close": 200.0, "change": 1.5, "RSI": 58.0,
         "MACD.macd": 2.0, "MACD.signal": 1.5, "SMA20": 195.0, "SMA50": 190.0, "SMA200": 170.0, "ATR": 4.0,
         "Perf.W": 2.0, "Perf.1M": 5.0, "Perf.3M": 12.0, "Perf.6M": 20.0, "Perf.Y": 30.0, "Volatility.M": 1.6,
         "price_52_week_high": 210.0, "volume": 2e6, "average_volume_10d_calc": 1e6, "Recommend.All": 0.6,
         "Recommend.MA": 0.8, "Recommend.Other": 0.1, "exchange": sym.split(":")[0], "currency": "USD",
         "type": "stock", "timezone": "America/New_York", "market_cap_basic": 3e12, **over}
    return {"s": sym, "d": [d[c] for c in TV_COLUMNS]}


def test_tradingview_row_to_indicators():
    q = parse_tv_row(tv_row())
    ind = tv_indicators(q)
    assert ind["price"] == 200 and ind["sma50"] == 190 and ind["macd_hist"] == pytest.approx(0.5)
    assert ind["ret_3m"] == pytest.approx(0.12) and ind["drawdown"] == pytest.approx(200 / 210 - 1)
    assert ind["vol_30d"] == pytest.approx(0.01 * math.sqrt(252)) and ind["volume_ratio"] == 2
    score, reasons = score_asset(ind)
    assert score > 65 and reasons[0] == "TradingView: Compra forte"
    # preços em GBX (pence) convertidos para USD pela taxa
    h = to_history("LSE:SHEL", parse_tv_row(tv_row("LSE:SHEL", currency="GBX", close=3000.0)), 0.0127)
    assert h["price"] == pytest.approx(38.1) and h["ind"]["sma50"] == pytest.approx(190 * 0.0127)
    assert parse_tv_row(tv_row(close=None)) is None


def test_stock_keys_and_market_hours():
    assert stock_key("edp.ls") == "EURONEXT:EDP" and stock_key("SAP.DE") == "XETR:SAP"
    assert stock_key("brk-b") == "BRK.B" and stock_key("NASDAQ:AAPL") == "AAPL"
    assert stock_key("xetr:sap") == "XETR:SAP"
    from datetime import datetime
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York")
    wed_open = datetime(2026, 12, 16, 10, 0, tzinfo=ny).timestamp()
    assert market_open_at("NASDAQ", "America/New_York", wed_open)
    assert not market_open_at("NASDAQ", "America/New_York", wed_open - 2 * 3600)
    assert not market_open_at("NASDAQ", "America/New_York", datetime(2026, 12, 19, 12, tzinfo=ny).timestamp())


def test_binance_top_filters_stables_and_leveraged():
    rows = [{"symbol": s, "quoteVolume": str(v), "lastPrice": "1", "priceChangePercent": "1"}
            for s, v in [("BTCUSDT", 9e9), ("USDCUSDT", 8e9), ("ETHUSDT", 5e9), ("BTCUPUSDT", 4e9),
                         ("SOLBTC", 3e9), ("NVDABUSDT", 2e9), ("BNBUSDT", 1.5e9), ("SOLUSDT", 1e9)]]
    assert [r["base"] for r in top_binance_rows(rows, 5, ["NVDA"])] == ["BTC", "ETH", "BNB", "SOL"]


def test_parse_tv_news():
    items = parse_tv_news({"items": [{"title": "Apple beats estimates", "published": 1700000000, "source": "Reuters",
                                      "storyPath": "/news/x/"}, {"title": ""}]})
    assert len(items) == 1 and items[0]["link"] == "https://www.tradingview.com/news/x/" and items[0]["t"] == 1700000000

def ctx(drift=0.003, position=None, news=()):
    ind = indicators.compute(series(drift=drift), None, "stock")
    q, reasons = score_asset(ind)
    return {"key": "AAPL", "name": "Apple", "kind": "stock", "price": ind["price"], "date": "2026-12-21",
            "indicators": ind, "quant_score": q, "reasons": reasons, "position": position,
            "news": [{"title": t, "date": None} for t in news]}


def test_analysis_buy_in_uptrend_with_plan():
    c = ctx(news=["Apple beats estimates", "Apple stock jumps on record sales"])
    res = analyze_asset(c, cfg())
    m = res["manager"]
    assert m["action"] == "buy"
    assert m["stop_loss"] < c["price"] < m["take_profit"]
    assert m["entry_low"] <= c["price"] <= m["entry_high"]
    assert "Vende tudo se fechar abaixo" in m["sell_when"]
    assert res["analysts"]["news"]["stance"] == "bullish"
    assert set(res["analysts"]) == {"technical", "news", "risk"}


def test_analysis_avoid_downtrend_and_sell_when_held():
    assert analyze_asset(ctx(drift=-0.003), cfg())["manager"]["action"] == "avoid"
    held = analyze_asset(ctx(drift=-0.003, position={"entry": 200, "pnl_pct": -0.3}), cfg())
    assert held["manager"]["action"] == "sell"
    up_held = analyze_asset(ctx(position={"entry": 50, "pnl_pct": 0.1}), cfg())
    assert up_held["manager"]["action"] in ("hold", "add")


def test_no_buy_below_sma50():
    c = ctx()
    c["indicators"] = {**c["indicators"], "sma50": c["price"] * 1.05}
    c["quant_score"] = 80
    assert analyze_asset(c, cfg())["manager"]["action"] == "hold"


def test_negative_news_lowers_score():
    good = analyze_asset(ctx(news=["Apple beats", "Apple upgrade"]), cfg())["analysts"]["news"]["score"]
    bad = analyze_asset(ctx(news=["Apple misses", "SEC charges Apple", "Apple downgrade"]), cfg())["analysts"]["news"]["score"]
    assert good > 0 > bad


# ------------------------------------------------------------------- motor
class FakeMarket:
    binance_ok = True

    def __init__(self):
        self.px = {"AAPL": series(drift=0.003), "XOM": series(drift=-0.003), "SPY": series(),
                   "BTC-USD": series(start=60000), "ETH-USD": series(start=3000, drift=0.003)}

    def binance_top(self, n, stocks=None):
        return [{"base": "BTC"}, {"base": "ETH"}][:n]

    def top_stocks(self, n):
        return []

    def stocks(self, keys):
        return {k: self.history(k) for k in keys if k in self.px}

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
    eng.analysis_cycle()
    assert set(eng.analyses) == set(eng.assets)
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


def test_context_keeps_tiny_prices(tmp_path):
    m = FakeMarket()
    m.px["PEPE-USD"] = series(start=0.000004, drift=-0.003)
    m.binance_top = lambda n, stocks=None: [{"base": "PEPE"}]
    eng = Engine(cfg(tmp_path, stocks=[], crypto_top_n=1), market=m)
    eng.tick()
    ind = eng.build_context("PEPE-USD", [])["indicators"]
    assert ind["sma50"] > 0 and ind["atr"] > 0
    eng.analysis_cycle()
    assert eng.analyses["PEPE-USD"]["manager"]["action"] != "buy"


def test_engine_respects_pause_and_crypto_cap(tmp_path):
    c = cfg(tmp_path, stocks=[], crypto_top_n=2, buy_score=60, max_crypto_pct=0.05)
    eng = Engine(c, market=FakeMarket())
    eng.command("pause")
    eng.tick(); eng.analysis_cycle(); eng.tick()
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
    assert not eng.paper.pos         # só compra depois da análise completa
    eng.analysis_cycle(); eng.tick()
    assert len(eng.paper.pos) == 1   # vários candidatos, mas só 1 compra por ciclo
    eng.tick()
    assert len(eng.paper.pos) == 2


def test_engine_uses_tradingview_indicators_without_candles(tmp_path):
    m = FakeMarket()
    m.stocks = lambda keys: {k: to_history(k, parse_tv_row(tv_row(f"NASDAQ:{k}")), 1.0) for k in keys}
    eng = Engine(cfg(tmp_path, stocks=["AAPL", "edp.ls"], crypto_top_n=1), market=m)
    eng.tick()
    assert {"AAPL", "EURONEXT:EDP", "BTC-USD"} <= set(eng.assets)
    assert eng.assets["AAPL"]["source"] == "tradingview" and eng.assets["AAPL"]["sym"] == "AAPL"
    eng.analysis_cycle()
    d = eng.asset_detail("AAPL")
    assert d["closes"] == [] and d["tv_label"] == "Compra forte"
    assert "TradingView" in eng.analyses["AAPL"]["analysts"]["technical"]["summary"]


def test_site_export_writes_static_json(tmp_path):
    import json
    from bot.site import asset_file, run_once
    m = FakeMarket()
    eng = Engine(cfg(tmp_path / "state", stocks=["AAPL", "XOM"], crypto_top_n=2, buy_score=60), market=m)
    eng.add_holding("XOM", "stock", 1, 100, None, None)   # posição do servidor nunca vai para o site público
    out = tmp_path / "site"
    run_once(eng.cfg, str(out), engine=eng)
    s = json.loads((out / "state.json").read_text())
    assert s["holdings"] == [] and all(a["owner"] != "tua" for a in s["alerts"])
    assert s["site"]["next"] > s["site"]["generated"] and s["settings"]["atr_trail_mult"] == 3.0
    assert {"atr", "trend_broken"} <= set(s["signals"][0])
    assert (out / "asset" / "BTC-USD.json").exists() and asset_file("EURONEXT:EDP") == "EURONEXT_EDP"
    d = json.loads((out / "asset" / "XOM.json").read_text())
    assert d["position"] is None


# ------------------------------------------------------------- Telegram e cifra
def test_vault_roundtrip_and_wrong_key(tmp_path):
    from bot import vault
    p = str(tmp_path / "h.enc")
    vault.save(p, [{"key": "AAPL", "qty": 5}], "segredo")
    assert "AAPL" not in open(p).read()
    assert vault.load(p, "segredo") == [{"key": "AAPL", "qty": 5}]
    with pytest.raises(ValueError):
        vault.load(p, "errada")
    assert vault.load(str(tmp_path / "nao-existe.enc"), "x") == []


def test_parse_buy():
    from bot.telegram_bot import parse_buy
    b = parse_buy(["btc", "0,01", "95000", "stop", "88000", "alvo", "120000"])
    assert b == {"sym": "BTC", "qty": 0.01, "price": 95000, "stop": 88000, "target": 120000, "currency": "EUR"}
    assert parse_buy(["AAPL", "5", "250$"])["currency"] == "USD"
    with pytest.raises(ValueError):
        parse_buy(["AAPL", "5"])
    with pytest.raises(ValueError):
        parse_buy(["AAPL", "5", "250", "stop", "300"])


class FakeTelegram:
    def __init__(self, texts, chat="42"):
        self.updates = [{"update_id": i + 1, "message": {"chat": {"id": int(chat)}, "text": t}} for i, t in enumerate(texts)]


def tg_cfg(tmp_path, **kw):
    return cfg(tmp_path, stocks=["AAPL", "XOM"], crypto_top_n=2, buy_score=60, telegram_token="t", telegram_chat_id="42", **kw)


def test_telegram_commands_add_list_sell(tmp_path):
    from bot.telegram_bot import TelegramCommands
    eng = Engine(tg_cfg(tmp_path), market=FakeMarket())
    sent = []
    eng.notifier.send = sent.append
    eng.tick()
    eng.eurusd = 1.1
    tg = TelegramCommands(eng, str(tmp_path / "tg.json"))
    msgs = ["/comprei aapl 5 100", "/comprei BTC 0,5 50000 $", "/posicoes", "/vendi AAPL 2", "/vendi btc", "/xyz"]
    tg.fetch = lambda: [*FakeTelegram(msgs).updates, {"update_id": 99, "message": {"chat": {"id": 7}, "text": "/comprei AAPL 1 1"}}]
    assert tg.poll() == len(msgs)                      # a mensagem de outro chat é ignorada
    assert sent[0].startswith("✅ Registado: 5 AAPL") and "110 USD" in sent[0]
    assert "BTC" in sent[1] and "AAPL" in sent[2] and "Ficas com 3" in sent[3] and "removido" in sent[4]
    assert "Comandos" in sent[5]
    assert [(h["key"], h["qty"]) for h in eng.holdings.items] == [("AAPL", 3)]
    assert eng.holdings.items[0]["entry"] == pytest.approx(110)
    assert TelegramCommands(eng, str(tmp_path / "tg.json")).offset == 100


def test_site_keeps_telegram_holdings_encrypted_and_private(tmp_path):
    import json
    from bot import site, vault
    from bot.telegram_bot import TelegramCommands
    c = tg_cfg(tmp_path / "state")
    eng = Engine(c, market=FakeMarket())
    sent = []
    eng.notifier.send = sent.append
    TelegramCommands.fetch = lambda self: FakeTelegram(["/comprei XOM 10 1000 $"]).updates
    try:
        out = tmp_path / "site"
        site.run_once(c, str(out), engine=eng, holdings_key="segredo")
    finally:
        del TelegramCommands.fetch
    state_dir = tmp_path / "state"
    assert not (state_dir / "holdings.json").exists()
    mine = vault.load(str(state_dir / "holdings.enc"), "segredo")
    assert mine[0]["key"] == "XOM" and vault.load(str(out / "holdings.enc"), "segredo") == mine
    raw = (out / "state.json").read_text()
    s = json.loads(raw)
    xom = next(r for r in s["signals"] if r["key"] == "XOM")
    assert not xom["held"] and "Posição registada" not in raw and s["holdings"] == []
    assert any("XOM" in m and ("Stop" in m or "VENDER" in m or "vender" in m) for m in sent)   # alerta chegou ao Telegram
    # sem chave: não aceita posições
    eng2 = Engine(tg_cfg(tmp_path / "s2"), market=FakeMarket())
    sent2 = []
    eng2.notifier.send = sent2.append
    TelegramCommands.fetch = lambda self: FakeTelegram(["/comprei XOM 1 10 $"]).updates
    try:
        site.run_once(eng2.cfg, str(tmp_path / "site2"), engine=eng2, holdings_key="")
    finally:
        del TelegramCommands.fetch
    assert "HOLDINGS_KEY" in sent2[0] and not eng2.holdings.items
