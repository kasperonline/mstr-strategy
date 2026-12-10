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

const BROKER_ORDER = ["saxo_auto", "saxo_usd", "nordnet_auto", "nordnet_usd"];

const DEFAULT_BROKERS = {
  saxo_auto: {
    id: "saxo_auto",
    name_da: "Saxo Bank (DKK / ASK)",
    commission_bps: 8,
    min_commission_dkk: 0,
    min_commission_usd: 1,
    fx_fee_bps: 25,
    spread_bps: 6,
    note_da: "0,08% kurtage (min. 1 USD) + 0,25% automatisk FX pr. handel (gælder også ASK)",
  },
  saxo_usd: {
    id: "saxo_usd",
    name_da: "Saxo Bank (USD-konto)",
    commission_bps: 8,
    min_commission_dkk: 0,
    min_commission_usd: 1,
    fx_fee_bps: 0,
    spread_bps: 6,
    note_da: "0,08% kurtage (min. 1 USD) + 0% løbende FX (USD-underkonto; 0,25% engangsveksling)",
  },
  nordnet_auto: {
    id: "nordnet_auto",
    name_da: "Nordnet (DKK / ASK)",
    commission_bps: 15,
    min_commission_dkk: 25,
    min_commission_usd: 0,
    fx_fee_bps: 25,
    spread_bps: 6,
    note_da: "0,15% kurtage (min. 25 kr.) + 0,25% automatisk FX pr. handel (gælder også ASK)",
  },
  nordnet_usd: {
    id: "nordnet_usd",
    name_da: "Nordnet (USD-konto)",
    commission_bps: 15,
    min_commission_dkk: 25,
    min_commission_usd: 0,
    fx_fee_bps: 0,
    spread_bps: 6,
    note_da: "0,15% kurtage (min. 25 kr.) + 0% løbende FX (USD-valutakonto; 0,15% manuel veksling)",
  },
};

const PAPER_STORAGE_KEY = "mstr_strategy_paper_v2";
const BROKER_STORAGE_KEY = "mstr_strategy_broker_v1";
const GEMINI_KEY_SESSION = "mstr_strategy_gemini_key_session_v1";
const LEGACY_GEMINI_KEY_STORAGE = "mstr_strategy_gemini_key_v1";
const GEMINI_CHAT_SESSION = "mstr_strategy_gemini_chat_session_v1";
const REBALANCE_DEADBAND = 0.15; // Unified with backtest.py and paper.py

const state = {
  selectedId: "ensemble",
  brokerId: "saxo_auto",
  chartMode: "equity",
  daily: null,
  backtest: null,
  paper: null,
  chatMessages: [],
  chatBusy: false,
  activateTabById: null,
};

const fmtDkk = (v, dec = 2) => {
  const n = Number.isFinite(Number(v)) ? Number(v) : 0;
  return `${new Intl.NumberFormat("da-DK", { minimumFractionDigits: dec, maximumFractionDigits: dec }).format(n)} kr.`;
};

const fmtUsd = (v, dec = 2) => {
  const n = Number.isFinite(Number(v)) ? Number(v) : 0;
  return `$${new Intl.NumberFormat("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec }).format(n)}`;
};

const fmtPct = (v, signed = false, dec = 1) => {
  const n = Number.isFinite(Number(v)) ? Number(v) : 0;
  const p = signed && n > 0 ? "+" : "";
  return `${p}${n.toFixed(dec).replace(".", ",")}%`;
};

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function renderSafeMarkdown(raw) {
  const frag = document.createDocumentFragment();
  const lines = String(raw ?? "").split(/\r?\n/);
  let currentList = null;

  const appendFormattedText = (parent, text) => {
    const parts = text.split(/(\*\*[^*]+\*\*)/g);
    for (const part of parts) {
      if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
        const strong = document.createElement("strong");
        strong.textContent = part.slice(2, -2);
        parent.appendChild(strong);
      } else if (part) {
        parent.appendChild(document.createTextNode(part));
      }
    }
  };

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) {
      currentList = null;
      continue;
    }
    if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
      if (!currentList) {
        currentList = document.createElement("ul");
        frag.appendChild(currentList);
      }
      const li = document.createElement("li");
      appendFormattedText(li, trimmed.slice(2));
      currentList.appendChild(li);
    } else {
      currentList = null;
      const p = document.createElement("p");
      appendFormattedText(p, trimmed);
      frag.appendChild(p);
    }
  }
  return frag;
}

function getBrokerProfile(brokerId = state.brokerId) {
  const remote = state.daily?.broker_profiles?.[brokerId];
  return remote || DEFAULT_BROKERS[brokerId] || DEFAULT_BROKERS.saxo_auto;
}

function calculateBrokerFeeDkk(notionalDkk, usddkk, brokerId = state.brokerId) {
  if (!Number.isFinite(notionalDkk) || notionalDkk <= 0) {
    return { commissionDkk: 0, fxFeeDkk: 0, spreadDkk: 0, totalFeeDkk: 0, minApplied: false };
  }
  const prof = getBrokerProfile(brokerId);
  const fx = Number.isFinite(usddkk) && usddkk > 0 ? usddkk : 6.85;
  const pctComm = notionalDkk * ((prof.commission_bps || 0) / 10000);
  const minComm = Math.max(prof.min_commission_dkk || 0, (prof.min_commission_usd || 0) * fx);
  const commissionDkk = Math.max(pctComm, minComm);
  const fxFeeDkk = notionalDkk * ((prof.fx_fee_bps || 0) / 10000);
  const spreadDkk = notionalDkk * (((prof.spread_bps || 6) / 2) / 10000);
  return {
    commissionDkk,
    fxFeeDkk,
    spreadDkk,
    totalFeeDkk: commissionDkk + fxFeeDkk + spreadDkk,
    minApplied: minComm > pctComm,
  };
}

