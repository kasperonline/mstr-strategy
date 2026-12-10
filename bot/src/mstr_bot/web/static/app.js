const STRATEGY_COLORS = {
  ensemble: "var(--accent)",
  regime_garch_kelly: "var(--blue)",
  mstr_btc_spread: "var(--amber)",
  buy_and_hold: "var(--slate-line)",
};

const STRATEGY_ORDER = [
  "ensemble",
  "regime_garch_kelly",
  "mstr_btc_spread",
  "buy_and_hold",
];

const state = {
  strategy: "ensemble",
  chartMode: "equity",
  backtest: null,
  signal: null,
  paper: null,
};

const fmtDkk = (v) =>
  `${new Intl.NumberFormat("da-DK", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Number(v || 0))} kr.`;

const fmtUsd = (v) =>
  `$${new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Number(v || 0))}`;

const fmtPct = (v, signed = false) => {
  const n = Number(v || 0);
  const prefix = signed && n > 0 ? "+" : "";
  return `${prefix}${n.toFixed(2).replace(".", ",")}%`;
};

function showStatus(msg, kind = "info") {
  const el = document.getElementById("status-banner");
  el.textContent = msg;
  el.className = "status-banner" + (kind === "error" ? " is-error" : kind === "ok" ? " is-ok" : "");
  el.hidden = false;
}

function clearStatus() {
  const el = document.getElementById("status-banner");
  el.hidden = true;
}

async function fetchJson(url, options = {}) {
  const res = await fetch(url, options);
  const payload = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(payload.detail || `HTTP ${res.status}`);
  }
  return payload;
}

/* ---------- Accessible Tabs with hidden="until-found" & keyboard nav ---------- */
function initTabs() {
  const tablist = document.querySelector('[role="tablist"]');
  const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
  const panels = tabs.map((t) => document.getElementById(t.id.replace("tab-", "panel-")));

  function activateTab(selectedTab, focusTab = false) {
    tabs.forEach((tab, idx) => {
      const active = tab === selectedTab;
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
      const panel = panels[idx];
      if (active) {
        panel.removeAttribute("hidden");
        panel.tabIndex = 0;
      } else {
        panel.setAttribute("hidden", "until-found");
        panel.removeAttribute("tabindex");
      }
    });
    if (focusTab) {
      selectedTab.focus();
      selectedTab.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  }

  tabs.forEach((tab, idx) => {
    tab.addEventListener("click", () => activateTab(tab));
    tab.addEventListener("keydown", (e) => {
      let nextIdx = null;
      if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
      if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
      if (e.key === "Home") nextIdx = 0;
      if (e.key === "End") nextIdx = tabs.length - 1;
      if (nextIdx !== null) {
        e.preventDefault();
        activateTab(tabs[nextIdx], true);
      }
    });
    panels[idx].addEventListener("beforematch", () => activateTab(tab));
  });
}

/* ---------- Native <dialog> with closedby fallback ---------- */
function initResetDialog() {
  const dialog = document.getElementById("reset-dialog");
  const openBtn = document.getElementById("btn-open-reset");

  openBtn.addEventListener("click", () => {
    document.getElementById("reset-strategy").value = state.paper?.active_strategy || state.strategy;
    dialog.showModal();
  });

  dialog.addEventListener("close", async () => {
    const val = dialog.returnValue;
    dialog.returnValue = "";
    if (val !== "confirm") return;
    const capital = Number(document.getElementById("reset-capital").value) || 10000;
    const strategy = document.getElementById("reset-strategy").value;
    try {
      showStatus("Nulstiller paper-konto...");
      state.paper = await fetchJson("/api/paper/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ capital_dkk: capital, strategy }),
      });
      renderPaper();
      renderTopKpis();
      showStatus(`Paper-konto nulstillet til ${fmtDkk(capital)}.`, "ok");
    } catch (err) {
      showStatus(`Kunne ikke nulstille konto: ${err.message}`, "error");
    }
  });

  // Fallback for browsers without closedby="any"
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

/* ---------- Rendering ---------- */
function renderHeaderAndKpis() {
  const s = state.signal;
  if (s) {
    document.getElementById("hdr-mstr").textContent = `${fmtUsd(s.mstr_usd)} (${fmtDkk(s.mstr_dkk)})`;
    document.getElementById("hdr-btc").textContent = fmtUsd(s.btc_usd);
    document.getElementById("hdr-fx").textContent = s.usddkk.toFixed(4).replace(".", ",");
    document.getElementById("hdr-date").textContent = s.date;

    document.getElementById("kpi-weight").textContent = `${s.target_weight_pct.toFixed(1).replace(".", ",")}%`;
    document.getElementById("kpi-action").textContent = s.action_label;
    document.getElementById("kpi-regime").textContent = s.regime_label;
    document.getElementById("kpi-garch").textContent =
      `GARCH vol ${s.garch_annual_vol_pct.toFixed(1).replace(".", ",")}% årlig | Bull ${s.bull_prob_pct.toFixed(0)}%`;
  }
  renderTopKpis();
}

function renderTopKpis() {
  const p = state.paper;
  if (!p) return;
  const eqEl = document.getElementById("kpi-equity");
  eqEl.textContent = fmtDkk(p.equity_dkk);
  const subEl = document.getElementById("kpi-equity-sub");
  subEl.textContent = `P&L ${fmtDkk(p.pnl_dkk)} (${fmtPct(p.pnl_pct, true)}) | ${p.current_weight_pct.toFixed(1).replace(".", ",")}% i MSTR`;
  subEl.className = "kpi-sub num " + (p.pnl_dkk >= 0 ? "pos" : "neg");

  document.getElementById("kpi-var").textContent = fmtDkk(p.daily_var_95_dkk);
  document.getElementById("kpi-es").textContent = `Expected Shortfall (95%): ${fmtDkk(p.daily_es_95_dkk)}`;
}

function createCell(tag, text, className = "", scope = null) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (scope) el.setAttribute("scope", scope);
  el.textContent = String(text ?? "");
  return el;
}

