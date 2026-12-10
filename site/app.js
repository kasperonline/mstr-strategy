const STRATEGY_COLORS = {
  ensemble: "var(--btc)",
  regime_garch_kelly: "var(--blue)",
  mstr_btc_spread: "var(--green)",
  buy_and_hold: "var(--slate)",
};

const STRATEGY_ORDER = [
  "ensemble",
  "regime_garch_kelly",
  "mstr_btc_spread",
  "buy_and_hold",
];

const PAPER_STORAGE_KEY = "mstr_strategy_paper_v1";
const GEMINI_KEY_STORAGE = "mstr_strategy_gemini_key_v1";
const GEMINI_CHAT_STORAGE = "mstr_strategy_gemini_chat_v1";
const COST_RATE = 0.0028; // 0.15% FX + 0.10% commission + 0.03% half-spread

const state = {
  selectedId: "ensemble",
  chartMode: "equity",
  daily: null,
  backtest: null,
  paper: null,
  chatMessages: [],
  chatBusy: false,
  activateTabById: null,
};

const fmtDkk = (v, dec = 2) =>
  `${new Intl.NumberFormat("da-DK", { minimumFractionDigits: dec, maximumFractionDigits: dec }).format(Number(v || 0))} kr.`;

const fmtUsd = (v, dec = 2) =>
  `$${new Intl.NumberFormat("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec }).format(Number(v || 0))}`;

const fmtPct = (v, signed = false, dec = 1) => {
  const n = Number(v || 0);
  const p = signed && n > 0 ? "+" : "";
  return `${p}${n.toFixed(dec).replace(".", ",")}%`;
};

function defaultPaperState() {
  return {
    initialDkk: 10000,
    cashDkk: 10000,
    shares: 0,
    trades: [],
  };
}

function loadPaperState() {
  try {
    const raw = localStorage.getItem(PAPER_STORAGE_KEY);
    if (!raw) return defaultPaperState();
    const parsed = JSON.parse(raw);
    if (typeof parsed.cashDkk === "number" && typeof parsed.shares === "number") return parsed;
  } catch {
    // Ignore storage errors in private mode
  }
  return defaultPaperState();
}

function savePaperState() {
  try {
    localStorage.setItem(PAPER_STORAGE_KEY, JSON.stringify(state.paper));
  } catch {
    // Ignore storage errors
  }
}

function selectedCard() {
  if (!state.daily) return null;
  return state.daily.strategies.find((s) => s.id === state.selectedId) || state.daily.strategies[0];
}

function signalClass(code) {
  if (code === "BUY") return "sig-buy";
  if (code === "SELL" || code === "REDUCE") return "sig-sell";
  if (code === "HOLD") return "sig-hold";
  return "sig-cash";
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function renderSafeMarkdown(raw) {
  const safe = escapeHtml(raw).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  const lines = safe.split(/\r?\n/);
  let html = "";
  let inList = false;
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) {
      if (inList) { html += "</ul>"; inList = false; }
      continue;
    }
    if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${trimmed.slice(2)}</li>`;
    } else {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<p>${trimmed}</p>`;
    }
  }
  if (inList) html += "</ul>";
  return html;
}

function getGeminiKey() {
  try { return (localStorage.getItem(GEMINI_KEY_STORAGE) || "").trim(); } catch { return ""; }
}

function setGeminiKey(key) {
  try {
    if (key) localStorage.setItem(GEMINI_KEY_STORAGE, key.trim());
    else localStorage.removeItem(GEMINI_KEY_STORAGE);
  } catch { /* ignore */ }
}

function loadChatMessages() {
  try {
    const raw = localStorage.getItem(GEMINI_CHAT_STORAGE);
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr) ? arr : [];
  } catch { return []; }
}

function saveChatMessages() {
  try { localStorage.setItem(GEMINI_CHAT_STORAGE, JSON.stringify(state.chatMessages.slice(-24))); } catch { /* ignore */ }
}