function getBrokerStrategyStats(sid, brokerId = state.brokerId) {
  const comp = state.daily?.broker_comparison?.[brokerId]?.strategies?.[sid]
    || state.backtest?.broker_comparison?.[brokerId]?.strategies?.[sid];
  if (comp) return comp;
  const s = state.daily?.strategies?.find((x) => x.id === sid);
  return {
    final_equity_dkk: s?.backtest_final_dkk ?? 10000,
    total_return_pct: s?.backtest_return_pct ?? 0,
    total_trades: s?.backtest_trades ?? 0,
    total_cost_dkk: s?.backtest_total_cost_dkk ?? 0,
    total_commission_dkk: s?.backtest_commission_dkk ?? 0,
    total_fx_fee_dkk: s?.backtest_fx_fee_dkk ?? 0,
  };
}

function defaultPaperState() {
  return {
    initialDkk: 10000,
    cashDkk: 10000,
    shares: 0,
    totalCommissionDkk: 0,
    totalFxFeeDkk: 0,
    trades: [],
  };
}

function sanitizeTrade(raw) {
  if (!raw || typeof raw !== "object") return null;
  const side = raw.side === "buy" ? "buy" : "sell";
  return {
    date: String(raw.date || "").slice(0, 20),
    side,
    shares: Number.isFinite(Number(raw.shares)) ? Number(raw.shares) : 0,
    priceUsd: Number.isFinite(Number(raw.priceUsd)) ? Number(raw.priceUsd) : 0,
    notionalDkk: Number.isFinite(Number(raw.notionalDkk)) ? Number(raw.notionalDkk) : 0,
    commissionDkk: Number.isFinite(Number(raw.commissionDkk)) ? Number(raw.commissionDkk) : 0,
    fxFeeDkk: Number.isFinite(Number(raw.fxFeeDkk)) ? Number(raw.fxFeeDkk) : 0,
    costDkk: Number.isFinite(Number(raw.costDkk)) ? Number(raw.costDkk) : 0,
    newWeightPct: Number.isFinite(Number(raw.newWeightPct)) ? Number(raw.newWeightPct) : 0,
    strategy: String(raw.strategy || "").slice(0, 48),
  };
}

function loadPaperState() {
  try {
    const raw = localStorage.getItem(PAPER_STORAGE_KEY);
    if (!raw) return defaultPaperState();
    const parsed = JSON.parse(raw);
    if (
      parsed &&
      Number.isFinite(Number(parsed.cashDkk)) &&
      Number.isFinite(Number(parsed.shares)) &&
      Number(parsed.cashDkk) >= 0 &&
      Number(parsed.shares) >= 0
    ) {
      return {
        initialDkk: Number.isFinite(Number(parsed.initialDkk)) && Number(parsed.initialDkk) > 0 ? Number(parsed.initialDkk) : 10000,
        cashDkk: Number(parsed.cashDkk),
        shares: Number(parsed.shares),
        totalCommissionDkk: Number.isFinite(Number(parsed.totalCommissionDkk)) ? Number(parsed.totalCommissionDkk) : 0,
        totalFxFeeDkk: Number.isFinite(Number(parsed.totalFxFeeDkk)) ? Number(parsed.totalFxFeeDkk) : 0,
        trades: Array.isArray(parsed.trades) ? parsed.trades.map(sanitizeTrade).filter(Boolean).slice(0, 50) : [],
      };
    }
  } catch {
    // Ignore corrupted storage
  }
  return defaultPaperState();
}

function savePaperState() {
  try {
    localStorage.setItem(PAPER_STORAGE_KEY, JSON.stringify(state.paper));
  } catch { /* ignore */ }
}

function loadBrokerSelection() {
  try {
    const saved = localStorage.getItem(BROKER_STORAGE_KEY);
    if (saved && BROKER_ORDER.includes(saved)) return saved;
  } catch { /* ignore */ }
  return "saxo_auto";
}

function saveBrokerSelection(id) {
  try {
    localStorage.setItem(BROKER_STORAGE_KEY, id);
  } catch { /* ignore */ }
}

// Security fix (S1): Keep BYOK Gemini key strictly in sessionStorage (never persisted in shared GitHub Pages localStorage)
function purgeLegacyLocalStorageKey() {
  try {
    localStorage.removeItem(LEGACY_GEMINI_KEY_STORAGE);
  } catch { /* ignore */ }
}

function getGeminiKey() {
  try { return (sessionStorage.getItem(GEMINI_KEY_SESSION) || "").trim(); } catch { return ""; }
}

function setGeminiKey(key) {
  try {
    if (key) sessionStorage.setItem(GEMINI_KEY_SESSION, key.trim());
    else sessionStorage.removeItem(GEMINI_KEY_SESSION);
  } catch { /* ignore */ }
}

