/* InvestAI — site sem dependências.
 * Funciona de duas formas: com o servidor local (python -m bot, API em /api) ou como site
 * estático no GitHub Pages (lê data/state.json, publicado pelo GitHub Actions). */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const DEMO = location.protocol === "file:" || new URLSearchParams(location.search).has("demo");
  let STATIC = !DEMO && (location.hostname.endsWith(".github.io") || new URLSearchParams(location.search).has("static"));
  const REFRESH_MS = 15000, STATIC_REFRESH_MS = 120000;
  let lastLoad = 0;

  // ------------------------------------------------------------ formatação
  let cur = localStorage.getItem("ia_cur") || "EUR";
  let token = localStorage.getItem("ia_token") || "";
  let state = null;
  const fx = () => (cur === "EUR" && state && state.eurusd ? 1 / state.eurusd : 1);
  const nf = (o) => new Intl.NumberFormat("pt-PT", o);
  const money = (usd, d = 2) => nf({ style: "currency", currency: cur, maximumFractionDigits: d, minimumFractionDigits: d === 0 ? 0 : undefined }).format((usd || 0) * fx());
  const signedMoney = (usd) => `${usd >= 0 ? "+" : "−"}${money(Math.abs(usd))}`;
  const price = (usd) => {
    const v = (usd || 0) * fx();
    const d = v >= 1000 ? 0 : v >= 1 ? 2 : v >= 0.01 ? 4 : 6;
    return nf({ style: "currency", currency: cur, maximumFractionDigits: d, minimumFractionDigits: d }).format(v);
  };
  const pct = (x, d = 1) => (x == null || isNaN(x) ? "—" : `${x >= 0 ? "+" : ""}${(x * 100).toFixed(d)}%`);
  const cls = (x) => (x > 0 ? "up" : x < 0 ? "down" : "");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const ago = (t) => {
    if (!t) return "nunca";
    const s = Math.max(0, Date.now() / 1000 - t);
    if (s < 60) return "agora";
    if (s < 3600) return `há ${Math.round(s / 60)} min`;
    if (s < 86400) return `há ${Math.round(s / 3600)} h`;
    return `há ${Math.round(s / 86400)} d`;
  };
  const inT = (t) => {
    const s = t - Date.now() / 1000;
    if (s <= 60) return "em breve";
    if (s < 3600) return `daqui a ${Math.round(s / 60)} min`;
    return `daqui a ${(s / 3600).toFixed(1).replace(".0", "")} h`;
  };
  const when = (t) => new Date(t * 1000).toLocaleString("pt-PT", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });

  const ACT = { buy: "COMPRAR", add: "REFORÇAR", hold: "MANTER", trim: "VENDER PARTE", sell: "VENDER", avoid: "EVITAR" };
  const STANCE = { bullish: "POSITIVO", neutral: "NEUTRO", bearish: "NEGATIVO" };
  const HORIZON = { short: "curto prazo", medium: "médio prazo", long: "longo prazo" };
  const RISK = { low: "baixo", medium: "médio", high: "alto" };
  const act = (a) => `<span class="act ${esc(a)}">${ACT[a] || esc(a)}</span>`;

  function hue(str) { let h = 0; for (const c of str) h = (h * 31 + c.charCodeAt(0)) % 360; return h; }
  const ico = (sym, kind) => {
    const h = hue(sym);
    const bg = kind === "crypto" ? `linear-gradient(135deg, hsl(${h} 85% 66%), hsl(${(h + 60) % 360} 80% 58%))` : `hsl(${h} 70% 72%)`;
    return `<div class="ico" style="background:${bg};${kind === "crypto" ? "border-radius:50%" : ""}">${esc(sym.replace(/\..*$/, "").slice(0, 4))}</div>`;
  };
  const scoreRing = (v) => {
    const c = v >= 65 ? "var(--up)" : v >= 45 ? "var(--warn)" : "var(--down)";
    return `<div class="score" style="--p:${Math.round(v)};--c:${c}">${Math.round(v)}</div>`;
  };

  // ------------------------------------------------------------------ API
  async function api(path, opts = {}) {
    if (DEMO) return Demo.api(path, opts);
    if (STATIC) return Site.api(path, opts);
    const res = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", ...(token ? { "X-Token": token } : {}) } });
    if (res.status === 404 && path === "/api/state") { STATIC = true; return Site.api(path, opts); }
    if (res.status === 401) { openSettings("Introduz o token de acesso (DASHBOARD_TOKEN)."); throw new Error("auth"); }
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : msg; } catch (_) { /* sem corpo */ }
      throw new Error(msg);
    }
    return res.json();
  }

  async function load() {
    try {
      state = await api("/api/state");
      lastLoad = Date.now();
      render();
    } catch (e) {
      if (e.message === "auth") return;
      setStatus("offline", "Sem ligação");
      if (STATIC && !state) { const b = $("banner"); b.hidden = false; b.className = "banner glass"; b.textContent = `Sem dados: ${e.message}`; }
    }
  }

  async function command(action, key) {
    try {
      await api("/api/control", { method: "POST", body: JSON.stringify({ action, key }) });
      toast(action === "analyze" ? "A analisar. As mudanças aparecem em Atividade." : "Feito.");
      await load();
    } catch (e) { if (e.message !== "auth") toast(`Erro: ${e.message}`); }
  }

  // --------------------------------------------------------------- render
  function setStatus(kind, text) {
    const p = $("statusPill");
    p.className = `pill status ${kind}`;
    p.querySelector("span").textContent = text;
  }

  function toast(msg) {
    const t = $("toast");
    t.textContent = msg; t.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(() => (t.hidden = true), 3200);
  }

  function render() {
    const s = state;
    if (DEMO) setStatus("demo", "Demo");
    else if (STATIC) {
      const g = (s.site && s.site.generated) || s.last_tick;
      const a = ago(g), A = a.charAt(0).toUpperCase() + a.slice(1);
      if (Date.now() / 1000 - g > 3 * 3600) setStatus("paused", `Parado · ${a}`);
      else setStatus("running", A);
    }
    else if (s.status === "paused") setStatus("paused", "Em pausa");
    else if (s.analysis.running) setStatus("thinking", s.analysis.current ? `A analisar ${s.analysis.current}` : "A analisar");
    else setStatus("running", "Ativo");
    $("brandSub").textContent = `Ações e cripto · ${s.signals.length} ativos`;
    $("pauseBtn").textContent = s.status === "paused" ? "Retomar" : "Pausar";
    $("pauseBtn").dataset.cmd = s.status === "paused" ? "resume" : "pause";

    const b = $("banner");
    if (s.last_error) { b.hidden = false; b.className = "banner glass err"; b.textContent = `Erro no último ciclo: ${s.last_error}`; }
    else if (!s.signals.length) { b.hidden = false; b.className = "banner glass"; b.textContent = "A recolher dados de mercado… o primeiro ciclo demora 1–2 minutos."; }
    else b.hidden = true;

    renderHome();
    renderSignals();
    renderPortfolio();
    renderActivity();
    const n = s.alerts.filter((a) => a.owner === "tua").length;
    $("pfBadge").hidden = !n; $("pfBadge").textContent = n;
  }

  // ----- Início
  let range = 604800;
  function renderHome() {
    const s = state, p = s.portfolio;
    $("equity").textContent = money(p.equity);
    $("pnlLine").innerHTML = `<span class="${cls(p.pnl_total)}">${signedMoney(p.pnl_total)} (${pct(p.pnl_total / p.start)})</span> <span class="muted">· hoje </span><span class="${cls(p.pnl_day)}">${signedMoney(p.pnl_day)}</span>`;
    drawLine($("equityChart"), s.equity_history.filter((x) => !range || x[0] >= Date.now() / 1000 - range), {
      fmt: money, empty: "O gráfico aparece depois dos primeiros ciclos.",
    });

    const al = s.alerts;
    $("alertCount").textContent = al.length ? `${al.length} alerta${al.length > 1 ? "s" : ""}` : "";
    $("alertsList").innerHTML = al.length ? al.map((a) => `
      <div class="row" data-key="${esc(a.key)}">
        ${ico(a.sym, a.key.endsWith("-USD") ? "crypto" : "stock")}
        <div class="row-main">
          <div class="row-title">${esc(a.sym)} <span class="tag">${a.owner === "tua" ? "TUA" : "SIMULADA"}</span></div>
          <div class="row-sub" style="white-space:normal">${esc(a.msg)}</div>
        </div>
        <div class="row-end">${act(a.action)}<span class="num ${cls(a.pnl_pct)}" style="margin-top:4px">${pct(a.pnl_pct)}</span></div>
      </div>`).join("")
      : `<div class="empty">Nada para vender. As tuas posições estão dentro do plano.<br><span class="small">Regista o que tens em Carteira para receber alertas de venda.</span></div>`;

    const bySig = Object.fromEntries(s.signals.map((r) => [r.key, r]));
    const buys = s.buys.map((k) => bySig[k]).filter(Boolean);
    const picks = buys.length ? buys : s.signals.filter((r) => !r.held).slice(0, 5);
    $("topBuys").innerHTML = picks.length ? picks.map((r) => `
      <div class="glass pick" data-key="${esc(r.key)}">
        <div class="pick-top">${ico(r.sym, r.kind)}
          <div class="row-main"><div class="row-title">${esc(r.sym)}</div><div class="row-sub">${esc(r.name)}</div></div>
          ${scoreRing(r.final)}
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <span class="num">${price(r.price)} <span class="${cls(r.ret_1d)}">${pct(r.ret_1d)}</span></span>${act(r.action)}
        </div>
        <p>${esc(r.thesis || r.reasons.join(" · "))}</p>
        <div class="plan"><div><div class="label">Stop</div><b>${price(r.stop)}</b></div><div><div class="label">Alvo</div><b>${price(r.target)}</b></div><div><div class="label">Confiança</div><b>${r.confidence != null ? Math.round(r.confidence * 100) + "%" : "—"}</b></div></div>
      </div>`).join("")
      : `<div class="glass card empty" style="grid-column:1/-1">Ainda sem candidatos. A análise está a ver o mercado.</div>`;

    const an = s.analysis;
    $("anTitle").textContent = an.running ? "A analisar…" : `${an.buys} para comprar · ${an.sells} para vender`;
    $("anStatus").textContent = an.running ? `A analisar ${an.current || "…"}` : `Última análise ${ago(an.last_cycle)}${an.next_cycle ? ` · próxima ${inT(an.next_cycle)}` : ""}`;
    $("anStats").innerHTML = `<div><span class="label">Analisados</span><b>${an.analyzed}/${an.total}</b></div><div><span class="label">Ações</span><b>${s.signals.filter((r) => r.kind === "stock").length}</b></div><div><span class="label">Cripto</span><b>${s.signals.filter((r) => r.kind === "crypto").length}</b></div>`;
    $("analyzeBtn").disabled = an.running;
    $("analyzeLabel").textContent = STATIC ? "Correr agora no GitHub" : "Analisar agora";

    const m = s.market || {};
    const line = (label, d) => d ? `<div><span>${label}</span><span><span class="num">${price(d.price)}</span> <span class="${cls(d.ret_1d)} small">${pct(d.ret_1d)}</span></span></div>` : "";
    $("marketBox").innerHTML = line("S&amp;P 500 (SPY)", m["SPY"]) + line("Bitcoin", m["BTC-USD"]) +
      (s.eurusd ? `<div><span>EUR/USD</span><span class="num">${s.eurusd.toFixed(4)}</span></div>` : "") +
      `<div><span class="muted small">Atualizado</span><span class="muted small">${ago(s.last_tick)}</span></div>`;
  }

  // ----- Sinais
  let kindF = "all", actF = "all", query = "";
  function renderSignals() {
    let rows = state.signals;
    if (kindF !== "all") rows = rows.filter((r) => r.kind === kindF);
    if (actF === "buy") rows = rows.filter((r) => r.action === "buy" || r.action === "add");
    if (actF === "sell") rows = rows.filter((r) => ["sell", "trim", "avoid"].includes(r.action));
    if (query) rows = rows.filter((r) => (r.sym + " " + r.name).toLowerCase().includes(query));
    $("signalsList").innerHTML = rows.length ? rows.map((r) => `
      <div class="row" data-key="${esc(r.key)}">
        ${ico(r.sym, r.kind)}
        <div class="row-main">
          <div class="row-title">${esc(r.sym)}</div>
          <div class="row-sub">${r.held ? '<span class="tag">TENS</span> ' : ""}${esc(r.name)}</div>
        </div>
        <div class="row-end"><span class="num">${price(r.price)}</span><span class="small ${cls(r.ret_1d)}">${pct(r.ret_1d)}</span></div>
        ${scoreRing(r.final)}
        <div style="min-width:76px;text-align:right">${act(r.action)}</div>
      </div>`).join("") : `<div class="empty">Nenhum ativo com estes filtros.</div>`;
  }

  // ----- Carteira
  let pfTab = "mine";
  function rangeBar(stop, entry, px, target) {
    if (!stop || !target || target <= stop) return "";
    const lo = Math.min(stop, px) * 0.995, hi = Math.max(target, px) * 1.005;
    const at = (v) => `${Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100))}%`;
    return `<div class="range" title="stop → alvo"><div class="bar"></div><div class="mk entry" style="left:${at(entry)}"></div><div class="mk" style="left:${at(px)}"></div>
      <span class="l">stop ${price(stop)}</span><span class="r">alvo ${price(target)}</span></div>`;
  }

  function posCard(p, mine) {
    const alerts = (mine ? p.alerts : state.alerts.filter((a) => a.owner === "simulada" && a.key === p.key)) || [];
    return `<div class="glass pos">
      <div class="pos-top" data-key="${esc(p.key)}">${ico(p.sym, p.kind)}
        <div class="row-main"><div class="row-title">${esc(p.sym)}</div><div class="row-sub">${(+p.qty).toLocaleString("pt-PT", { maximumFractionDigits: 6 })} × ${price(p.entry)}${p.note ? " · " + esc(p.note) : ""}</div></div>
        ${p.action ? act(p.action) : ""}
      </div>
      <div class="pos-nums">
        <div>Preço<b>${price(p.price)}</b></div><div>Valor<b>${money(p.value)}</b></div>
        <div>Resultado<b class="${cls(p.pnl)}">${pct(p.pnl_pct)}</b></div>
      </div>
      ${rangeBar(p.stop, p.entry, p.price, p.target)}
      ${alerts.map((a) => `<div class="alert-line ${a.urgency}"><span>${a.urgency === "high" ? "🔴" : "🟠"}</span><span>${esc(a.msg)}</span></div>`).join("")}
      ${p.sell_when ? `<div class="advice"><b>Quando vender:</b> ${esc(p.sell_when)}</div>` : ""}
      ${mine && p.source === "telegram" ? `<div class="pos-actions"><span class="muted small">Registada no Telegram · para remover manda <b>/vendi ${esc(p.sym)}</b></span></div>`
        : mine ? `<div class="pos-actions"><button class="btn sm" data-analyze="${esc(p.key)}">Analisar</button><button class="btn sm danger" data-remove="${esc(p.id)}" data-sym="${esc(p.sym)}">Já vendi / remover</button></div>` : ""}
    </div>`;
  }

  function renderPortfolio() {
    const s = state;
    $("pfMine").hidden = pfTab !== "mine";
    $("pfPaper").hidden = pfTab !== "paper";
    $("holdingsList").innerHTML = s.holdings.length ? s.holdings.map((h) => posCard(h, true)).join("")
      : `<div class="glass card empty">Ainda não registaste posições.<br>Adiciona o que compraste e o site passa a vigiar quando deves vender.</div>`;
    const p = s.portfolio;
    $("paperKpis").innerHTML = `
      <div><div class="label">Valor</div><div class="v">${money(p.equity)}</div></div>
      <div><div class="label">Resultado</div><div class="v ${cls(p.pnl_total)}">${signedMoney(p.pnl_total)}</div></div>
      <div><div class="label">Liquidez</div><div class="v">${money(p.cash)}</div></div>
      <div><div class="label">Comissões</div><div class="v">${money(p.fees)}</div></div>`;
    $("paperCount").textContent = `${p.positions.length}/${s.settings.max_positions}`;
    $("paperList").innerHTML = p.positions.length ? p.positions.map((x) => posCard(x, false)).join("")
      : `<div class="glass card empty">${s.mode === "paper" ? "Sem posições. A carteira simulada compra quando a análise dá um sinal de compra." : "Modo advisor: a carteira simulada está desligada (MODE=paper para a ligar)."}</div>`;
    $("tradesList").innerHTML = s.trades.length ? s.trades.slice(0, 40).map((t) => `
      <div class="row" data-key="${esc(t.key)}">${ico(t.sym, t.key.endsWith("-USD") ? "crypto" : "stock")}
        <div class="row-main"><div class="row-title">${t.side === "buy" ? "Compra" : "Venda"} ${esc(t.sym)}</div><div class="row-sub">${esc(t.why || t.rule)}</div></div>
        <div class="row-end"><span class="num">${money(t.usd, 0)}</span>${t.realized != null ? `<span class="small ${cls(t.realized)}">${signedMoney(t.realized)}</span>` : `<span class="small muted">${when(t.t)}</span>`}</div>
      </div>`).join("") : `<div class="empty">Sem ordens ainda.</div>`;
  }

  // ----- Atividade
  const FI = { analysis: "✦", trade: "⇄", warn: "!", error: "×", info: "•" };
  function renderActivity() {
    $("eventsList").innerHTML = state.events.length ? state.events.map((e) => `
      <li ${e.key ? `data-key="${esc(e.key)}" style="cursor:pointer"` : ""}><div class="fi ${esc(e.level)}">${FI[e.level] || "•"}</div>
        <div>${esc(e.msg)}<div class="t">${when(e.t)}</div></div></li>`).join("") : `<li><div></div><div class="muted">Sem atividade ainda.</div></li>`;
  }

  // ------------------------------------------------------------ gráfico
  function drawLine(el, pts, { fmt, empty, lines = [] }) {
    if (!pts || pts.length < 2) { el.innerHTML = `<div class="chart-empty">${esc(empty)}</div>`; return; }
    const W = el.clientWidth || 600, H = el.clientHeight || 190, padT = 10, padB = 14;
    const ys = pts.map((p) => p[1]).concat(lines.map((l) => l.v));
    let min = Math.min(...ys), max = Math.max(...ys);
    if (max - min < 1e-9) { max += 1; min -= 1; }
    const t0 = pts[0][0], t1 = pts[pts.length - 1][0];
    const X = (t) => ((t - t0) / (t1 - t0 || 1)) * W;
    const Y = (v) => padT + (1 - (v - min) / (max - min)) * (H - padT - padB);
    const d = pts.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
    const up = pts[pts.length - 1][1] >= pts[0][1];
    const col = up ? "#3ee6a8" : "#ff6b8b";
    const gid = "g" + Math.random().toString(36).slice(2, 7);
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
      <defs><linearGradient id="${gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${col}" stop-opacity=".28"/><stop offset="1" stop-color="${col}" stop-opacity="0"/></linearGradient></defs>
      ${lines.map((l) => `<line x1="0" x2="${W}" y1="${Y(l.v)}" y2="${Y(l.v)}" stroke="${l.c}" stroke-dasharray="4 5" stroke-width="1.2" opacity=".8"/><text x="4" y="${Y(l.v) - 4}" fill="${l.c}" font-size="10">${esc(l.label)}</text>`).join("")}
      <path d="${d}L${W},${H}L0,${H}Z" fill="url(#${gid})"/>
      <path d="${d}" fill="none" stroke="${col}" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>
      <circle r="4" fill="${col}" stroke="#070a14" stroke-width="2" style="display:none" class="cur"/>
    </svg><div class="chart-tip" hidden></div>`;
    const svg = el.querySelector("svg"), dot = svg.querySelector(".cur"), tip = el.querySelector(".chart-tip");
    const move = (clientX) => {
      const r = svg.getBoundingClientRect();
      const t = t0 + ((clientX - r.left) / r.width) * (t1 - t0);
      let best = pts[0];
      for (const p of pts) if (Math.abs(p[0] - t) < Math.abs(best[0] - t)) best = p;
      const x = (X(best[0]) / W) * r.width, y = (Y(best[1]) / H) * r.height;
      dot.style.display = ""; dot.setAttribute("cx", X(best[0])); dot.setAttribute("cy", Y(best[1]));
      tip.hidden = false; tip.style.left = `${x}px`; tip.style.top = `${y}px`;
      tip.innerHTML = `<b>${fmt(best[1])}</b>${when(best[0])}`;
    };
    svg.addEventListener("pointermove", (e) => move(e.clientX));
    svg.addEventListener("pointerleave", () => { dot.style.display = "none"; tip.hidden = true; });
  }

  // ------------------------------------------------------- detalhe ativo
  async function openAsset(key) {
    $("sheetBg").hidden = false;
    $("sheetBody").innerHTML = `<div class="empty">A carregar…</div>`;
    try {
      const d = await api(`/api/asset/${encodeURIComponent(key)}`);
      renderAsset(d);
    } catch (e) {
      $("sheetBody").innerHTML = `<div class="empty">Não foi possível carregar: ${esc(e.message)}</div>`;
    }
  }

  // Gráfico oficial (widget gratuito) da TradingView para ações: o bot só lê indicadores, não velas.
  function tvChart(el, symbol) {
    el.classList.add("tv");
    el.innerHTML = "";
    const box = document.createElement("div");
    box.className = "tradingview-widget-container";
    box.style.height = "100%";
    const inner = document.createElement("div");
    inner.className = "tradingview-widget-container__widget";
    inner.style.height = "100%";
    box.appendChild(inner);
    const sc = document.createElement("script");
    sc.src = "https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js";
    sc.async = true;
    sc.textContent = JSON.stringify({
      symbol, interval: "D", range: "12M", theme: "dark", style: "3", locale: "pt", autosize: true,
      timezone: "Etc/UTC", hide_top_toolbar: true, hide_legend: false, allow_symbol_change: false,
      save_image: false, backgroundColor: "rgba(0,0,0,0)", gridColor: "rgba(255,255,255,0.04)",
      studies: ["STD;SMA"], support_host: "https://www.tradingview.com",
    });
    box.appendChild(sc);
    el.appendChild(box);
  }

  function renderAsset(d) {
    const an = d.analysis, m = an && an.manager, A = (an && an.analysts) || {};
    const ind = d.ind || {};
    const agent = (title, emoji, a, extra = "") => a ? `<div class="agent">
        <div class="agent-top"><span>${emoji}</span>${title}${a.score != null ? `<span class="muted small">${a.score > 0 ? "+" : ""}${a.score}</span>` : ""}
          ${a.stance ? `<span class="stance ${a.stance}">${STANCE[a.stance]}</span>` : `<span class="stance neutral">RISCO ${(RISK[a.risk_level] || "").toUpperCase()}</span>`}</div>
        <p>${esc(a.summary)}</p>${extra}
        ${a.points && a.points.length ? `<ul>${a.points.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
      </div>` : "";
    const I = (label, v) => `<div>${label}<b>${v}</b></div>`;
    const n2 = (x, dd = 1) => (x == null ? "—" : (+x).toFixed(dd));
    $("sheetBody").innerHTML = `
      <div class="d-head">${ico(d.sym, d.kind)}<div><div class="row-title" id="dTitle" style="font-size:18px">${esc(d.sym)}</div><div class="row-sub">${esc(d.name)}${d.exchange ? " · " + esc(d.exchange) : ""}</div></div></div>
      <div class="d-price">${price(d.price)} <span class="delta ${cls(d.ret_1d)}">${pct(d.ret_1d)}</span></div>
      <div class="chart" id="assetChart"></div>
      ${d.tv_symbol ? `<div class="tv-row"><a class="tv-link" href="https://www.tradingview.com/symbols/${encodeURIComponent(d.tv_symbol.replace(":", "-"))}/" target="_blank" rel="noopener noreferrer">Abrir na TradingView ↗</a></div>` : ""}
      <div class="d-verdict">${scoreRing(d.final)}
        <div style="flex:1"><div>${act(d.action)}</div>
          ${d.tv_label ? `<div class="small" style="margin-top:6px">Resumo técnico TradingView: <b class="${d.tv_rating > 0.1 ? "up" : d.tv_rating < -0.1 ? "down" : ""}">${esc(d.tv_label)}</b></div>` : ""}
          <div class="small muted" style="margin-top:6px">${d.confidence != null ? `Confiança ${Math.round(d.confidence * 100)}% · ` : ""}${an ? "analisado " + ago(an.t) : "ainda não analisado"}${d.horizon ? " · " + HORIZON[d.horizon] : ""}</div></div>
      </div>
      <div class="plan">
        <div><div class="label">Entrada</div><b>${m ? price(m.entry_low) : price(d.price)}</b></div>
        <div><div class="label">Stop</div><b class="down">${price(d.stop)}</b></div>
        <div><div class="label">Alvo</div><b class="up">${price(d.target)}</b></div>
      </div>
      ${m && m.sell_when ? `<div class="advice" style="margin-top:12px"><b>Quando vender:</b> ${esc(m.sell_when)}</div>` : ""}
      ${m ? `<div class="d-sec"><h3>Decisão</h3><div class="agent"><p style="margin:0">${esc(m.thesis)}</p>${m.risks && m.risks.length ? `<ul>${m.risks.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : ""}</div></div>` : ""}
      ${an ? `<div class="d-sec"><h3>Análise</h3>
        ${agent("Técnica", "📈", A.technical)}
        ${agent("Notícias e sentimento", "📰", A.news)}
        ${agent("Risco", "🛡️", A.risk, A.risk ? `<p class="small muted">Máximo na carteira: ${Math.round(A.risk.max_position_pct * 100)}%</p>` : "")}
      </div>` : ""}
      <div class="d-sec"><h3>Indicadores</h3><div class="ind-grid">
        ${I("Pontuação técnica", n2(d.quant, 0))}${d.tv_label ? I("TradingView", esc(d.tv_label)) : ""}${I("RSI 14", n2(ind.rsi, 0))}${I("MACD hist.", ind.macd_hist == null ? "—" : (ind.macd_hist > 0 ? "▲ " : "▼ ") + Math.abs(ind.macd_hist).toPrecision(2))}
        ${I("Média 50d", ind.sma50 ? price(ind.sma50) : "—")}${I("Média 200d", ind.sma200 ? price(ind.sma200) : "—")}${I("ATR", ind.atr_pct == null ? "—" : (ind.atr_pct * 100).toFixed(1) + "%")}
        ${I("1 mês", pct(ind.ret_1m))}${I("3 meses", pct(ind.ret_3m))}${I("1 ano", pct(ind.ret_1y))}
        ${I("Volatilidade", ind.vol_30d == null ? "—" : Math.round(ind.vol_30d * 100) + "%")}${I("Do máximo", pct(ind.drawdown))}${I("Volume vs média", ind.volume_ratio == null ? "—" : n2(ind.volume_ratio, 2) + "×")}
      </div>${d.reasons && d.reasons.length ? `<p class="small muted">${esc(d.reasons.join(" · "))}</p>` : ""}</div>
      ${d.news && d.news.length ? `<div class="d-sec"><h3>Notícias</h3><div class="news">${d.news.map((n) => `<a href="${esc(n.link)}" target="_blank" rel="noopener noreferrer">${esc(n.title)}<span>${n.t ? when(n.t) : ""}</span></a>`).join("")}</div></div>` : ""}
      <div class="d-actions">
        <button class="btn primary" data-analyze="${esc(d.key)}" ${state && state.analysis.running ? "disabled" : ""}>Analisar agora</button>
        ${d.position && d.position.source === "tua" ? "" : `<button class="btn" data-own="${esc(d.key)}" data-kind="${esc(d.kind)}" data-price="${d.price}">Comprei este</button>`}
      </div>`;
    const lines = [];
    if (d.stop) lines.push({ v: d.stop * fx(), c: "#ff6b8b", label: "stop" });
    if (d.target) lines.push({ v: d.target * fx(), c: "#3ee6a8", label: "alvo" });
    if (d.position) lines.push({ v: d.position.entry * fx(), c: "#4aa8ff", label: "entrada" });
    if (d.kind === "stock" && d.tv_symbol && !DEMO) { tvChart($("assetChart"), d.tv_symbol); return; }
    drawLine($("assetChart"), d.closes.map((c) => [c[0], c[1] * fx()]), {
      fmt: (v) => nf({ style: "currency", currency: cur, maximumSignificantDigits: 6 }).format(v), empty: "Sem histórico.", lines,
    });
  }

  // ------------------------------------------------------------- modais
  function openModal(id) { $(id).hidden = false; }
  function closeModals() { document.querySelectorAll(".modal-bg").forEach((m) => (m.hidden = true)); }
  function openSettings(msg) {
    $("tokenInput").value = token;
    document.querySelectorAll("#curSeg button").forEach((b) => b.classList.toggle("on", b.dataset.c === cur));
    const s = state && state.settings;
    $("settingsInfo").innerHTML = (msg ? `<p style="color:var(--warn)">${esc(msg)}</p>` : "") + (s ? `
      Compra quando a pontuação ≥ ${s.buy_score} e a confiança ≥ ${Math.round(s.min_confidence * 100)}%.<br>
      Preços a cada ${Math.round(s.poll_seconds / 60)} min · análise completa a cada ${s.analysis_minutes} min.<br>
      Máximo ${s.max_positions} posições, ${Math.round(s.max_position_pct * 100)}% cada.<br>
      Alertas Telegram: ${s.telegram ? "ligados" : STATIC ? "desligados (segredos TELEGRAM_TOKEN e TELEGRAM_CHAT_ID no GitHub)" : "desligados (TELEGRAM_TOKEN no .env)"}.` : "") +
      (STATIC ? `<p>Este site é atualizado sozinho pelo GitHub a cada ${(s && s.analysis_minutes) || 10} min. As posições que adicionas aqui ficam <b>só neste browser</b> (usa Exportar/Importar para outro aparelho). As que registas no Telegram aparecem em qualquer aparelho onde puseres a chave abaixo.</p>` : "");
    $("hkeyRow").hidden = !STATIC;
    $("hkeyInput").value = localStorage.getItem("ia_hkey") || "";
    $("tokenRow").hidden = STATIC || DEMO;
    $("dangerZone").hidden = STATIC;
    $("backupRow").hidden = !STATIC;
    openModal("settingsModal");
  }

  let hKind = "stock";
  function openHolding(prefill = {}) {
    const f = $("holdingForm");
    f.reset();
    hKind = prefill.kind || "stock";
    document.querySelectorAll("#hKindSeg button").forEach((b) => b.classList.toggle("on", b.dataset.k === hKind));
    if (prefill.symbol) f.symbol.value = prefill.symbol;
    if (prefill.price) f.entry.value = +(prefill.price * fx()).toPrecision(6);
    f.querySelectorAll("label").forEach((l) => { l.childNodes[0].nodeValue = l.childNodes[0].nodeValue.replace(/\((USD|EUR)\)/, `(${cur})`); });
    openModal("holdingModal");
    setTimeout(() => (prefill.symbol ? f.qty : f.symbol).focus(), 50);
  }

  function runOnGitHub() {
    const repo = state && state.site && state.site.repo;
    if (!repo) { toast("A análise corre sozinha a cada 10 min."); return; }
    toast("No GitHub, carrega em “Run workflow”. O site atualiza em ~3 min.");
    window.open(`https://github.com/${repo}/actions/workflows/site.yml`, "_blank", "noopener");
  }

  function confirmBox(title, text, ok) {
    $("confirmTitle").textContent = title;
    $("confirmText").textContent = text;
    $("confirmOk").onclick = () => { closeModals(); ok(); };
    openModal("confirmModal");
  }

  // ---------------------------------------------------------- eventos
  function go(tab) {
    document.querySelectorAll(".view").forEach((v) => (v.hidden = v.dataset.view !== tab));
    document.querySelectorAll(".tabbar button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
    window.scrollTo({ top: 0, behavior: "instant" });
    if (tab === "home" && state) renderHome();
  }

  function segment(id, attr, cb) {
    $(id).addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      $(id).querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
      cb(b.dataset[attr]);
    });
  }

  function bind() {
    document.querySelectorAll(".tabbar button").forEach((b) => b.addEventListener("click", () => go(b.dataset.tab)));
    segment("rangeSeg", "r", (v) => { range = +v; renderHome(); });
    segment("kindSeg", "k", (v) => { kindF = v; renderSignals(); });
    segment("actSeg", "a", (v) => { actF = v; renderSignals(); });
    segment("pfSeg", "p", (v) => { pfTab = v; renderPortfolio(); });
    segment("hKindSeg", "k", (v) => (hKind = v));
    segment("curSeg", "c", (v) => { cur = v; localStorage.setItem("ia_cur", v); if (state) render(); });
    $("search").addEventListener("input", (e) => { query = e.target.value.trim().toLowerCase(); renderSignals(); });
    $("settingsBtn").addEventListener("click", () => openSettings());
    $("analyzeBtn").addEventListener("click", () => (STATIC ? runOnGitHub() : command("analyze")));
    $("exportBtn").addEventListener("click", () => Site.exportHoldings());
    $("hkeyInput").addEventListener("change", (e) => {
      const v = e.target.value.trim();
      if (v) localStorage.setItem("ia_hkey", v); else localStorage.removeItem("ia_hkey");
      load().then(() => toast(state && state.tg_error ? state.tg_error : v ? "Chave guardada neste browser." : "Chave apagada."));
    });
    $("importFile").addEventListener("change", async (e) => {
      const f = e.target.files[0]; e.target.value = "";
      if (!f) return;
      try { const n = Site.importHoldings(await f.text()); toast(`${n} posição(ões) importada(s).`); closeModals(); load(); }
      catch (err) { toast(`Erro: ${err.message}`); }
    });
    $("addHoldingBtn").addEventListener("click", () => openHolding());
    $("sheetClose").addEventListener("click", () => ($("sheetBg").hidden = true));
    $("sheetBg").addEventListener("click", (e) => { if (e.target === $("sheetBg")) $("sheetBg").hidden = true; });
    $("tokenInput").addEventListener("change", (e) => { token = e.target.value.trim(); localStorage.setItem("ia_token", token); load(); });

    document.addEventListener("click", (e) => {
      const t = e.target;
      if (t.closest("[data-close]") || t.classList.contains("modal-bg")) { closeModals(); return; }
      const goto = t.closest("[data-goto]");
      if (goto) {
        go(goto.dataset.goto);
        if (goto.dataset.filter) $("actSeg").querySelector(`[data-a="${goto.dataset.filter}"]`).click();
        return;
      }
      const an = t.closest("[data-analyze]");
      if (an) { if (STATIC) runOnGitHub(); else command("analyze", an.dataset.analyze); return; }
      const own = t.closest("[data-own]");
      if (own) { $("sheetBg").hidden = true; go("portfolio"); openHolding({ symbol: own.dataset.own.replace(/-USD$/, ""), kind: own.dataset.kind, price: +own.dataset.price }); return; }
      const rm = t.closest("[data-remove]");
      if (rm) {
        confirmBox(`Remover ${rm.dataset.sym}?`, "Deixas de receber alertas de venda para esta posição.", async () => {
          try { await api(`/api/holdings/${rm.dataset.remove}`, { method: "DELETE" }); toast("Posição removida."); load(); }
          catch (err) { toast(`Erro: ${err.message}`); }
        });
        return;
      }
      const cmd = t.closest("[data-cmd]");
      if (cmd) {
        const c = cmd.dataset.cmd;
        if (c === "close_all" || c === "reset_paper") {
          confirmBox(c === "close_all" ? "Fechar a carteira simulada?" : "Reiniciar a carteira simulada?",
            c === "close_all" ? "Vende todas as posições simuladas e põe o bot em pausa." : "Apaga posições, ordens e histórico simulados.", () => command(c));
        } else { closeModals(); command(c); }
        return;
      }
      const k = t.closest("[data-key]");
      if (k && !t.closest("button")) openAsset(k.dataset.key);
    });

    $("holdingForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target, toUsd = (v) => (v ? +v / fx() : null);
      const body = { symbol: f.symbol.value.trim(), kind: hKind, qty: +f.qty.value, entry: toUsd(f.entry.value),
        stop: toUsd(f.stop.value), target: toUsd(f.target.value), note: f.note.value.trim() };
      try {
        await api("/api/holdings", { method: "POST", body: JSON.stringify(body) });
        closeModals(); toast(STATIC ? "Posição guardada neste browser." : "Posição guardada. Vou analisá-la já."); load();
      } catch (err) { if (err.message !== "auth") toast(`Erro: ${err.message}`); }
    });

    document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeModals(); $("sheetBg").hidden = true; } });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
    window.addEventListener("resize", () => { clearTimeout(bind._r); bind._r = setTimeout(() => state && renderHome(), 200); });
  }

  // ------------------------------------------------------------ demo
  const Demo = (() => {
    let seed = 7;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    const now = Date.now() / 1000;
    const U = [["NVDA", "NVIDIA Corporation", "stock", 182], ["MSFT", "Microsoft", "stock", 512], ["AAPL", "Apple Inc.", "stock", 248],
      ["ASML", "ASML Holding", "stock", 1010], ["JPM", "JPMorgan Chase", "stock", 301], ["XOM", "Exxon Mobil", "stock", 108],
      ["TSLA", "Tesla", "stock", 395], ["LLY", "Eli Lilly", "stock", 910], ["BTC-USD", "BTC", "crypto", 98500],
      ["ETH-USD", "ETH", "crypto", 3650], ["SOL-USD", "SOL", "crypto", 212], ["LINK-USD", "LINK", "crypto", 24.6], ["DOGE-USD", "DOGE", "crypto", 0.31]];
    const ACTS = { NVDA: "buy", "SOL-USD": "buy", ASML: "buy", "BTC-USD": "add", MSFT: "hold", AAPL: "hold", "ETH-USD": "trim", XOM: "avoid", TSLA: "avoid", "DOGE-USD": "avoid" };
    const assets = U.map(([key, name, kind, px], i) => {
      const drift = ACTS[key] === "buy" || ACTS[key] === "add" ? 0.0016 : ACTS[key] === "avoid" ? -0.0012 : 0.0004;
      const closes = []; let p = px / Math.exp(drift * 365);
      for (let d = 365; d >= 0; d--) { p *= 1 + drift + (rnd() - 0.5) * (kind === "crypto" ? 0.06 : 0.03); closes.push([now - d * 86400, p]); }
      const last = closes[closes.length - 1][1];
      closes.forEach((c) => (c[1] *= px / last));
      const action = ACTS[key] || "hold";
      const final = { buy: 78, add: 71, hold: 56, trim: 44, sell: 30, avoid: 28 }[action] + Math.round(rnd() * 8);
      const sym = key.replace(/-USD$/, "");
      return { key, sym, name: kind === "crypto" ? sym : name, kind, price: px, ret_1d: (rnd() - 0.45) * 0.05, ret_1m: (rnd() - 0.4) * 0.2,
        rsi: 40 + rnd() * 30, quant: final - 4, final, action, confidence: 0.55 + rnd() * 0.3, stop: px * 0.9, target: px * 1.22,
        analyzed_at: now - 3600 * (1 + i), held: ["BTC-USD", "ETH-USD", "MSFT", "AAPL"].includes(key), market_open: true, horizon: "medium",
        reasons: ["acima da média de 50 dias", "MACD a subir", "momento 3m +18%"],
        thesis: { buy: "Tendência de fundo forte com momento a acelerar e notícias de procura acima do esperado. Entrada com stop curto abaixo da média de 50 dias.",
          add: "A tendência mantém-se intacta e o risco/retorno continua favorável para reforçar em recuos.",
          trim: "Subida muito rápida, RSI esticado e sentimento eufórico. Realizar parte do lucro e subir o stop.",
          avoid: "Abaixo das médias principais e com momento negativo. Esperar por uma base antes de entrar.",
          hold: "Sem vantagem clara agora. Manter e reavaliar se romper o máximo recente." }[action],
        sell_when: `Fecho diário abaixo de ${(px * 0.9).toFixed(px > 10 ? 0 : 3)} USD, ou ao chegar a ${(px * 1.22).toFixed(px > 10 ? 0 : 3)} USD vende metade.`, closes };
    });
    const by = Object.fromEntries(assets.map((a) => [a.key, a]));
    const holdings = [["BTC-USD", 0.15, 71000, "Binance"], ["MSFT", 12, 455, "Degiro"], ["ETH-USD", 2.5, 2400, ""], ["AAPL", 20, 262, "Trading 212"]].map(([k, q, e, note], i) => {
      const a = by[k];
      const h = { id: "demo" + i, key: k, sym: a.sym, kind: a.kind, name: a.name, qty: q, entry: e, note, price: a.price, value: q * a.price,
        pnl: q * (a.price - e), pnl_pct: a.price / e - 1, stop: Math.max(e * 0.92, a.price * 0.88), target: Math.max(a.price, e) * 1.2,
        action: a.action, final: a.final, confidence: a.confidence, sell_when: a.sell_when, thesis: a.thesis, alerts: [] };
      return h;
    });
    holdings[2].alerts = [{ owner: "tua", id: "demo2", key: "ETH-USD", sym: "ETH", rule: "ai", action: "trim", urgency: "medium", price: by["ETH-USD"].price, pnl_pct: holdings[2].pnl_pct,
      msg: "A análise recomenda vender parte (confiança 72%). Subida esticada (RSI 81) com 52% de lucro: realizar parte." }];
    holdings[3].action = "sell";
    holdings[3].alerts = [{ owner: "tua", id: "demo3", key: "AAPL", sym: "AAPL", rule: "stop", action: "sell", urgency: "high", price: by["AAPL"].price, pnl_pct: holdings[3].pnl_pct,
      msg: "Stop atingido (249 USD). Vender tudo." }];
    let eq = 10000; const hist = [];
    for (let t = now - 30 * 86400; t <= now; t += 3600 * 4) { eq *= 1 + (rnd() - 0.47) * 0.012; hist.push([t, eq]); }
    const positions = ["NVDA", "SOL-USD", "ASML"].map((k) => { const a = by[k], q = 1500 / a.price, e = a.price * 0.94;
      return { key: k, sym: a.sym, kind: a.kind, qty: q, entry: e, price: a.price, value: q * a.price, pnl: q * (a.price - e), pnl_pct: a.price / e - 1, stop: a.stop, target: a.target, action: a.action, final: a.final }; });
    const state = {
      mode: "paper", status: "running", last_tick: now - 40, last_error: "", eurusd: 1.085,
      analysis: { running: false, current: "", last_cycle: now - 900, next_cycle: now + 900, analyzed: 13, total: 13, buys: 3, sells: 1 },
      market: { SPY: { price: 668.2, ret_1d: 0.0042 }, "BTC-USD": { price: 98500, ret_1d: -0.013 } },
      portfolio: { equity: eq, cash: eq - positions.reduce((s, p) => s + p.value, 0), start: 10000, pnl_total: eq - 10000, pnl_day: eq - hist[hist.length - 7][1], fees: 18.4, realized: 212, positions },
      holdings, alerts: holdings.flatMap((h) => h.alerts), signals: assets.map(({ closes, ...r }) => r).sort((a, b) => b.final - a.final),
      buys: ["NVDA", "SOL-USD", "ASML"], sells: ["ETH-USD"],
      events: [
        { t: now - 600, level: "analysis", msg: "NVDA: COMPRAR (78%). Tendência de fundo forte com momento a acelerar.", key: "NVDA" },
        { t: now - 900, level: "analysis", msg: "ETH: VENDER PARTE (72%). Subida muito rápida, RSI esticado.", key: "ETH-USD" },
        { t: now - 1500, level: "trade", msg: "[Simulada] Compra SOL ≈ 1 500 USD", key: "SOL-USD" },
        { t: now - 5400, level: "info", msg: "Bot iniciado em modo PAPER." },
        { t: now - 86000, level: "info", msg: "Universo: 44 ações e 20 criptomoedas." }],
      trades: [{ t: now - 1500, key: "SOL-USD", sym: "SOL", side: "buy", usd: 1500, why: "Rompeu o máximo de 3 meses com volume." },
        { t: now - 90000, key: "TSLA", sym: "TSLA", side: "sell", usd: 1320, realized: -84, why: "Stop atingido." }],
      equity_history: hist,
      settings: { buy_score: 65, min_confidence: 0.5, poll_seconds: 300, analysis_minutes: 30, max_positions: 10, max_position_pct: 0.15, telegram: true },
    };
    const analysis = (a) => ({ mode: "ai", t: a.analyzed_at, manager: { action: a.action, confidence: a.confidence, horizon: "medium", entry_low: a.price * 0.97, entry_high: a.price,
      stop_loss: a.stop, take_profit: a.target, sell_when: a.sell_when, thesis: a.thesis, risks: ["Resultados trimestrais na próxima semana", "Mercado geral esticado"] },
      analysts: {
        technical: { stance: a.final > 60 ? "bullish" : a.final < 40 ? "bearish" : "neutral", score: Math.round((a.final - 50) * 2), confidence: 0.7, summary: "Preço acima das médias de 50 e 200 dias, com MACD positivo e RSI saudável.", points: a.reasons },
        news: { stance: "neutral", score: 12, confidence: 0.4, summary: "Manchetes mistas: procura forte, mas preocupações com valorização.", points: ["Analistas sobem preço-alvo", "Concorrência a aumentar"] },
        risk: { risk_level: a.kind === "crypto" ? "high" : "medium", stop_loss: a.stop, take_profit: a.target, max_position_pct: a.kind === "crypto" ? 0.06 : 0.12, confidence: 0.6, summary: "Stop a 2,5×ATR abaixo do preço; alvo com relação risco/retorno de 2:1.", points: [] } } });
    return {
      api: async (path, opts = {}) => {
        await new Promise((r) => setTimeout(r, 120));
        if (path === "/api/state") return state;
        if (path.startsWith("/api/asset/")) {
          const a = by[decodeURIComponent(path.slice(11))];
          if (!a) throw new Error("sem dados");
          const pos = holdings.find((h) => h.key === a.key);
          return { ...a, ind: { rsi: a.rsi, macd_hist: 0.8, sma50: a.price * 0.95, sma200: a.price * 0.85, atr_pct: 0.03, ret_1m: a.ret_1m, ret_3m: 0.12, ret_1y: 0.34, vol_30d: a.kind === "crypto" ? 0.62 : 0.31, drawdown: -0.06, volume_ratio: 1.3 },
            closes: a.closes, analysis: analysis(a),
            ...(a.kind === "stock" ? { tv_symbol: "NASDAQ:" + a.sym, tv_rating: a.final > 60 ? 0.55 : a.final < 40 ? -0.3 : 0.05, tv_label: a.final > 60 ? "Compra forte" : a.final < 40 ? "Venda" : "Neutro" } : {}),
            position: pos ? { source: "tua", entry: pos.entry } : null,
            news: [{ title: `${a.sym}: analysts raise targets after strong quarter`, link: "#", t: now - 7200 }, { title: `What's next for ${a.sym} after the recent rally`, link: "#", t: now - 86400 }] };
        }
        if (path === "/api/holdings" && opts.method === "POST") { throw new Error("na demonstração não dá para guardar. Liga o servidor."); }
        if (path === "/api/control") { if (JSON.parse(opts.body).action === "analyze") { state.analysis.running = true; setTimeout(() => { state.analysis.running = false; render(); }, 3000); } return { result: "ok" }; }
        throw new Error("indisponível na demonstração");
      },
    };
  })();


  // ------------------------------------------------------ site estático
  // No GitHub Pages não há servidor: lê os JSON publicados e guarda as tuas posições no browser.
  const Site = (() => {
    const KEY = "ia_holdings";
    const US = ["NASDAQ", "NYSE", "AMEX"];
    const SUFFIX = { LS: "EURONEXT", PA: "EURONEXT", AS: "EURONEXT", BR: "EURONEXT", DE: "XETR", F: "FWB", L: "LSE", MC: "BME", MI: "MIL", SW: "SIX", TO: "TSX", HK: "HKEX", T: "TSE" };
    const read = () => { try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch (_) { return []; } };
    const write = (hs) => localStorage.setItem(KEY, JSON.stringify(hs));
    const file = (k) => k.replace(/[^A-Za-z0-9.-]/g, "_");
    const symOf = (k) => (k.endsWith("-USD") ? k.slice(0, -4) : k.split(":").pop());
    const kindOf = (k) => (k.endsWith("-USD") ? "crypto" : "stock");
    function keyOf(symbol, kind) {
      const s = symbol.trim().toUpperCase();
      if (kind === "crypto") return s.replace(/-USD$/, "") + "-USD";
      if (s.includes(":")) { const [e, t] = s.split(":"); return US.includes(e) ? t : `${e}:${t}`; }
      const m = s.match(/^(.+)\.([A-Z]{1,2})$/);
      if (m && SUFFIX[m[2]]) return `${SUFFIX[m[2]]}:${m[1].replace(/-/g, ".")}`;
      return s.replace(/-/g, ".");
    }
    async function get(url) {
      const r = await fetch(`${url}?t=${Date.now()}`, { cache: "no-store" });
      if (!r.ok) throw new Error(r.status === 404 ? "o GitHub ainda não publicou a primeira análise (demora ~5 min)" : `HTTP ${r.status}`);
      return r.json();
    }
    const short = (v) => price(v);
    const b64 = (x) => Uint8Array.from(atob(x), (c) => c.charCodeAt(0));
    // Mesmo formato que bot/vault.py: PBKDF2-SHA256 → AES-256-GCM.
    async function decrypt(blob, pass) {
      const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(pass), "PBKDF2", false, ["deriveKey"]);
      const key = await crypto.subtle.deriveKey({ name: "PBKDF2", salt: b64(blob.salt), iterations: blob.iter || 200000, hash: "SHA-256" },
        base, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
      const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64(blob.iv) }, key, b64(blob.ct));
      return JSON.parse(new TextDecoder().decode(pt));
    }
    async function telegramHoldings() {
      const pass = localStorage.getItem("ia_hkey");
      if (!pass) return { items: [] };
      let blob;
      try { blob = await get("data/holdings.enc"); } catch (_) { return { items: [] }; }
      try { return { items: (await decrypt(blob, pass)).map((h) => ({ ...h, source: "telegram" })) }; }
      catch (_) { return { items: [], error: "A chave das posições do Telegram não está certa." }; }
    }

    function exitSignals(h, r, S) {
      const out = [], px = r.price, atr = r.atr || px * 0.04, high = Math.max(h.highest || px, px);
      if (h.stop && px <= h.stop) out.push({ rule: "stop", action: "sell", urgency: "high", msg: `Stop atingido (${short(h.stop)}). Vender tudo.` });
      else if (high >= h.entry + atr && px <= high - S.atr_trail_mult * atr && px > h.entry)
        out.push({ rule: "trailing", action: "sell", urgency: "high", msg: `Caiu ${S.atr_trail_mult}×ATR desde o máximo (${short(high)}). Proteger o lucro: vender.` });
      if (h.target && px >= h.target && !h.took_profit)
        out.push({ rule: "target", action: "trim", urgency: "medium", msg: `Alvo atingido (${short(h.target)}). Vender metade e subir o stop para a entrada.` });
      if (r.trend_broken && r.quant < S.exit_score)
        out.push({ rule: "trend", action: "sell", urgency: "medium", msg: "Tendência partida: abaixo da média de 50 dias com MACD negativo." });
      const pnl = px / h.entry - 1;
      if ((r.rsi || 0) > 78 && pnl > 0.15)
        out.push({ rule: "analysis", action: "trim", urgency: "medium", msg: `Subida esticada (RSI ${Math.round(r.rsi)}) com ${Math.round(pnl * 100)}% de lucro: realizar parte.` });
      return out;
    }

    function holdings(s, tg = []) {
      const by = Object.fromEntries(s.signals.map((r) => [r.key, r]));
      const S = { atr_trail_mult: 3, exit_score: 35, reward_risk: 2, ...s.settings }, local = read(), hs = local.concat(tg);
      const rows = hs.map((h) => {
        const r = by[h.key], sym = symOf(h.key), kind = kindOf(h.key);
        if (!r) return { ...h, sym, kind, name: sym, price: h.entry, value: h.qty * h.entry, pnl: 0, pnl_pct: 0, has_data: false, alerts: [],
          sell_when: "Sem dados: este ativo não está na lista que o bot acompanha. Junta-o à variável STOCKS no GitHub (Settings → Secrets and variables → Actions → Variables)." };
        const px = r.price;
        h.highest = Math.max(h.highest || h.entry, px);
        if (!h.user_stop && r.stop && r.stop > (h.stop || 0) && r.stop < px) h.stop = r.stop;
        // alvo: o teu, ou risco/retorno a partir da tua entrada (nunca abaixo do que pagaste)
        if (!h.user_target) h.target = Math.max(r.target, h.entry + S.reward_risk * Math.max(h.entry - (h.stop || r.stop), h.entry * 0.05));
        const alerts = exitSignals(h, r, S).map((a) => ({ owner: "tua", id: h.id, key: h.key, sym, ...a, price: px, pnl_pct: px / h.entry - 1 }));
        const sell = alerts.find((a) => a.action === "sell"), trim = alerts.find((a) => a.action === "trim");
        const action = sell ? "sell" : trim ? "trim" : r.action === "buy" || r.action === "add" ? "add" : "hold";
        return { ...h, sym, kind, name: r.name, price: px, value: h.qty * px, pnl: h.qty * (px - h.entry), pnl_pct: px / h.entry - 1, has_data: true,
          action, final: r.final, confidence: r.confidence, thesis: r.thesis, alerts,
          sell_when: `Vende tudo se fechar abaixo de ${short(h.stop)}. Ao chegar a ${short(h.target)} vende metade e sobe o stop para o preço de entrada. Vende também se a tendência partir (abaixo da média de 50 dias com MACD negativo).` };
      });
      write(local);
      return rows;
    }

    async function api(path, opts = {}) {
      const method = (opts.method || "GET").toUpperCase();
      if (path === "/api/state") {
        const s = await get("data/state.json");
        const tg = await telegramHoldings();
        s.tg_error = tg.error || "";
        const prev = state;
        state = s;   // os textos dos alertas usam o câmbio deste estado (fx())
        let mine;
        try { mine = holdings(s, tg.items); } finally { state = prev; }
        const keys = new Set(mine.map((h) => h.key));
        s.holdings = mine;
        s.alerts = mine.flatMap((h) => h.alerts).concat(s.alerts);
        s.signals.forEach((r) => { if (keys.has(r.key)) { r.held = true; if (r.action === "buy") r.action = "add"; } });
        s.buys = s.buys.filter((k) => !keys.has(k));
        return s;
      }
      if (path.startsWith("/api/asset/")) {
        const key = decodeURIComponent(path.slice(11));
        const d = await get(`data/asset/${file(key)}.json`);
        const h = read().concat((await telegramHoldings()).items).find((x) => x.key === key);
        if (h) d.position = { source: "tua", qty: h.qty, entry: h.entry, stop: h.stop, target: h.target };
        return d;
      }
      if (path === "/api/holdings" && method === "POST") {
        const b = JSON.parse(opts.body);
        if (!b.symbol || !/^[A-Za-z0-9.:_=^-]{1,24}$/.test(b.symbol.trim())) throw new Error("símbolo inválido");
        if (!(b.qty > 0) || !(b.entry > 0)) throw new Error("quantidade e preço têm de ser maiores que zero");
        if (b.stop && b.stop >= b.entry) throw new Error("o stop tem de ficar abaixo do preço de compra");
        const h = { id: Math.random().toString(36).slice(2, 10), key: keyOf(b.symbol, b.kind), qty: b.qty, entry: b.entry,
          stop: b.stop || null, target: b.target || null, user_stop: !!b.stop, user_target: !!b.target, note: b.note || "", added: Date.now() / 1000, highest: b.entry };
        write(read().concat(h));
        return h;
      }
      if (path.startsWith("/api/holdings/") && method === "DELETE") {
        const id = path.split("/").pop();
        write(read().filter((h) => h.id !== id));
        return { result: "ok" };
      }
      throw new Error("isto só existe com o servidor local (python -m bot)");
    }

    function exportHoldings() {
      const blob = new Blob([JSON.stringify(read(), null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob); a.download = "investai-posicoes.json"; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    }
    function importHoldings(text) {
      const arr = JSON.parse(text);
      if (!Array.isArray(arr) || arr.some((h) => !h || typeof h.key !== "string" || !(h.qty > 0) || !(h.entry > 0))) throw new Error("ficheiro inválido");
      const cur = read(), ids = new Set(cur.map((h) => h.id));
      const add = arr.filter((h) => !ids.has(h.id));
      write(cur.concat(add));
      return add.length;
    }
    return { api, exportHoldings, importHoldings };
  })();

  // ------------------------------------------------------------ arranque
  bind();
  load();
  setInterval(() => { if (!document.hidden && Date.now() - lastLoad >= (STATIC ? STATIC_REFRESH_MS : REFRESH_MS) - 500) load(); }, REFRESH_MS);
  // Isto era uma app instalável (PWA): apaga o service worker antigo que possa ter ficado.
  if ("serviceWorker" in navigator) navigator.serviceWorker.getRegistrations().then((rs) => rs.forEach((r) => r.unregister())).catch(() => {});
})();