function renderBacktestTable() {
  const bt = state.backtest;
  if (!bt) return;
  const brokerName = bt.broker?.name_da || "Saxo Bank (DKK / ASK)";
  document.getElementById("bt-meta").textContent =
    `Next-Day Open (nul look-ahead): ${bt.eval_start_date} til ${bt.eval_end_date} (${bt.eval_days} dage, ${fmtDkk(bt.config.initial_capital_dkk)}, ${brokerName}).`;

  const tbody = document.getElementById("bt-table-body");
  tbody.replaceChildren();

  for (const sid of STRATEGY_ORDER) {
    const row = bt.strategies[sid];
    if (!row) continue;
    const m = row.metrics;
    const tr = document.createElement("tr");
    if (sid === state.strategy) tr.className = "is-active";

    const retClass = m.total_return_pct >= 0 ? "pos" : "neg";
    const dsrClass = m.deflated_sharpe_pct >= 50 ? "pos" : "warn";

    tr.append(
      createCell("th", row.label, "", "row"),
      createCell("td", fmtDkk(m.final_equity_dkk), "num"),
      createCell("td", fmtPct(m.total_return_pct, true), `num ${retClass}`),
      createCell("td", fmtPct(m.cagr_pct, true), `num ${retClass}`),
      createCell("td", m.sharpe_annual.toFixed(2), "num"),
      createCell("td", `${m.sharpe_t_stat.toFixed(2)} (p=${m.sharpe_p_value.toFixed(3)})`, "num"),
      createCell("td", `${m.deflated_sharpe_pct.toFixed(1)}%`, `num ${dsrClass}`),
      createCell("td", `-${m.max_drawdown_pct.toFixed(1)}%`, "num neg"),
      createCell("td", fmtDkk(m.daily_var_95_dkk), "num"),
      createCell("td", String(row.total_trades), "num"),
      createCell("td", `${fmtDkk(row.total_cost_dkk)} (K:${Math.round(row.total_commission_dkk || 0)} FX:${Math.round(row.total_fx_fee_dkk || 0)})`, "num"),
    );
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
  const H = 340;
  const pad = { top: 20, right: 24, bottom: 34, left: 74 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const dates = bt.diagnostics.dates;
  const n = dates.length;
  if (n < 2) return;

  let series = [];
  let yFmt = (v) => v.toFixed(0);
  let invertSign = false;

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
    invertSign = true;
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
      {
        id: "spread_z",
        label: "MSTR/BTC spread z-score",
        color: "var(--amber)",
        values: bt.diagnostics.spread_zscore,
        dashed: false,
      },
      {
        id: "bull_z",
        label: "HMM bull-sandsynlighed (skaleret -2 til +2)",
        color: "var(--accent)",
        values: bt.diagnostics.bull_prob_pct.map((p) => (p / 100) * 4 - 2),
        dashed: true,
      },
    ];
    yFmt = (v) => v.toFixed(1);
  }

  // Legend (XSS-safe)
  for (const s of series) {
    const item = document.createElement("span");
    item.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = "legend-swatch";
    sw.style.background = s.color;
    const lbl = document.createElement("span");
    lbl.textContent = s.label;
    item.append(sw, lbl);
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
  if (state.chartMode === "drawdown") {
    maxY = 0;
  }
  if (maxY - minY < 1e-6) {
    minY -= 1;
    maxY += 1;
  }
  const marginY = (maxY - minY) * 0.08;
  const y0 = minY - (invertSign ? marginY : marginY);
  const y1 = maxY + (invertSign ? 0 : marginY);

  const xScale = (i) => pad.left + (i / (n - 1)) * plotW;
  const yScale = (v) => pad.top + ((y1 - v) / (y1 - y0)) * plotH;

  const ns = "http://www.w3.org/2000/svg";
  const addEl = (tag, attrs) => {
    const el = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    svg.appendChild(el);
    return el;
  };

  // Horizontal grid lines + y labels
  const ticks = 5;
  for (let i = 0; i <= ticks; i++) {
    const val = y0 + (i / ticks) * (y1 - y0);
    const y = yScale(val);
    addEl("line", { x1: pad.left, x2: W - pad.right, y1: y, y2: y, class: "chart-grid-line" });
    const txt = addEl("text", { x: pad.left - 8, y: y + 4, "text-anchor": "end", class: "chart-axis-text" });
    txt.textContent = yFmt(val);
  }

  // X date labels
  const xTicks = 5;
  for (let i = 0; i <= xTicks; i++) {
    const idx = Math.round((i / xTicks) * (n - 1));
    const x = xScale(idx);
    const anchor = i === 0 ? "start" : i === xTicks ? "end" : "middle";
    const txt = addEl("text", { x, y: H - 10, "text-anchor": anchor, class: "chart-axis-text" });
    txt.textContent = dates[idx];
  }

  // Series paths
  for (const s of series) {
    const pts = s.values.map((v, i) => `${xScale(i).toFixed(1)},${yScale(v).toFixed(1)}`).join(" ");
    const attrs = {
      fill: "none",
      stroke: s.color,
      "stroke-width": s.id === state.strategy || state.chartMode === "spread" ? "2.4" : "1.7",
      points: pts,
    };
    if (s.dashed) attrs["stroke-dasharray"] = "5 4";
    addEl("polyline", attrs);
  }

  // Interactive hover crosshair
  const crosshair = addEl("line", {
    x1: pad.left, x2: pad.left, y1: pad.top, y2: H - pad.bottom,
    stroke: "var(--muted)", "stroke-width": "1", "stroke-dasharray": "2 2",
    visibility: "hidden",
  });

  const overlay = addEl("rect", {
    x: pad.left, y: pad.top, width: plotW, height: plotH,
    fill: "transparent", cursor: "crosshair",
  });

  overlay.addEventListener("pointermove", (e) => {
    const rect = svg.getBoundingClientRect();
    const relX = ((e.clientX - rect.left) / rect.width) * W;
    const frac = Math.max(0, Math.min(1, (relX - pad.left) / plotW));
    const idx = Math.round(frac * (n - 1));
    const cx = xScale(idx);

    crosshair.setAttribute("x1", String(cx));
    crosshair.setAttribute("x2", String(cx));
    crosshair.setAttribute("visibility", "visible");

    tooltip.replaceChildren();
    const dateDiv = document.createElement("div");
    dateDiv.className = "chart-tooltip-date";
    dateDiv.textContent = String(dates[idx]);
    tooltip.appendChild(dateDiv);
    for (const s of series) {
      const v = s.values[idx];
      let valStr;
      if (state.chartMode === "equity") valStr = fmtDkk(v);
      else if (state.chartMode === "drawdown") valStr = `${v.toFixed(1)}%`;
      else if (s.id === "bull_z") valStr = `${bt.diagnostics.bull_prob_pct[idx].toFixed(0)}% lav-vol`;
      else valStr = `z = ${v >= 0 ? "+" : ""}${v.toFixed(2)}`;

      const row = document.createElement("div");
      row.className = "chart-tooltip-row";
      const lbl = document.createElement("span");
      lbl.style.color = s.color;
      lbl.textContent = s.label.split(" ")[0];
      const val = document.createElement("strong");
      val.className = "num";
      val.textContent = valStr;
      row.append(lbl, val);
      tooltip.appendChild(row);
    }
    tooltip.hidden = false;
  });

  overlay.addEventListener("pointerleave", () => {
    crosshair.setAttribute("visibility", "hidden");
    tooltip.hidden = true;
  });
}

function renderSignalsAndAudit() {
  const s = state.signal;
  if (s) {
    document.getElementById("sig-rationale").textContent = s.rationale;

    const fillList = (id, pairs) => {
      const dl = document.getElementById(id);
      dl.replaceChildren();
      for (const [k, v] of pairs) {
        const div = document.createElement("div");
        div.className = "metric-row";
        div.append(createCell("dt", k), createCell("dd", v));
        dl.appendChild(div);
      }
    };

    fillList("diag-regime-list", [
      ["Aktuelt regime", s.regime_label],
      ["Bull / Bear sandsynlighed", `${s.bull_prob_pct.toFixed(1)}% / ${s.bear_prob_pct.toFixed(1)}%`],
      ["Makro (VIX / QQQ)", `${s.macro_label} (VIX ${Number(s.vix_close || 20).toFixed(1)}, QQQ ${s.qqq_above_sma50 ? "over" : "under"} SMA50)`],
      ["GARCH(1,1) årlig / daglig vol", `${s.garch_annual_vol_pct.toFixed(1)}% / ${s.garch_daily_vol_pct.toFixed(2)}%`],
      ["Options ATM IV (Level 7)", s.atm_iv_pct != null ? `${s.atm_iv_pct.toFixed(1)}% (${s.iv_expiry}, VRP ${s.iv_minus_garch_pct >= 0 ? "+" : ""}${s.iv_minus_garch_pct.toFixed(1)}%)` : "Ikke tilgængelig"],
      ["BTC weekend-gap", `${Number(s.btc_gap_pct || 0) >= 0 ? "+" : ""}${Number(s.btc_gap_pct || 0).toFixed(2)}%`],
    ]);

    fillList("diag-spread-list", [
      ["MSTR/BTC spread z-score", `${s.spread_zscore >= 0 ? "+" : ""}${s.spread_zscore.toFixed(2)}`],
      ["Hedge ratio (OLS beta)", s.spread_beta.toFixed(3)],
      ["Korrelation / R²", `${s.spread_correlation.toFixed(3)} / ${s.spread_r_squared.toFixed(3)}`],
      ["ADF t-statistik (5% grænse -2,86)", `${s.spread_adf_stat.toFixed(2)} (${s.spread_stationary_5pct ? "Stationær" : "Ikke signifikant"})`],
      ["Half-life (tilbagevenden)", s.spread_half_life_days >= 900 ? "Ingen" : `${s.spread_half_life_days.toFixed(1)} dage`],
    ]);

    fillList("diag-kelly-list", [
      ["Anbefalet målvægt (long-only)", `${s.target_weight_pct.toFixed(1)}%`],
      ["Rå Kelly-fraktion", s.kelly_raw_weight.toFixed(2)],
      ["Fractional Kelly (0,25x)", `${(s.kelly_fractional_weight * 100).toFixed(1)}%`],
      ["Volatilitetsmål-vægt", `${(s.vol_target_weight * 100).toFixed(1)}%`],
      ["Geometrisk vækst (efter vol-drag)", fmtPct(s.volatility_drag_growth_pct, true)],
    ]);
  }

  const bt = state.backtest;
  if (!bt || !bt.strategies[state.strategy]) return;
  const m = bt.strategies[state.strategy].metrics;
  const rows = [
    ["Årlig Sharpe ratio", m.sharpe_annual.toFixed(3), m.formulas_used.sharpe_annual, "Risikojusteret afkast over risikofri rente (3%)."],
    ["Sharpe t-statistik og p-værdi", `${m.sharpe_t_stat.toFixed(2)} (p = ${m.sharpe_p_value.toFixed(4)})`, m.formulas_used.sharpe_t_stat, "Tester om strategiens edge er statistisk forskellig fra 0."],
    ["Deflated Sharpe Ratio (DSR)", `${m.deflated_sharpe_pct.toFixed(1)}%`, m.formulas_used.deflated_sharpe_pct, `Korrigerer for skævhed, kurtosis og at 4 strategier er testet (nul-Sharpe ${m.expected_max_sharpe_null.toFixed(2)}).`],
    ["Multiple-testing falsk vinder", `${m.multiple_testing_false_win_pct.toFixed(1)}%`, m.formulas_used.multiple_testing_false_win_pct, "Sandsynlighed for mindst én tilfældig vinder ved 4 tests (alpha 5%)."],
    ["Volatilitets-slitage (geometrisk vækst)", fmtPct(m.volatility_drag_growth_pct, true), m.formulas_used.volatility_drag_growth_pct, "Forventet renters-rente vækst efter volatilitetsfradrag (mu - sigma²/2)."],
    ["Maksimal drawdown", `-${m.max_drawdown_pct.toFixed(2)}%`, m.formulas_used.max_drawdown_pct, "Største fald fra top til bund i DKK over hele testperioden."],
    ["Daglig 95% VaR og Expected Shortfall", `${fmtDkk(m.daily_var_95_dkk)} / ${fmtDkk(m.daily_es_95_dkk)}`, `${m.formulas_used.daily_var_95_dkk} & parametric_es`, "Forventet tab på en dårlig dag (95% konfidensniveau) i DKK."],
    ["Beta og Alpha mod BTC-USD", `Beta ${m.beta_vs_btc.toFixed(2)} | Alpha ${fmtPct(m.alpha_vs_btc_pct, true)}`, `${m.formulas_used.beta_vs_btc} & alpha`, "Hvor meget strategien følger Bitcoin, og merafkastet ud over beta."],
  ];

  const tbody = document.getElementById("audit-table-body");
  tbody.replaceChildren();
  for (const [name, val, fn, desc] of rows) {
    const tr = document.createElement("tr");
    const tdCode = document.createElement("td");
    const code = document.createElement("code");
    code.textContent = String(fn);
    tdCode.appendChild(code);
    tr.append(createCell("th", name, "", "row"), createCell("td", val, "num"), tdCode, createCell("td", desc));
    tbody.appendChild(tr);
  }
}

function renderPaper() {
  const p = state.paper;
  if (!p) return;

  document.getElementById("pap-cash").textContent = fmtDkk(p.cash_dkk);
  document.getElementById("pap-shares").textContent = `${p.shares.toFixed(4)} stk. (${fmtDkk(p.position_value_dkk)})`;

  const pnlEl = document.getElementById("pap-pnl");
  pnlEl.textContent = `${fmtDkk(p.pnl_dkk)} (${fmtPct(p.pnl_pct, true)})`;
  pnlEl.className = "num " + (p.pnl_dkk >= 0 ? "pos" : "neg");

  const targetPct = state.signal ? `${state.signal.target_weight_pct.toFixed(1)}%` : "-";
  document.getElementById("pap-weights").textContent = `${p.current_weight_pct.toFixed(1)}% / ${targetPct}`;

  const ddEl = document.getElementById("pap-dd");
  ddEl.textContent = `-${p.drawdown_pct.toFixed(1)}% (${p.kill_switch_active ? "KILL-SWITCH AKTIV" : "Normal"})`;
  ddEl.className = "num " + (p.kill_switch_active ? "neg" : "");

  document.getElementById("pap-strategy").value = p.active_strategy;
  if (document.getElementById("pap-broker") && p.broker_profile) {
    document.getElementById("pap-broker").value = p.broker_profile;
  }
  document.getElementById("pap-mdd").value = Math.round(p.max_drawdown_limit * 100);
  document.getElementById("pap-ks").checked = Boolean(p.use_kill_switch);
  document.getElementById("pap-frac").checked = Boolean(p.fractional_shares);

  const tbody = document.getElementById("trades-table-body");
  tbody.replaceChildren();
  if (!p.trades || p.trades.length === 0) {
    const tr = document.createElement("tr");
    const td = createCell("td", 'Ingen handler endnu. Tryk på "Kør dagens rebalancering" for at foretage første simulering.', "muted");
    td.colSpan = 8;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const t of p.trades) {
    const tr = document.createElement("tr");
    tr.append(
      createCell("th", t.market_date, "", "row"),
      createCell("td", t.side === "buy" ? "KØB" : "SALG", t.side === "buy" ? "pos" : "neg"),
      createCell("td", Number(t.shares).toFixed(4), "num"),
      createCell("td", fmtUsd(t.fill_price_usd), "num"),
      createCell("td", fmtDkk(t.notional_dkk), "num"),
      createCell("td", `${fmtDkk(t.cost_dkk)} (K:${Math.round(t.commission_dkk || 0)} FX:${Math.round(t.fx_fee_dkk || 0)})`, "num"),
      createCell("td", `${(Number(t.resulting_weight) * 100).toFixed(1)}%`, "num"),
      createCell("td", t.strategy),
    );
    tbody.appendChild(tr);
  }
}

/* ---------- Data loading ---------- */
async function loadBacktest(refresh = false) {
  const period = document.getElementById("bt-period").value;
  const broker = document.getElementById("bt-broker")?.value || "saxo_auto";
  const capital = Number(document.getElementById("bt-capital").value) || 10000;
  const targetVol = (Number(document.getElementById("bt-vol").value) || 65) / 100;
  const maxDd = (Number(document.getElementById("bt-mdd").value) || 28) / 100;
  const useKs = document.getElementById("bt-kill").checked;
  const frac = document.getElementById("bt-frac").checked;

  const qs = new URLSearchParams({
    period,
    broker_profile: broker,
    capital_dkk: String(capital),
    target_vol: String(targetVol),
    max_dd: String(maxDd),
    use_kill_switch: String(useKs),
    fractional_shares: String(frac),
    refresh: String(refresh),
  });
  state.backtest = await fetchJson(`/api/backtest?${qs}`);
  renderBacktestTable();
  renderChart();
  renderSignalsAndAudit();
}

async function loadSignal(refresh = false) {
  const qs = new URLSearchParams({ strategy: state.strategy, refresh: String(refresh) });
  state.signal = await fetchJson(`/api/signal?${qs}`);
  renderHeaderAndKpis();
  renderSignalsAndAudit();
  renderPaper();
}

async function loadPaper() {
  state.paper = await fetchJson("/api/paper/status");
  renderPaper();
  renderTopKpis();
}

async function loadAll(refresh = false) {
  try {
    showStatus("Henter markedsdata og beregner walk-forward modeller med qtmath...");
    await Promise.all([loadPaper(), loadSignal(refresh), loadBacktest(refresh)]);
    clearStatus();
  } catch (err) {
    showStatus(`Fejl under indlæsning: ${err.message}`, "error");
  }
}

/* ---------- Event Wiring ---------- */
function initEvents() {
  document.getElementById("global-strategy").addEventListener("change", async (e) => {
    state.strategy = e.target.value;
    try {
      await loadSignal(false);
      renderBacktestTable();
      renderChart();
    } catch (err) {
      showStatus(`Kunne ikke skifte strategi: ${err.message}`, "error");
    }
  });

  document.getElementById("btn-refresh").addEventListener("click", () => loadAll(true));

  document.getElementById("bt-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("btn-run-bt");
    btn.disabled = true;
    try {
      showStatus("Kører walk-forward backtest...");
      await loadBacktest(false);
      clearStatus();
    } catch (err) {
      showStatus(`Backtest fejlede: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  });

  document.querySelectorAll('input[name="chart-mode"]').forEach((radio) => {
    radio.addEventListener("change", (e) => {
      state.chartMode = e.target.value;
      renderChart();
    });
  });

  document.getElementById("btn-rebalance").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      showStatus("Beregner dagens signal og simulerer rebalancering...");
      const res = await fetchJson("/api/paper/rebalance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ force_refresh: false }),
      });
      state.paper = res.status;
      state.signal = res.signal;
      renderHeaderAndKpis();
      renderPaper();
      renderSignalsAndAudit();
      if (res.trade_executed) {
        const t = res.trade_executed;
        showStatus(
          `Paper-handel udført: ${t.side === "buy" ? "KØB" : "SALG"} ${t.shares.toFixed(4)} MSTR til ${fmtUsd(t.fill_price_usd)} (${fmtDkk(t.notional_dkk)}, omkostning ${fmtDkk(t.cost_dkk)}).`,
          "ok"
        );
      } else {
        showStatus("Ingen handel nødvendig: nuværende vægt ligger inden for rebalanceringsgrænsen.", "ok");
      }
    } catch (err) {
      showStatus(`Rebalancering fejlede: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("paper-config-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const strategy = document.getElementById("pap-strategy").value;
      const brokerProfile = document.getElementById("pap-broker")?.value || "saxo_auto";
      const mdd = Number(document.getElementById("pap-mdd").value) / 100;
      const ks = document.getElementById("pap-ks").checked;
      const frac = document.getElementById("pap-frac").checked;
      state.paper = await fetchJson("/api/paper/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          strategy,
          broker_profile: brokerProfile,
          max_drawdown_limit: mdd,
          use_kill_switch: ks,
          fractional_shares: frac,
        }),
      });
      state.strategy = strategy;
      document.getElementById("global-strategy").value = strategy;
      await loadSignal(false);
      renderPaper();
      showStatus("Paper-konto indstillinger gemt.", "ok");
    } catch (err) {
      showStatus(`Kunne ikke gemme indstillinger: ${err.message}`, "error");
    }
  });
}

initTabs();
initResetDialog();
initEvents();
loadAll(false);