function loadChatMessages() {
  try {
    const raw = sessionStorage.getItem(GEMINI_CHAT_SESSION);
    const arr = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(arr)) return [];
    return arr
      .filter((m) => m && typeof m.text === "string" && (m.role === "user" || m.role === "assistant"))
      .slice(-24);
  } catch { return []; }
}

function saveChatMessages() {
  try { sessionStorage.setItem(GEMINI_CHAT_SESSION, JSON.stringify(state.chatMessages.slice(-24))); } catch { /* ignore */ }
}

function selectedCard() {
  if (!state.daily || !Array.isArray(state.daily.strategies)) return null;
  return state.daily.strategies.find((s) => s.id === state.selectedId) || state.daily.strategies[0];
}

function signalClass(code) {
  if (code === "BUY") return "sig-buy";
  if (code === "SELL" || code === "REDUCE") return "sig-sell";
  if (code === "HOLD") return "sig-hold";
  return "sig-cash";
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

/* ---------- Dialog helpers ---------- */
function wireOutsideClose(dialog) {
  if ("closedBy" in HTMLDialogElement.prototype) return;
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

function initResetDialog() {
  const dialog = document.getElementById("reset-dialog");
  document.getElementById("btn-open-reset").addEventListener("click", () => dialog.showModal());

  dialog.addEventListener("close", () => {
    const val = dialog.returnValue;
    dialog.returnValue = "";
    if (val !== "confirm") return;
    state.paper = defaultPaperState();
    savePaperState();
    if (state.daily) {
      renderStrategyCards();
      renderPaper();
    }
    showPaperNotice("Din browser paper-konto er nulstillet til 10.000,00 kr.");
  });
  wireOutsideClose(dialog);
}

function showPaperNotice(msg) {
  const el = document.getElementById("paper-notice");
  el.textContent = msg;
  el.hidden = false;
}

/* ---------- Rendering (strictly XSS-safe) ---------- */
function renderHeader() {
  const m = state.daily.market;
  const q = state.daily.quant;
  const prof = getBrokerProfile();

  document.getElementById("hdr-updated").textContent = `Daglige signaler · ${m.date}`;
  document.getElementById("hdr-mstr").textContent = `${fmtUsd(m.mstr_usd)} · ${fmtDkk(m.mstr_dkk, 0)}`;
  document.getElementById("hdr-btc").textContent = fmtUsd(m.btc_usd, 0);
  const vixEl = document.getElementById("hdr-vix");
  vixEl.textContent = Number(q.vix_close || 20).toFixed(1).replace(".", ",");
  vixEl.className = "num " + (q.vix_close >= 32 ? "neg" : q.vix_close >= 25 ? "t-btc" : "");
  document.getElementById("hdr-fx").textContent = Number(m.usddkk).toFixed(2).replace(".", ",");

  const minCommDkk = Math.max(prof.min_commission_dkk || 0, (prof.min_commission_usd || 0) * Number(m.usddkk || 6.85));
  document.getElementById("broker-fee-label").textContent =
    `${prof.name_da}: ${prof.note_da} (min. ~${Math.round(minCommDkk)} kr./handel)`;

  const warnEl = document.getElementById("degraded-banner");
  if (m.degraded && Array.isArray(m.data_warnings) && m.data_warnings.length) {
    warnEl.textContent = `Bemærk – delvise fallback-data: ${m.data_warnings.join(" · ")}`;
    warnEl.hidden = false;
  } else {
    warnEl.hidden = true;
  }
}

function renderStrategyCards() {
  const grid = document.getElementById("strategy-grid");
  grid.replaceChildren();
  const eq = currentPaperEquity();
  const m = state.daily.market;

  state.daily.strategies.forEach((s, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "strategy-card" + (s.id === state.selectedId ? " is-selected" : "");
    btn.setAttribute("role", "listitem");

    const wPct = Number(s.target_weight_pct || 0);
    const mstrAlloc = eq * (wPct / 100);
    const cashAlloc = eq - mstrAlloc;
    const bStats = getBrokerStrategyStats(s.id);
    const retPct = Number(bStats.total_return_pct ?? s.backtest_return_pct ?? 0);
    const finalDkk = Number(bStats.final_equity_dkk ?? s.backtest_final_dkk ?? 10000);
    const totalCostDkk = Number(bStats.total_cost_dkk ?? s.backtest_total_cost_dkk ?? 0);
    const estFee = calculateBrokerFeeDkk(mstrAlloc, m.usddkk);

    const top = document.createElement("div");
    top.className = "card-top";
    const nameGroup = document.createElement("div");
    nameGroup.className = "card-name-group";
    const idxSpan = document.createElement("span");
    idxSpan.className = "card-idx num";
    idxSpan.textContent = String(idx + 1);
    const nameSpan = document.createElement("span");
    nameSpan.className = "card-name";
    nameSpan.textContent = s.name;
    nameGroup.append(idxSpan, nameSpan);

    const sigSpan = document.createElement("span");
    sigSpan.className = `sig-status ${signalClass(s.signal)}`;
    sigSpan.textContent = s.action_da;
    top.append(nameGroup, sigSpan);

    const allocRow = document.createElement("div");
    allocRow.className = "card-alloc-row";
    const pctSpan = document.createElement("span");
    pctSpan.className = `card-pct num ${wPct > 0 ? "is-invested" : ""}`;
    pctSpan.textContent = `${Math.round(wPct)}% MSTR`;
    const allocMeta = document.createElement("span");
    allocMeta.className = "muted small-text num";
    allocMeta.textContent =
      `MSTR: ${fmtDkk(mstrAlloc, 0)} · Kontant: ${fmtDkk(cashAlloc, 0)}` +
      (mstrAlloc > 0 ? ` · Gebyr ~${Math.round(estFee.commissionDkk + estFee.fxFeeDkk)} kr.` : "");
    allocRow.append(pctSpan, allocMeta);

    const track = document.createElement("div");
    track.className = "alloc-track";
    const fill = document.createElement("div");
    fill.className = `alloc-fill ${s.signal === "BUY" ? "is-buy" : ""}`;
    fill.style.width = `${Math.min(100, Math.max(0, wPct))}%`;
    track.appendChild(fill);

    const reasonP = document.createElement("p");
    reasonP.className = "card-reason";
    reasonP.textContent = s.reason_da;

    const foot = document.createElement("div");
    foot.className = "card-foot num";
    const retSpan = document.createElement("span");
    retSpan.className = retPct >= 0 ? "pos" : "neg";
    const retStrong = document.createElement("strong");
    retStrong.textContent = `5 år: ${fmtDkk(finalDkk, 0)} (${fmtPct(retPct, true)})`;
    retSpan.appendChild(retStrong);

    const feeSpan = document.createElement("span");
    feeSpan.className = "muted";
    feeSpan.textContent = `Gebyrer: ${fmtDkk(totalCostDkk, 0)}`;

    const ddSpan = document.createElement("span");
    ddSpan.className = "neg";
    ddSpan.textContent = `Max DD -${Number(s.backtest_max_dd_pct || 0).toFixed(1).replace(".", ",")}%`;

    foot.append(retSpan, feeSpan, ddSpan);
    btn.append(top, allocRow, track, reasonP, foot);

    btn.addEventListener("click", () => {
      state.selectedId = s.id;
      renderAll();
    });
    grid.appendChild(btn);
  });
}

function renderGuide() {
  const s = selectedCard();
  const q = state.daily.quant;
  const m = state.daily.market;
  const prof = getBrokerProfile();
  if (!s) return;

  document.getElementById("guide-title").textContent = `Dagens instruktion: ${s.name}`;
  const ivOk = Boolean(q.iv_available) && Number(q.atm_iv_pct) > 0;
  const ivPart = ivOk ? ` · IV ${Math.round(q.atm_iv_pct)}%` : "";
  const zStr = `${q.spread_zscore >= 0 ? "+" : ""}${Number(q.spread_zscore).toFixed(2).replace(".", ",")}`;
  document.getElementById("guide-indicators").textContent =
    `GARCH ${Math.round(q.garch_ann_vol_pct)}%${ivPart} · VIX ${Number(q.vix_close).toFixed(1).replace(".", ",")} · z ${zStr}`;

  const eq = currentPaperEquity();
  const mstrAlloc = eq * (Number(s.target_weight_pct || 0) / 100);
  const fee = calculateBrokerFeeDkk(mstrAlloc, m.usddkk);

  document.getElementById("guide-action").textContent = s.guide_action_da || s.reason_da;
  document.getElementById("guide-fees").textContent =
    mstrAlloc > 0
      ? `${prof.name_da}: kurtage ${fmtDkk(fee.commissionDkk, 1)} + FX ${fmtDkk(fee.fxFeeDkk, 1)} = ${fmtDkk(fee.commissionDkk + fee.fxFeeDkk, 1)} ved køb`
      : `${prof.name_da}: 0,00 kr. i dag (100% kontant). ${prof.note_da}`;
  document.getElementById("guide-why").textContent = s.guide_why_da || "";
  document.getElementById("guide-watch").textContent = s.guide_watch_da || "";
}

function createCell(tag, text, className = "", scope = null) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (scope) el.setAttribute("scope", scope);
  el.textContent = text;
  return el;
}

function renderBacktestTable() {
  const bt = state.backtest;
  if (!bt) return;
  const prof = getBrokerProfile();
  document.getElementById("bt-meta").textContent =
    `Out-of-sample Next-Day Open: ${bt.eval_start_date} til ${bt.eval_end_date} (${bt.eval_days} handelsdage, ${fmtDkk(bt.config.initial_capital_dkk, 0)}, hele aktier, ${prof.name_da}).`;

  const tbody = document.getElementById("bt-table-body");
  tbody.replaceChildren();
  for (const sid of STRATEGY_ORDER) {
    const row = bt.strategies[sid];
    if (!row) continue;
    const m = row.metrics;
    const bStats = getBrokerStrategyStats(sid);
    const finalEq = Number(bStats.final_equity_dkk ?? m.final_equity_dkk);
    const retPct = Number(bStats.total_return_pct ?? m.total_return_pct);
    const trades = Number(bStats.total_trades ?? row.total_trades);
    const commDkk = Number(bStats.total_commission_dkk ?? row.total_commission_dkk ?? 0);
    const fxDkk = Number(bStats.total_fx_fee_dkk ?? row.total_fx_fee_dkk ?? 0);
    const costDkk = Number(bStats.total_cost_dkk ?? row.total_cost_dkk ?? 0);

    const tr = document.createElement("tr");
    if (sid === state.selectedId) tr.className = "is-active";
    const retCls = retPct >= 0 ? "pos" : "neg";

    tr.append(
      createCell("th", row.label, "", "row"),
      createCell("td", fmtDkk(finalEq), "num"),
      createCell("td", fmtPct(retPct, true), `num ${retCls}`),
      createCell("td", Number(m.sharpe_annual).toFixed(2).replace(".", ","), "num"),
      createCell("td", `${Number(m.deflated_sharpe_pct).toFixed(1).replace(".", ",")}%`, `num ${m.deflated_sharpe_pct >= 60 ? "pos" : ""}`),
      createCell("td", `-${Number(m.max_drawdown_pct).toFixed(1).replace(".", ",")}%`, "num neg"),
      createCell("td", fmtDkk(m.empirical_var_99_dkk ?? m.daily_var_95_dkk, 0), "num"),
      createCell("td", String(trades), "num"),
      createCell("td", fmtDkk(commDkk, 0), "num"),
      createCell("td", fmtDkk(fxDkk, 0), "num"),
      createCell("td", fmtDkk(costDkk, 0), "num neg"),
    );
    tbody.appendChild(tr);
  }

  renderBrokerComparisonTable();
}

function renderBrokerComparisonTable() {
  const tbody = document.getElementById("broker-table-body");
  const s = selectedCard();
  if (!tbody || !s) return;
  document.getElementById("broker-table-caption").textContent =
    `Saxo Bank vs. Nordnet — 5-års effekt på "${s.name}" (10.000 DKK startkapital, Next-Day Open)`;

  tbody.replaceChildren();
  for (const bid of BROKER_ORDER) {
    const prof = getBrokerProfile(bid);
    const bStats = getBrokerStrategyStats(s.id, bid);
    const retPct = Number(bStats.total_return_pct ?? 0);
    const tr = document.createElement("tr");
    if (bid === state.brokerId) tr.className = "is-active";

    tr.append(
      createCell("th", prof.name_da, "", "row"),
      createCell("td", prof.note_da, "small-text muted"),
      createCell("td", fmtDkk(bStats.final_equity_dkk ?? 10000), "num"),
      createCell("td", fmtPct(retPct, true), `num ${retPct >= 0 ? "pos" : "neg"}`),
      createCell("td", fmtDkk(bStats.total_commission_dkk ?? 0, 0), "num"),
      createCell("td", fmtDkk(bStats.total_fx_fee_dkk ?? 0, 0), "num"),
      createCell("td", fmtDkk(bStats.total_cost_dkk ?? 0, 0), "num neg"),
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
  svg.replaceChildren();
  legend.replaceChildren();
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
      { id: "spread_z", label: "120d MSTR/BTC spread z-score", color: "var(--btc)", values: bt.diagnostics.spread_zscore, dashed: false },
      { id: "bull_z", label: "HMM lav-vol sandsynlighed (skaleret -2 til +2)", color: "var(--green)", values: bt.diagnostics.bull_prob_pct.map((p) => (p / 100) * 4 - 2), dashed: true },
    ];
    yFmt = (v) => v.toFixed(1).replace(".", ",");
  }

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

    tooltip.replaceChildren();
    const dateDiv = document.createElement("div");
    dateDiv.className = "chart-tooltip-date";
    dateDiv.textContent = String(dates[idx]);
    tooltip.appendChild(dateDiv);

    for (const s of series) {
      const v = s.values[idx];
      const valStr =
        state.chartMode === "equity" ? fmtDkk(v, 0)
        : state.chartMode === "drawdown" ? `${v.toFixed(1).replace(".", ",")}%`
        : s.id === "bull_z" ? `${bt.diagnostics.bull_prob_pct[idx].toFixed(0)}% lav-vol`
        : `z = ${v >= 0 ? "+" : ""}${v.toFixed(2).replace(".", ",")}`;
      const rowDiv = document.createElement("div");
      rowDiv.className = "chart-tooltip-row";
      const lbl = document.createElement("span");
      lbl.style.color = s.color;
      lbl.textContent = s.label.split(" ")[0];
      const valEl = document.createElement("strong");
      valEl.className = "num";
      valEl.textContent = valStr;
      rowDiv.append(lbl, valEl);
      tooltip.appendChild(rowDiv);
    }
    tooltip.hidden = false;
  });

  overlay.addEventListener("pointerleave", () => {
    crosshair.setAttribute("visibility", "hidden");
    tooltip.hidden = true;
  });
}