/* ---------- Tabs ---------- */
function initTabs() {
  const tablist = document.querySelector('[role="tablist"]');
  const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
  const panels = tabs.map((t) => document.getElementById(t.id.replace("tab-", "panel-")));

  function activate(target, focus = false) {
    tabs.forEach((tab, i) => {
      const on = tab === target;
      tab.setAttribute("aria-selected", String(on));
      tab.tabIndex = on ? 0 : -1;
      if (on) {
        panels[i].removeAttribute("hidden");
        panels[i].tabIndex = 0;
      } else {
        panels[i].setAttribute("hidden", "until-found");
        panels[i].removeAttribute("tabindex");
      }
    });
    if (focus) {
      target.focus();
      target.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  }

  state.activateTabById = (tabId) => {
    const t = document.getElementById(tabId);
    if (t) activate(t, true);
  };

  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => activate(tab));
    tab.addEventListener("keydown", (e) => {
      let next = null;
      if (e.key === "ArrowRight") next = (i + 1) % tabs.length;
      if (e.key === "ArrowLeft") next = (i - 1 + tabs.length) % tabs.length;
      if (e.key === "Home") next = 0;
      if (e.key === "End") next = tabs.length - 1;
      if (next !== null) {
        e.preventDefault();
        activate(tabs[next], true);
      }
    });
    panels[i].addEventListener("beforematch", () => activate(tab));
  });
}

/* ---------- Native Reset Dialog ---------- */
function initResetDialog() {
  const dialog = document.getElementById("reset-dialog");
  document.getElementById("btn-open-reset").addEventListener("click", () => dialog.showModal());

  dialog.addEventListener("close", () => {
    const val = dialog.returnValue;
    dialog.returnValue = "";
    if (val !== "confirm") return;
    state.paper = defaultPaperState();
    savePaperState();
    renderPaper();
    showPaperNotice("Din browser paper-konto er nulstillet til 10.000,00 kr.");
  });

  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", (e) => { pressedOutside = outside(e); });
    dialog.addEventListener("pointerup", (e) => {
      if (pressedOutside && outside(e)) dialog.close();
    });
  }
}

function showPaperNotice(msg) {
  const el = document.getElementById("paper-notice");
  el.textContent = msg;
  el.hidden = false;
}

/* ---------- Rendering ---------- */
function renderHeader() {
  const m = state.daily.market;
  const q = state.daily.quant;
  document.getElementById("hdr-updated").textContent = `Daglige signaler · ${m.date}`;
  document.getElementById("hdr-mstr").textContent = `${fmtUsd(m.mstr_usd)} · ${fmtDkk(m.mstr_dkk, 0)}`;
  document.getElementById("hdr-btc").textContent = fmtUsd(m.btc_usd, 0);
  const vixEl = document.getElementById("hdr-vix");
  vixEl.textContent = Number(q.vix_close || 20).toFixed(1).replace(".", ",");
  vixEl.className = "num " + (q.vix_close >= 32 ? "neg" : q.vix_close >= 25 ? "t-btc" : "");
  document.getElementById("hdr-fx").textContent = Number(m.usddkk).toFixed(2).replace(".", ",");
}

function renderStrategyCards() {
  const grid = document.getElementById("strategy-grid");
  grid.innerHTML = "";
  const eq = currentPaperEquity();

  state.daily.strategies.forEach((s, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "strategy-card" + (s.id === state.selectedId ? " is-selected" : "");
    btn.setAttribute("role", "listitem");

    const wPct = Number(s.target_weight_pct || 0);
    const mstrAlloc = eq * (wPct / 100);
    const cashAlloc = eq - mstrAlloc;
    const retClass = s.backtest_return_pct >= 0 ? "pos" : "neg";

    btn.innerHTML = `
      <div class="card-top">
        <div class="card-name-group">
          <span class="card-idx num">${idx + 1}</span>
          <span class="card-name">${s.name}</span>
        </div>
        <span class="sig-status ${signalClass(s.signal)}">${s.action_da}</span>
      </div>
      <div class="card-alloc-row">
        <span class="card-pct num ${wPct > 0 ? "is-invested" : ""}">${Math.round(wPct)}% MSTR</span>
        <span class="muted small-text num">MSTR: ${fmtDkk(mstrAlloc, 0)} · Kontant: ${fmtDkk(cashAlloc, 0)}</span>
      </div>
      <div class="alloc-track">
        <div class="alloc-fill ${s.signal === "BUY" ? "is-buy" : ""}" style="width:${Math.min(100, Math.max(0, wPct))}%"></div>
      </div>
      <p class="card-reason">${s.reason_da}</p>
      <div class="card-foot num">
        <span class="${retClass}"><strong>5 år: ${fmtDkk(s.backtest_final_dkk, 0)} (${fmtPct(s.backtest_return_pct, true)})</strong></span>
        <span class="muted">Sharpe ${Number(s.backtest_sharpe).toFixed(2).replace(".", ",")}</span>
        <span class="neg">Max DD -${Number(s.backtest_max_dd_pct).toFixed(1).replace(".", ",")}%</span>
      </div>
    `;
    btn.addEventListener("click", () => {
      state.selectedId = s.id;
      renderStrategyCards();
      renderGuide();
      renderBacktestTable();
      renderChart();
      renderPaper();
      renderAudit();
    });
    grid.appendChild(btn);
  });
}