/* ---------- Browser Paper Simulator (Whole shares + Saxo/Nordnet fees + 15% deadband) ---------- */
function currentPaperEquity() {
  if (!state.paper || !state.daily) return 10000;
  return state.paper.cashDkk + state.paper.shares * state.daily.market.mstr_dkk;
}

function renderPaper() {
  const m = state.daily.market;
  const s = selectedCard();
  const p = state.paper;
  const prof = getBrokerProfile();
  const posVal = p.shares * m.mstr_dkk;
  const eq = p.cashDkk + posVal;
  const pnl = eq - p.initialDkk;
  const pnlPct = p.initialDkk > 0 ? (pnl / p.initialDkk) * 100 : 0;

  document.getElementById("paper-fee-desc").textContent =
    `Hele aktier med 15% deadband og ${prof.name_da}: ${prof.note_da}.`;

  document.getElementById("pap-equity").textContent = fmtDkk(eq);
  document.getElementById("pap-cash").textContent = fmtDkk(p.cashDkk);
  document.getElementById("pap-shares").textContent = `${Math.round(p.shares)} stk. (${fmtDkk(posVal, 0)})`;

  const pnlEl = document.getElementById("pap-pnl");
  pnlEl.textContent = `${fmtDkk(pnl)} (${fmtPct(pnlPct, true)})`;
  pnlEl.className = "num " + (pnl >= 0 ? "pos" : "neg");

  document.getElementById("pap-fees").textContent =
    `${fmtDkk(p.totalCommissionDkk || 0, 0)} / ${fmtDkk(p.totalFxFeeDkk || 0, 0)}`;
  document.getElementById("btn-rebalance").textContent = `Rebalancer (${s.name})`;

  const tbody = document.getElementById("trades-body");
  tbody.replaceChildren();
  if (!p.trades.length) {
    const tr = document.createElement("tr");
    const td = createCell("td", `Ingen handler endnu. Vælg en strategi ovenfor og tryk på "Rebalancer (${s.name})".`, "muted");
    td.colSpan = 9;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const t of p.trades) {
    const tr = document.createElement("tr");
    tr.append(
      createCell("th", t.date, "", "row"),
      createCell("td", t.side === "buy" ? "KØB" : "SALG", t.side === "buy" ? "pos" : "neg"),
      createCell("td", String(Math.round(t.shares)), "num"),
      createCell("td", fmtUsd(t.priceUsd), "num"),
      createCell("td", fmtDkk(t.notionalDkk), "num"),
      createCell("td", fmtDkk(t.commissionDkk), "num"),
      createCell("td", fmtDkk(t.fxFeeDkk), "num"),
      createCell("td", `${t.newWeightPct.toFixed(1).replace(".", ",")}%`, "num"),
      createCell("td", t.strategy),
    );
    tbody.appendChild(tr);
  }
}

function rebalanceBrowserPaper() {
  if (!state.daily) return;
  const m = state.daily.market;
  const s = selectedCard();
  const p = state.paper;
  const prof = getBrokerProfile();
  const eq = currentPaperEquity();
  const targetW = s.target_weight_pct / 100;
  const curW = eq > 0 ? (p.shares * m.mstr_dkk) / eq : 0;

  if (Math.abs(targetW - curW) < REBALANCE_DEADBAND && !(targetW === 0 && p.shares > 0) && !(curW === 0 && targetW >= 0.05)) {
    showPaperNotice(`Kontoen ligger allerede inden for 15% deadband for ${s.name} (ingen unødig kurtage/FX).`);
    return;
  }

  // Whole shares (matches real Saxo Bank & Nordnet US Nasdaq trading)
  const targetShares = Math.floor((eq * targetW) / m.mstr_dkk);
  const deltaShares = targetShares - p.shares;
  const side = deltaShares > 0 ? "buy" : "sell";
  let qty = Math.abs(deltaShares);

  if (side === "buy") {
    const minComm = Math.max(prof.min_commission_dkk || 0, (prof.min_commission_usd || 0) * m.usddkk);
    const propRate = ((prof.commission_bps || 0) + (prof.fx_fee_bps || 0) + (prof.spread_bps || 6) / 2) / 10000;
    const fxSpreadRate = ((prof.fx_fee_bps || 0) + (prof.spread_bps || 6) / 2) / 10000;
    const maxProp = Math.floor(p.cashDkk / (m.mstr_dkk * (1 + propRate)));
    const maxMin = Math.floor(Math.max(0, p.cashDkk - minComm) / (m.mstr_dkk * (1 + fxSpreadRate)));
    qty = Math.min(qty, Math.max(0, Math.min(maxProp, maxMin)));
  } else {
    qty = Math.min(qty, p.shares);
  }

  if (qty < 1) {
    showPaperNotice("Handlen svarer til under 1 hel MSTR-aktie (eller utilstrækkelige kontanter efter kurtage/FX).");
    return;
  }

  const notionalDkk = qty * m.mstr_dkk;
  const fee = calculateBrokerFeeDkk(notionalDkk, m.usddkk);
  const totalFee = fee.totalFeeDkk;

  if (side === "buy") {
    if (notionalDkk + totalFee > p.cashDkk + 0.01) {
      showPaperNotice("Utilstrækkelige kontanter til køb inkl. kurtage og FX-gebyr.");
      return;
    }
    p.cashDkk = Math.max(0, p.cashDkk - notionalDkk - totalFee);
    p.shares += qty;
  } else {
    p.shares = Math.max(0, p.shares - qty);
    p.cashDkk += Math.max(0, notionalDkk - totalFee);
  }

  p.totalCommissionDkk = (p.totalCommissionDkk || 0) + fee.commissionDkk;
  p.totalFxFeeDkk = (p.totalFxFeeDkk || 0) + fee.fxFeeDkk;

  const newEq = p.cashDkk + p.shares * m.mstr_dkk;
  const newWeightPct = newEq > 0 ? ((p.shares * m.mstr_dkk) / newEq) * 100 : 0;

  p.trades.unshift({
    date: m.date,
    side,
    shares: qty,
    priceUsd: m.mstr_usd,
    notionalDkk,
    commissionDkk: fee.commissionDkk,
    fxFeeDkk: fee.fxFeeDkk,
    costDkk: totalFee,
    newWeightPct,
    strategy: `${s.name} (${prof.name_da.split(" ")[0]})`,
  });
  p.trades = p.trades.slice(0, 50);
  savePaperState();
  renderAll();
  showPaperNotice(
    `${side === "buy" ? "Købte" : "Solgte"} ${qty} stk. MSTR (${fmtDkk(notionalDkk)}, kurtage ${fmtDkk(fee.commissionDkk)}, FX ${fmtDkk(fee.fxFeeDkk)}).`
  );
}