function renderGuide() {
  const s = selectedCard();
  const q = state.daily.quant;
  if (!s) return;

  document.getElementById("guide-title").textContent = `Dagens instruktion: ${s.name}`;
  const ivPart = q.atm_iv_pct > 0 ? ` · IV ${Math.round(q.atm_iv_pct)}%` : "";
  const zStr = `${q.spread_zscore >= 0 ? "+" : ""}${Number(q.spread_zscore).toFixed(2).replace(".", ",")}`;
  document.getElementById("guide-indicators").textContent =
    `GARCH ${Math.round(q.garch_ann_vol_pct)}%${ivPart} · VIX ${Number(q.vix_close).toFixed(1).replace(".", ",")} · z ${zStr}`;

  document.getElementById("guide-action").textContent = s.guide_action_da || s.reason_da;
  document.getElementById("guide-why").textContent = s.guide_why_da || "";
  document.getElementById("guide-watch").textContent = s.guide_watch_da || "";
}

function renderBacktestTable() {
  const bt = state.backtest;
  if (!bt) return;
  document.getElementById("bt-meta").textContent =
    `Out-of-sample periode: ${bt.eval_start_date} til ${bt.eval_end_date} (${bt.eval_days} handelsdage, startkapital ${fmtDkk(bt.config.initial_capital_dkk, 0)}).`;

  const tbody = document.getElementById("bt-table-body");
  tbody.innerHTML = "";
  for (const sid of STRATEGY_ORDER) {
    const row = bt.strategies[sid];
    if (!row) continue;
    const m = row.metrics;
    const tr = document.createElement("tr");
    if (sid === state.selectedId) tr.className = "is-active";
    const retCls = m.total_return_pct >= 0 ? "pos" : "neg";

    tr.innerHTML = `
      <th scope="row">${row.label}</th>
      <td class="num">${fmtDkk(m.final_equity_dkk)}</td>
      <td class="num ${retCls}">${fmtPct(m.total_return_pct, true)}</td>
      <td class="num ${retCls}">${fmtPct(m.cagr_pct, true)}</td>
      <td class="num">${m.sharpe_annual.toFixed(2).replace(".", ",")}</td>
      <td class="num">${m.sharpe_t_stat.toFixed(2).replace(".", ",")} (p=${m.sharpe_p_value.toFixed(3).replace(".", ",")})</td>
      <td class="num ${m.deflated_sharpe_pct >= 60 ? "pos" : ""}">${m.deflated_sharpe_pct.toFixed(1).replace(".", ",")}%</td>
      <td class="num neg">-${m.max_drawdown_pct.toFixed(1).replace(".", ",")}%</td>
      <td class="num">${fmtDkk(m.daily_var_95_dkk, 0)}</td>
      <td class="num">${row.total_trades}</td>
      <td class="num">${fmtDkk(row.total_cost_dkk, 0)}</td>
    `;
    tbody.appendChild(tr);
  }
}