function renderAudit() {
  const bt = state.backtest;
  const q = state.daily.quant;
  if (!bt || !bt.strategies[state.selectedId]) return;
  const m = bt.strategies[state.selectedId].metrics;

  const ivOk = Boolean(q.iv_available) && Number(q.atm_iv_pct) > 0;
  const ivText = ivOk
    ? `${Number(q.atm_iv_pct).toFixed(1).replace(".", ",")}% (${q.iv_expiry}, VRP ${q.iv_vrp_pct >= 0 ? "+" : ""}${Number(q.iv_vrp_pct).toFixed(1).replace(".", ",")}%)`
    : "Ikke tilgængelig";

  const rows = [
    ["Eksekveringsmodel", "Next-Day Open (nul look-ahead)", "backtest._simulate_single_strategy", "Signal fra luk dag t-1 udføres først til åbningskurs dag t med mark-to-market vægt-drift."],
    ["Årlig Sharpe ratio", Number(m.sharpe_annual).toFixed(3).replace(".", ","), m.formulas_used.sharpe_annual, "Risikojusteret afkast over 3% risikofri rente efter danske gebyrer."],
    ["Sharpe t-stat og p-værdi", `${Number(m.sharpe_t_stat).toFixed(2).replace(".", ",")} (p = ${Number(m.sharpe_p_value).toFixed(4).replace(".", ",")})`, m.formulas_used.sharpe_t_stat, "Tester om strategiens edge er statistisk forskellig fra nul (p < 0,05 kræves for signifikans)."],
    [`Deflated Sharpe Ratio (${m.dsr_trials_assumed || 20} forsøg)`, `${Number(m.deflated_sharpe_pct).toFixed(1).replace(".", ",")}%`, m.formulas_used.deflated_sharpe_pct, `Korrigerer for skævhed, kurtosis (${Number(m.return_kurtosis || 3).toFixed(1).replace(".", ",")}) og parameter-tuning.`],
    ["Options ATM IV (Level 7)", ivText, "qtmath.derivatives.implied_vol", "Black-Scholes implied volatility fra MSTR's nærmeste likvide 30-dages call-option."],
    ["Maksimal drawdown", `-${Number(m.max_drawdown_pct).toFixed(2).replace(".", ",")}%`, m.formulas_used.max_drawdown_pct, "Største top-til-bund fald i DKK over hele 5-års perioden."],
    ["Empirisk 99% VaR / Værste dag", `${fmtDkk(m.empirical_var_99_dkk ?? m.daily_var_95_dkk, 0)} / ${Number(m.worst_day_pct || 0).toFixed(1).replace(".", ",")}%`, "Historisk hale-risiko (fat tails)", "MSTR har tunge haler; 99% VaR og værste enkeltdag viser reel halerisiko ud over normalfordelingen."],
    ["Aktiv win-rate (investerede dage)", `${Number(m.active_win_rate_pct || 0).toFixed(1).replace(".", ",")}%`, "Ekskl. 100%-kontantdage", "Andel positive dage kun på dage hvor porteføljen rent faktisk ejer MSTR."],
    ["Beta og Alpha mod BTC (DKK)", `Beta ${Number(m.beta_vs_btc).toFixed(2).replace(".", ",")} · Alpha ${fmtPct(m.alpha_vs_btc_pct, true)}`, `${m.formulas_used.beta_vs_btc} & alpha`, "Valutamatchet (DKK mod BTC-DKK) følsomhed og merafkast ud over BTC-beta."],
  ];

  const tbody = document.getElementById("audit-body");
  tbody.replaceChildren();
  for (const [name, val, fn, desc] of rows) {
    const tr = document.createElement("tr");
    const tdCode = document.createElement("td");
    const code = document.createElement("code");
    code.textContent = fn;
    tdCode.appendChild(code);
    tr.append(
      createCell("th", name, "", "row"),
      createCell("td", val, "num"),
      tdCode,
      createCell("td", desc),
    );
    tbody.appendChild(tr);
  }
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
  bodyEl.replaceChildren(renderSafeMarkdown(b.text));
  bodyEl.className = "briefing-body";
}

function buildGeminiContextPrompt(userText) {
  const m = state.daily.market;
  const q = state.daily.quant;
  const sSel = selectedCard();
  const prof = getBrokerProfile();
  const ivStr = Boolean(q.iv_available) && Number(q.atm_iv_pct) > 0
    ? `${q.atm_iv_pct}% (VRP ${q.iv_vrp_pct}%)`
    : "ikke tilgængelig";

  const lines = [
    "Du er en venlig, klar og ærlig dansk kvant-rådgiver inde i web-appen 'MSTR Strategy'.",
    "Svar kort, overskueligt og på brugerens sprog (standard dansk) med korte punkter og konkret hverdags-dansk. Ingen kodeblokke.",
    "",
    `LIVE DATA (${m.date}): MSTR $${m.mstr_usd} (${m.mstr_dkk} kr.) | BTC $${m.btc_usd} (gap ${q.btc_gap_pct}%) | USD/DKK ${m.usddkk} | VIX ${q.vix_close} (${q.macro_da})`,
    `VALGT MÆGLER: ${prof.name_da} (${prof.note_da})`,
    `KVANT (qtmath): HMM ${q.regime_da} (${q.bull_prob_pct}% lav-vol) | GARCH vol ${q.garch_ann_vol_pct}% | Options IV ${ivStr} | Spread z ${q.spread_zscore} (korr ${q.spread_corr}, half-life ${q.half_life_days}d) | Kelly ${q.kelly_pct}%`,
    `VALGT STRATEGI: ${sSel.name} (${sSel.action_da}, ${sSel.target_weight_pct}% MSTR)`,
    "",
    "5-ÅRS STRATEGIER (Next-Day Open efter danske gebyrer):",
  ];
  for (const s of state.daily.strategies) {
    const bs = getBrokerStrategyStats(s.id);
    lines.push(
      `- ${s.name}: ${s.action_da} (${s.target_weight_pct}% MSTR) | 5 år (${prof.name_da}): ${bs.final_equity_dkk} kr. (${bs.total_return_pct}%, gebyrer ${bs.total_cost_dkk} kr. over ${bs.total_trades} handler, Sharpe ${s.backtest_sharpe}, MaxDD -${s.backtest_max_dd_pct}%)`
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
  log.replaceChildren();
  if (!state.chatMessages.length) {
    if (hasKey) {
      const p = document.createElement("p");
      p.className = "muted small-text";
      p.textContent = "Klar! Tryk på et hurtigt spørgsmål ovenfor, eller skriv dit eget spørgsmål nederst.";
      log.appendChild(p);
    }
    return;
  }

  for (const m of state.chatMessages) {
    const box = document.createElement("div");
    box.className = `chat-msg ${m.role === "user" ? "is-user" : "is-assistant"}`;

    const head = document.createElement("div");
    head.className = "chat-msg-head";
    const roleEl = document.createElement("span");
    roleEl.className = "chat-msg-role";
    roleEl.textContent = m.role === "user" ? "Dig" : String(m.model || "Gemini AI");
    const timeEl = document.createElement("span");
    timeEl.className = "muted num";
    timeEl.textContent = String(m.time || "");
    head.append(roleEl, timeEl);

    const body = document.createElement("div");
    body.className = "chat-msg-body";
    if (m.role === "user") {
      const p = document.createElement("p");
      p.textContent = m.text;
      body.appendChild(p);
    } else {
      body.appendChild(renderSafeMarkdown(m.text));
    }

    box.append(head, body);
    log.appendChild(box);
  }
  log.scrollTop = log.scrollHeight;
}

async function sendGeminiQuestion(question) {
  const key = getGeminiKey();
  const q = question.trim();
  if (!key || !q || state.chatBusy || !state.daily) return;

  const model = document.getElementById("gemini-model").value || "gemini-4-neon";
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
    // Security fix (S3): Pass API key ONLY in x-goog-api-key header, NEVER in URL query string!
    const url = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent`;
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-goog-api-key": key,
      },
      body: JSON.stringify({
        contents: [{ role: "user", parts: [{ text: prompt }] }],
        generationConfig: { temperature: 0.4, maxOutputTokens: 2048 },
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error?.message || `HTTP ${res.status}`);
    }
    const parts = data.candidates?.[0]?.content?.parts || [];
    const reply = parts.filter((p) => !p.thought).map((p) => p.text || "").join("").trim();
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
  wireOutsideClose(dialog);
}

function renderAll() {
  if (!state.daily || !state.backtest) return;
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

/* ---------- Boot ---------- */
async function boot() {
  purgeLegacyLocalStorageKey();
  initTabs();
  initResetDialog();
  initKeyDialog();

  state.brokerId = loadBrokerSelection();
  state.paper = loadPaperState();
  state.chatMessages = loadChatMessages();

  const brokerSelect = document.getElementById("broker-select");
  brokerSelect.value = state.brokerId;
  brokerSelect.addEventListener("change", (e) => {
    const next = e.target.value;
    if (BROKER_ORDER.includes(next)) {
      state.brokerId = next;
      saveBrokerSelection(next);
      renderAll();
    }
  });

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

  try {
    const [dailyRes, btRes] = await Promise.all([
      fetch("./data/daily.json"),
      fetch("./data/backtest.json"),
    ]);
    if (!dailyRes.ok || !btRes.ok) {
      throw new Error(`HTTP ${dailyRes.status}/${btRes.status}`);
    }
    state.daily = await dailyRes.json();
    state.backtest = await btRes.json();
    renderAll();
  } catch (err) {
    const grid = document.getElementById("strategy-grid");
    grid.replaceChildren();
    const box = document.createElement("div");
    box.className = "loading-box neg";
    box.textContent = `Kunne ikke indlæse markedsdata (daily.json / backtest.json): ${err.message}`;
    grid.appendChild(box);
  }
}

boot();