function renderChart() {
  const bt = state.backtest;
  if (!bt) return;

  const svg = document.getElementById("main-chart");
  const legend = document.getElementById("chart-legend");
  const tooltip = document.getElementById("chart-tooltip");
  svg.innerHTML = "";
  legend.innerHTML = "";
  tooltip.hidden = true;

  const W = 960;
  const H = 330;
  const pad = { top: 18, right: 24, bottom: 32, left: 74 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const dates = bt.diagnostics.dates;
  const n = dates.length;
  if (n < 2) return;

  let series = [];
  let yFmt = (v) => v.toFixed(0);

  if (state.chartMode === "equity") {
    series = STRATEGY_ORDER.filter((id) => bt.strategies[id]).map((id) => ({
      id,
      label: bt.strategies[id].label,
      color: STRATEGY_COLORS[id],
      values: bt.strategies[id].equity_dkk,
      dashed: id === "buy_and_hold",
    }));
    yFmt = (v) => `${Math.round(v).toLocaleString("da-DK")} kr.`;
  } else if (state.chartMode === "drawdown") {
    series = STRATEGY_ORDER.filter((id) => bt.strategies[id]).map((id) => ({
      id,
      label: bt.strategies[id].label,
      color: STRATEGY_COLORS[id],
      values: bt.strategies[id].drawdown_pct.map((d) => -d),
      dashed: id === "buy_and_hold",
    }));
    yFmt = (v) => `${v.toFixed(0)}%`;
  } else {
    series = [
      { id: "spread_z", label: "MSTR/BTC spread z-score", color: "var(--btc)", values: bt.diagnostics.spread_zscore, dashed: false },
      { id: "bull_z", label: "HMM bull-sandsynlighed (skaleret -2 til +2)", color: "var(--green)", values: bt.diagnostics.bull_prob_pct.map((p) => (p / 100) * 4 - 2), dashed: true },
    ];
    yFmt = (v) => v.toFixed(1).replace(".", ",");
  }

  for (const s of series) {
    const item = document.createElement("span");
    item.className = "legend-item";
    item.innerHTML = `<span class="legend-swatch" style="background:${s.color}"></span><span>${s.label}</span>`;
    legend.appendChild(item);
  }

  let minY = Infinity;
  let maxY = -Infinity;
  for (const s of series) {
    for (const v of s.values) {
      if (v < minY) minY = v;
      if (v > maxY) maxY = v;
    }
  }
  if (state.chartMode === "drawdown") maxY = 0;
  if (maxY - minY < 1e-6) { minY -= 1; maxY += 1; }
  const marginY = (maxY - minY) * 0.08;
  const y0 = minY - marginY;
  const y1 = maxY + (state.chartMode === "drawdown" ? 0 : marginY);

  const xScale = (i) => pad.left + (i / (n - 1)) * plotW;
  const yScale = (v) => pad.top + ((y1 - v) / (y1 - y0)) * plotH;
  const ns = "http://www.w3.org/2000/svg";
  const addEl = (tag, attrs) => {
    const el = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    svg.appendChild(el);
    return el;
  };

  for (let i = 0; i <= 5; i++) {
    const val = y0 + (i / 5) * (y1 - y0);
    const y = yScale(val);
    addEl("line", { x1: pad.left, x2: W - pad.right, y1: y, y2: y, class: "chart-grid-line" });
    const txt = addEl("text", { x: pad.left - 8, y: y + 4, "text-anchor": "end", class: "chart-axis-text" });
    txt.textContent = yFmt(val);
  }

  for (let i = 0; i <= 5; i++) {
    const idx = Math.round((i / 5) * (n - 1));
    const anchor = i === 0 ? "start" : i === 5 ? "end" : "middle";
    const txt = addEl("text", { x: xScale(idx), y: H - 8, "text-anchor": anchor, class: "chart-axis-text" });
    txt.textContent = dates[idx];
  }

  for (const s of series) {
    const pts = s.values.map((v, i) => `${xScale(i).toFixed(1)},${yScale(v).toFixed(1)}`).join(" ");
    const attrs = {
      fill: "none",
      stroke: s.color,
      "stroke-width": s.id === state.selectedId || state.chartMode === "spread" ? "2.4" : "1.6",
      points: pts,
    };
    if (s.dashed) attrs["stroke-dasharray"] = "5 4";
    addEl("polyline", attrs);
  }

  const crosshair = addEl("line", {
    x1: pad.left, x2: pad.left, y1: pad.top, y2: H - pad.bottom,
    stroke: "var(--muted)", "stroke-width": "1", "stroke-dasharray": "2 2",
    visibility: "hidden",
  });

  const overlay = addEl("rect", { x: pad.left, y: pad.top, width: plotW, height: plotH, fill: "transparent", cursor: "crosshair" });
  overlay.addEventListener("pointermove", (e) => {
    const rect = svg.getBoundingClientRect();
    const relX = ((e.clientX - rect.left) / rect.width) * W;
    const idx = Math.round(Math.max(0, Math.min(1, (relX - pad.left) / plotW)) * (n - 1));
    const cx = xScale(idx);
    crosshair.setAttribute("x1", String(cx));
    crosshair.setAttribute("x2", String(cx));
    crosshair.setAttribute("visibility", "visible");

    let html = `<div class="chart-tooltip-date">${dates[idx]}</div>`;
    for (const s of series) {
      const v = s.values[idx];
      const valStr =
        state.chartMode === "equity" ? fmtDkk(v, 0)
        : state.chartMode === "drawdown" ? `${v.toFixed(1).replace(".", ",")}%`
        : s.id === "bull_z" ? `${bt.diagnostics.bull_prob_pct[idx].toFixed(0)}% bull`
        : `z = ${v >= 0 ? "+" : ""}${v.toFixed(2).replace(".", ",")}`;
      html += `<div class="chart-tooltip-row"><span style="color:${s.color}">${s.label.split(" ")[0]}</span><strong class="num">${valStr}</strong></div>`;
    }
    tooltip.innerHTML = html;
    tooltip.hidden = false;
  });

  overlay.addEventListener("pointerleave", () => {
    crosshair.setAttribute("visibility", "hidden");
    tooltip.hidden = true;
  });
}

/* ---------- Browser Paper Simulator ---------- */
function currentPaperEquity() {
  if (!state.paper || !state.daily) return 10000;
  return state.paper.cashDkk + state.paper.shares * state.daily.market.mstr_dkk;
}

function renderPaper() {
  const m = state.daily.market;
  const s = selectedCard();
  const p = state.paper;
  const posVal = p.shares * m.mstr_dkk;
  const eq = p.cashDkk + posVal;
  const pnl = eq - p.initialDkk;
  const pnlPct = (pnl / p.initialDkk) * 100;
  const curW = eq > 0 ? (posVal / eq) * 100 : 0;

  document.getElementById("pap-equity").textContent = fmtDkk(eq);
  document.getElementById("pap-cash").textContent = fmtDkk(p.cashDkk);
  document.getElementById("pap-shares").textContent = `${p.shares.toFixed(4).replace(".", ",")} stk. (${fmtDkk(posVal, 0)})`;

  const pnlEl = document.getElementById("pap-pnl");
  pnlEl.textContent = `${fmtDkk(pnl)} (${fmtPct(pnlPct, true)})`;
  pnlEl.className = "num " + (pnl >= 0 ? "pos" : "neg");

  document.getElementById("pap-weights").textContent = `${curW.toFixed(1).replace(".", ",")}% / ${s.target_weight_pct.toFixed(0)}%`;
  document.getElementById("btn-rebalance").textContent = `Rebalancer (${s.name})`;

  const tbody = document.getElementById("trades-body");
  if (!p.trades.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted">Ingen handler endnu. Vælg en strategi ovenfor og tryk på "Rebalancer (${s.name})".</td></tr>`;
    return;
  }

  tbody.innerHTML = p.trades
    .map(
      (t) => `
      <tr>
        <th scope="row">${t.date}</th>
        <td class="${t.side === "buy" ? "pos" : "neg"}">${t.side === "buy" ? "KØB" : "SALG"}</td>
        <td class="num">${t.shares.toFixed(4).replace(".", ",")}</td>
        <td class="num">${fmtUsd(t.priceUsd)}</td>
        <td class="num">${fmtDkk(t.notionalDkk)}</td>
        <td class="num">${fmtDkk(t.costDkk)}</td>
        <td class="num">${t.newWeightPct.toFixed(1).replace(".", ",")}%</td>
        <td>${t.strategy}</td>
      </tr>`
    )
    .join("");
}

function rebalanceBrowserPaper() {
  const m = state.daily.market;
  const s = selectedCard();
  const p = state.paper;
  const eq = currentPaperEquity();
  const targetW = s.target_weight_pct / 100;
  const curW = eq > 0 ? (p.shares * m.mstr_dkk) / eq : 0;

  if (Math.abs(targetW - curW) < 0.03 && !(targetW === 0 && p.shares > 1e-6)) {
    showPaperNotice(`Kontoen matcher allerede målvægten for ${s.name} (${s.target_weight_pct.toFixed(0)}% MSTR).`);
    return;
  }

  const targetShares = (eq * targetW) / m.mstr_dkk;
  const deltaShares = targetShares - p.shares;
  const side = deltaShares > 0 ? "buy" : "sell";
  let qty = Math.abs(deltaShares);

  if (side === "buy") {
    const maxQty = p.cashDkk / (m.mstr_dkk * (1 + COST_RATE));
    qty = Math.min(qty, Math.max(0, maxQty));
  } else {
    qty = Math.min(qty, p.shares);
  }

  const notionalDkk = qty * m.mstr_dkk;
  if (notionalDkk < 50) {
    showPaperNotice("Beløbet er under 50 kr. Ingen handel udført.");
    return;
  }

  const costDkk = notionalDkk * COST_RATE;
  if (side === "buy") {
    p.cashDkk = Math.max(0, p.cashDkk - notionalDkk - costDkk);
    p.shares += qty;
  } else {
    p.shares = Math.max(0, p.shares - qty);
    p.cashDkk += notionalDkk - costDkk;
  }

  const newEq = p.cashDkk + p.shares * m.mstr_dkk;
  const newWeightPct = newEq > 0 ? ((p.shares * m.mstr_dkk) / newEq) * 100 : 0;

  p.trades.unshift({
    date: m.date,
    side,
    shares: qty,
    priceUsd: m.mstr_usd,
    notionalDkk,
    costDkk,
    newWeightPct,
    strategy: s.name,
  });
  p.trades = p.trades.slice(0, 50);
  savePaperState();
  renderStrategyCards();
  renderPaper();
  showPaperNotice(
    `${side === "buy" ? "Købte" : "Solgte"} ${qty.toFixed(4).replace(".", ",")} MSTR (${fmtDkk(notionalDkk)}, omkostning ${fmtDkk(costDkk)}).`
  );
}

function renderAudit() {
  const bt = state.backtest;
  const q = state.daily.quant;
  if (!bt || !bt.strategies[state.selectedId]) return;
  const m = bt.strategies[state.selectedId].metrics;

  const ivText = q.atm_iv_pct > 0
    ? `${q.atm_iv_pct.toFixed(1).replace(".", ",")}% (${q.iv_expiry}, VRP ${q.iv_vrp_pct >= 0 ? "+" : ""}${q.iv_vrp_pct.toFixed(1).replace(".", ",")}%)`
    : "Ikke tilgængelig";

  const rows = [
    ["Årlig Sharpe ratio", m.sharpe_annual.toFixed(3).replace(".", ","), m.formulas_used.sharpe_annual, "Risikojusteret afkast over 3% risikofri rente."],
    ["Sharpe t-stat og p-værdi", `${m.sharpe_t_stat.toFixed(2).replace(".", ",")} (p = ${m.sharpe_p_value.toFixed(4).replace(".", ",")})`, m.formulas_used.sharpe_t_stat, "Tester om strategiens edge er statistisk forskellig fra nul."],
    ["Deflated Sharpe Ratio (DSR)", `${m.deflated_sharpe_pct.toFixed(1).replace(".", ",")}%`, m.formulas_used.deflated_sharpe_pct, `Korrigerer for skævhed, kurtosis og 4 testede strategier (nul-Sharpe ${m.expected_max_sharpe_null.toFixed(2).replace(".", ",")}).`],
    ["Multiple-testing falsk vinder", `${m.multiple_testing_false_win_pct.toFixed(1).replace(".", ",")}%`, m.formulas_used.multiple_testing_false_win_pct, "Sandsynlighed for mindst én tilfældig vinder ved 4 strategier (alpha 5%)."],
    ["Options ATM IV (Level 7)", ivText, "qtmath.derivatives.implied_vol", "Black-Scholes implied volatility fra MSTR's nærmeste 30-dages call-option."],
    ["Maksimal drawdown", `-${m.max_drawdown_pct.toFixed(2).replace(".", ",")}%`, m.formulas_used.max_drawdown_pct, "Største top-til-bund fald i DKK over hele 5-års perioden."],
    ["Daglig 95% VaR / ES", `${fmtDkk(m.daily_var_95_dkk, 0)} / ${fmtDkk(m.daily_es_95_dkk, 0)}`, `${m.formulas_used.daily_var_95_dkk} & parametric_es`, "Forventet dagligt tab ved 95% konfidensniveau i DKK."],
    ["Beta og Alpha mod BTC", `Beta ${m.beta_vs_btc.toFixed(2).replace(".", ",")} · Alpha ${fmtPct(m.alpha_vs_btc_pct, true)}`, `${m.formulas_used.beta_vs_btc} & alpha`, "Følsomhed over for Bitcoin og merafkast ud over BTC-beta."],
  ];

  document.getElementById("audit-body").innerHTML = rows
    .map(([name, val, fn, desc]) => `<tr><th scope="row">${name}</th><td class="num">${val}</td><td><code>${fn}</code></td><td>${desc}</td></tr>`)
    .join("");
}

function renderBriefing() {
  const b = state.daily?.briefing;
  const bodyEl = document.getElementById("briefing-body");
  const srcEl = document.getElementById("briefing-source");
  if (!b || !b.text) {
    bodyEl.textContent = "Ingen daglig briefing tilgængelig endnu.";
    return;
  }
  srcEl.textContent = b.source === "gemini"
    ? `Google Gemini (${b.model}) · ${b.date}`
    : `Daglig kvant-opsummering · ${b.date}`;
  bodyEl.innerHTML = renderSafeMarkdown(b.text);
  bodyEl.className = "briefing-body";
}

function buildGeminiContextPrompt(userText) {
  const m = state.daily.market;
  const q = state.daily.quant;
  const sSel = selectedCard();
  const lines = [
    "Du er en venlig, klar og ærlig dansk kvant-rådgiver inde i web-appen 'MSTR Strategy'.",
    "Svar kort, overskueligt og på brugerens sprog (standard dansk) med korte punkter og konkret hverdags-dansk. Ingen kodeblokke.",
    "",
    `LIVE DATA (${m.date}): MSTR $${m.mstr_usd} (${m.mstr_dkk} kr.) | BTC $${m.btc_usd} (gap ${q.btc_gap_pct}%) | USD/DKK ${m.usddkk} | VIX ${q.vix_close} (${q.macro_da})`,
    `KVANT (qtmath): HMM ${q.regime_da} (${q.bull_prob_pct}% bull) | GARCH vol ${q.garch_ann_vol_pct}% | Options IV ${q.atm_iv_pct}% (VRP ${q.iv_vrp_pct}%) | Spread z ${q.spread_zscore} (korr ${q.spread_corr}, half-life ${q.half_life_days}d) | Kelly ${q.kelly_pct}%`,
    `VALGT STRATEGI: ${sSel.name} (${sSel.action_da}, ${sSel.target_weight_pct}% MSTR)`,
    "",
    "5-ÅRS STRATEGIER:",
  ];
  for (const s of state.daily.strategies) {
    lines.push(
      `- ${s.name}: ${s.action_da} (${s.target_weight_pct}% MSTR) | 5 år: ${s.backtest_final_dkk} kr. (${s.backtest_return_pct}%, Sharpe ${s.backtest_sharpe}, DSR ${s.backtest_dsr_pct}%, MaxDD -${s.backtest_max_dd_pct}%)`
    );
  }
  const recent = state.chatMessages.slice(-6);
  if (recent.length > 0) {
    lines.push("", "SENESTE SAMTALE:");
    for (const msg of recent) {
      lines.push(`${msg.role === "user" ? "Bruger" : "Gemini"}: ${msg.text}`);
    }
  }
  lines.push("", "BRUGERENS SPØRGSMÅL:", userText);
  return lines.join("\n");
}

function renderChat() {
  const hasKey = getGeminiKey().length > 0;
  document.getElementById("chat-key-banner").hidden = hasKey;
  document.getElementById("chat-starters").hidden = !hasKey;
  document.getElementById("btn-open-key").textContent = hasKey ? "API-nøgle aktiv" : "Indstil API-nøgle";
  document.getElementById("chat-input").disabled = !hasKey || state.chatBusy;
  document.getElementById("btn-send-chat").disabled = !hasKey || state.chatBusy;

  const log = document.getElementById("chat-log");
  if (!state.chatMessages.length) {
    log.innerHTML = hasKey
      ? `<p class="muted small-text">Klar! Tryk på et hurtigt spørgsmål ovenfor, eller skriv dit eget spørgsmål nederst.</p>`
      : "";
    return;
  }

  log.innerHTML = state.chatMessages
    .map((m) => `
      <div class="chat-msg ${m.role === "user" ? "is-user" : "is-assistant"}">
        <div class="chat-msg-head">
          <span class="chat-msg-role">${m.role === "user" ? "Dig" : escapeHtml(m.model || "Gemini AI")}</span>
          <span class="muted num">${escapeHtml(m.time || "")}</span>
        </div>
        <div class="chat-msg-body">${m.role === "user" ? `<p>${escapeHtml(m.text)}</p>` : renderSafeMarkdown(m.text)}</div>
      </div>`)
    .join("");
  log.scrollTop = log.scrollHeight;
}

async function sendGeminiQuestion(question) {
  const key = getGeminiKey();
  const q = question.trim();
  if (!key || !q || state.chatBusy) return;

  const model = document.getElementById("gemini-model").value || "gemini-2.5-flash";
  const nowStr = new Date().toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit" });
  const prompt = buildGeminiContextPrompt(q);

  state.chatMessages.push({ role: "user", text: q, time: nowStr });
  saveChatMessages();
  state.chatBusy = true;
  renderChat();

  const statusEl = document.getElementById("chat-status");
  statusEl.textContent = `Gemini (${model}) analyserer dagens qtmath-tal...`;
  statusEl.hidden = false;

  try {
    const url = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent?key=${encodeURIComponent(key)}`;
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        contents: [{ role: "user", parts: [{ text: prompt }] }],
        generationConfig: { temperature: 0.4, maxOutputTokens: 700 },
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error?.message || `HTTP ${res.status}`);
    }
    const parts = data.candidates?.[0]?.content?.parts || [];
    const reply = parts.map((p) => p.text || "").join("").trim();
    if (!reply) throw new Error("Gemini returnerede et tomt svar.");

    state.chatMessages.push({
      role: "assistant",
      model,
      text: reply,
      time: new Date().toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit" }),
    });
    saveChatMessages();
    statusEl.hidden = true;
  } catch (err) {
    statusEl.textContent = `Gemini-fejl: ${err.message}`;
    statusEl.hidden = false;
  } finally {
    state.chatBusy = false;
    renderChat();
  }
}

function initKeyDialog() {
  const dialog = document.getElementById("key-dialog");
  const input = document.getElementById("gemini-key-input");
  const openModal = () => {
    input.value = getGeminiKey();
    dialog.showModal();
  };

  document.getElementById("btn-open-key").addEventListener("click", openModal);
  document.getElementById("btn-setup-key-cta").addEventListener("click", openModal);

  dialog.addEventListener("close", () => {
    const val = dialog.returnValue;
    dialog.returnValue = "";
    if (val === "save") {
      setGeminiKey(input.value.trim());
      renderChat();
    } else if (val === "remove") {
      setGeminiKey("");
      renderChat();
    }
  });

  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", (e) => { pressedOutside = outside(e); });
    dialog.addEventListener("pointerup", (e) => {
      if (pressedOutside && outside(e)) dialog.close();
    });
  }
}

/* ---------- Boot ---------- */
async function boot() {
  initTabs();
  initResetDialog();
  initKeyDialog();
  state.paper = loadPaperState();
  state.chatMessages = loadChatMessages();

  document.getElementById("btn-jump-chat").addEventListener("click", () => {
    if (state.activateTabById) state.activateTabById("tab-chat");
  });

  document.querySelectorAll(".starter-btn").forEach((btn) => {
    btn.addEventListener("click", () => sendGeminiQuestion(btn.dataset.prompt || ""));
  });

  document.getElementById("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = document.getElementById("chat-input");
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    sendGeminiQuestion(text);
  });

  document.getElementById("btn-clear-chat").addEventListener("click", () => {
    state.chatMessages = [];
    saveChatMessages();
    document.getElementById("chat-status").hidden = true;
    renderChat();
  });

  document.querySelectorAll('input[name="chart-mode"]').forEach((r) => {
    r.addEventListener("change", (e) => {
      state.chartMode = e.target.value;
      renderChart();
    });
  });

  document.getElementById("btn-rebalance").addEventListener("click", rebalanceBrowserPaper);

  const [dailyRes, btRes] = await Promise.all([
    fetch("./data/daily.json"),
    fetch("./data/backtest.json"),
  ]);
  if (!dailyRes.ok || !btRes.ok) {
    document.getElementById("strategy-grid").innerHTML =
      `<div class="loading-box neg">Kunne ikke indlæse markedsdata (daily.json / backtest.json).</div>`;
    return;
  }

  state.daily = await dailyRes.json();
  state.backtest = await btRes.json();

  renderHeader();
  renderStrategyCards();
  renderGuide();
  renderBriefing();
  renderBacktestTable();
  renderChart();
  renderPaper();
  renderAudit();
  renderChat();
}

boot();
