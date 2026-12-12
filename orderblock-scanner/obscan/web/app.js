import { ZoneChart, IST_OFFSET } from "./chart.js";
import { wireSettings } from "./settings.js";
import { api, isNative, subscribe } from "./transport.js";

const NEAR_PCT = 0.35;
const FACTOR_LABELS = {
  displacement: "Displacement", fvg: "Fair value gap", volume: "Volume", delta: "Buy/sell delta",
  sweep: "Liquidity sweep", htf: "HTF trend", freshness: "Freshness",
};
const STATUS_RANK = { in_demand: 0, in_supply: 0, near_demand: 1, near_supply: 1, "": 2 };

const state = {
  meta: null,
  tf: 5,
  minScore: 40,
  selected: null,
  rows: [],
  frames: null,
  price: null,
  alerts: [],
  notify: false,
  search: "",
};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n, d = 2) => (n === null || n === undefined ? "—" : Number(n).toFixed(d));
const istTime = (t, withDate = false) => {
  const d = new Date((t + IST_OFFSET) * 1000).toISOString();
  return withDate ? `${d.slice(0, 10)} ${d.slice(11, 16)}` : d.slice(11, 16);
};
const scoreClass = (s) => (s >= 70 ? "hi" : s >= 50 ? "mid" : "lo");

function distancePct(z, price) {
  if (price >= z.bottom && price <= z.top) return 0;
  if (z.direction === "bull") return (price - (price > z.top ? z.top : z.bottom)) / price * 100;
  return ((price < z.bottom ? z.bottom : z.top) - price) / price * 100;
}

const chart = new ZoneChart($("chart"));

// ----- scanner table ------------------------------------------------------------------
function nearestQualified(row, direction) {
  const zones = (row.zones || []).filter((z) => z.direction === direction && z.score >= state.minScore);
  return zones.sort((a, b) => Math.abs(a.dist) - Math.abs(b.dist))[0] || null;
}

function rowStatus(demand, supply) {
  if (demand && demand.dist === 0) return "in_demand";
  if (supply && supply.dist === 0) return "in_supply";
  if (demand && demand.dist > 0 && demand.dist <= NEAR_PCT) return "near_demand";
  if (supply && supply.dist > 0 && supply.dist <= NEAR_PCT) return "near_supply";
  return "";
}

function zoneCell(z) {
  if (!z) return '<span class="muted">—</span>';
  const where = z.dist === 0 ? "<b>IN</b>" : `${fmt(z.dist)}%`;
  return `<span class="zcell">${where}<span class="score ${scoreClass(z.score)}">${z.score}</span>`
    + `<span class="muted">${z.tf}m</span></span>`;
}

function trendCell(trends) {
  const arrows = Object.entries(trends || {}).map(([tf, t]) => {
    const cls = t === "up" ? "up" : t === "down" ? "down" : "muted";
    const glyph = t === "up" ? "▲" : t === "down" ? "▼" : "•";
    return `<span class="${cls}" title="${tf}m trend: ${t}">${glyph}</span>`;
  });
  return arrows.join(" ");
}

function renderTable() {
  const term = state.search.trim().toUpperCase();
  const prepared = state.rows
    .filter((r) => !term || r.symbol.includes(term))
    .map((r) => {
      const demand = nearestQualified(r, "bull");
      const supply = nearestQualified(r, "bear");
      const near = Math.min(...[demand, supply].filter(Boolean).map((z) => Math.abs(z.dist)), 99);
      return { r, demand, supply, status: rowStatus(demand, supply), near };
    })
    .sort((a, b) => STATUS_RANK[a.status] - STATUS_RANK[b.status] || a.near - b.near);
  $("scanTable").querySelector("tbody").innerHTML = prepared.map(({ r, demand, supply, status }) => {
    const chg = r.change_pct;
    const chgCls = chg > 0 ? "up" : chg < 0 ? "down" : "muted";
    const sel = r.symbol === state.selected ? " selected" : "";
    return `<tr data-symbol="${esc(r.symbol)}" class="${status}${sel}">
      <td><b>${esc(r.symbol)}</b></td>
      <td class="num">${fmt(r.price)}</td>
      <td class="num ${chgCls}">${chg === null ? "—" : fmt(chg)}</td>
      <td>${trendCell(r.trends)}</td>
      <td>${zoneCell(demand)}</td>
      <td>${zoneCell(supply)}</td></tr>`;
  }).join("") || '<tr><td colspan="6" class="empty">Waiting for data…</td></tr>';
}

// ----- zone detail ---------------------------------------------------------------------
function maxPoints() {
  const w = state.meta?.weights || {};
  const total = Object.values(w).reduce((a, b) => a + b, 0) || 1;
  return Object.fromEntries(Object.entries(w).map(([k, v]) => [k, (v * 100) / total]));
}

function renderZones() {
  const box = $("zoneList");
  if (!state.frames || state.price === null) {
    box.innerHTML = '<div class="empty">Select a symbol.</div>';
    return;
  }
  const price = state.price;
  const caps = maxPoints();
  const zones = state.frames.zones
    .filter((z) => z.state === "broken" || z.score >= state.minScore)
    .map((z) => ({ ...z, dist: distancePct(z, price) }))
    .sort((a, b) => (a.state === "broken") - (b.state === "broken") || Math.abs(a.dist) - Math.abs(b.dist));
  if (!zones.length) {
    box.innerHTML = `<div class="empty">No zones at score ≥ ${state.minScore}.</div>`;
    return;
  }
  box.innerHTML = zones.map((z) => {
    const side = z.direction === "bull" ? "Demand" : "Supply";
    const distal = z.direction === "bull" ? z.bottom : z.top;
    const riskPct = Math.abs(price - distal) / price * 100;
    const where = z.state === "broken" ? `broken ${istTime(z.broken_time)}` : z.dist === 0 ? "price inside" : `${fmt(z.dist)}% away`;
    const factors = Object.entries(z.factors).map(([k, pts]) => {
      const cap = caps[k] || 1;
      return `<span>${FACTOR_LABELS[k] || k}</span><span class="bar"><i style="width:${Math.min(100, (pts / cap) * 100)}%"></i></span><span>${fmt(pts, 1)}</span>`;
    }).join("");
    return `<div class="zone ${z.direction} ${z.state}">
      <div class="row"><span><span class="tag ${z.direction}">${z.tf}m ${side}</span> ${fmt(z.bottom)} – ${fmt(z.top)}</span>
        <span class="score ${scoreClass(z.score)}">${z.score}</span></div>
      <div class="meta">${esc(z.kind)} · ${esc(z.state)}${z.touches ? ` · ${z.touches} touch` : ""} · ${where}</div>
      <div class="meta">Invalid on a close ${z.direction === "bull" ? "below" : "above"} ${fmt(distal)}
        (${fmt(riskPct)}% from price) · formed ${istTime(z.ob_time, true)}</div>
      <div class="factors">${factors}</div></div>`;
  }).join("");
}

// ----- alerts ----------------------------------------------------------------------------
function renderAlerts() {
  const shown = state.alerts.filter((a) => a.score === undefined || a.score >= state.minScore);
  $("alerts").innerHTML = shown.slice(0, 120).map((a) =>
    `<div class="alert ${esc(a.severity)}" data-symbol="${esc(a.symbol)}">
      <span class="t">${esc(a.time)}</span><span class="s ${a.direction === "bull" ? "up" : "down"}">${esc(a.symbol)}</span>${esc(a.text)}</div>`
  ).join("") || '<div class="empty">No alerts yet.</div>';
}

let audio;
function beep() {
  try {
    audio = audio || new AudioContext();
    const osc = audio.createOscillator();
    const gain = audio.createGain();
    osc.frequency.value = 880;
    gain.gain.value = 0.05;
    osc.connect(gain).connect(audio.destination);
    osc.start();
    osc.stop(audio.currentTime + 0.15);
  } catch (err) {
    // audio is optional; browsers may block it until a user gesture
  }
}

function onAlert(alert) {
  state.alerts.unshift(alert);
  state.alerts.length = Math.min(state.alerts.length, 300);
  renderAlerts();
  const worthy = alert.severity === "high" && (alert.score === undefined || alert.score >= state.minScore);
  if (state.notify && worthy) {
    beep();
    if ("Notification" in window && Notification.permission === "granted") {
      new Notification(`${alert.symbol} · ${alert.tf}m`, { body: alert.text, tag: `${alert.symbol}-${alert.kind}` });
    }
  }
}

// ----- chart -------------------------------------------------------------------------------
let chartRequest = 0;
async function loadChart() {
  if (!state.selected) return;
  const request = ++chartRequest;
  const res = await api("GET", `/api/chart/${encodeURIComponent(state.selected)}?tf=${state.tf}&limit=600`);
  if (!res.ok || request !== chartRequest) return;
  const data = res.body;
  state.frames = data;
  state.price = data.price;
  chart.load(data.bars, state.tf);
  chart.setStructure(data, state.minScore, data.price);
  $("chartTitle").textContent = `${state.selected} · ${state.tf}m`;
  updateTrendPill(data.trend);
  renderZones();
}

function updateTrendPill(trend) {
  const pill = $("chartTrend");
  pill.textContent = `structure: ${trend}`;
  pill.className = `pill ${trend === "up" ? "up" : trend === "down" ? "down" : ""}`;
}

function showView(view) {
  document.body.dataset.view = view;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
}

function select(symbol, fromUser = false) {
  if (fromUser && window.matchMedia("(max-width: 900px)").matches) showView("chart");
  if (!symbol || symbol === state.selected) return;
  state.selected = symbol;
  state.frames = null;
  renderTable();
  loadChart();
}

// ----- websocket -----------------------------------------------------------------------------
function setBadge(meta, status, error, feedError) {
  const badge = $("feedBadge");
  const label = meta?.simulated ? "SIMULATED DATA" : (meta?.feed || "").toUpperCase();
  const problem = error || feedError;
  badge.textContent = problem ? `${label} · ${problem}` : `${label} · ${status}`;
  badge.title = badge.textContent;
  badge.className = `badge ${problem ? "error" : meta?.simulated ? "sim" : status === "live" ? "live" : ""}`;
}

function applyMeta(meta) {
  const changed = !state.meta || state.meta.timeframes.join() !== meta.timeframes.join();
  state.meta = meta;
  if (changed) {
    if (!meta.timeframes.includes(state.tf)) state.tf = meta.timeframes[0];
    $("tfSelect").innerHTML = meta.timeframes.map((tf) => `<option value="${tf}">${tf}m</option>`).join("");
    $("tfSelect").value = String(state.tf);
  }
  if (state.selected && !meta.symbols.includes(state.selected)) {
    state.selected = null;
    state.frames = null;
  }
  setBadge(meta, meta.status, meta.error, meta.feed_error);
}

function handle(msg) {
  switch (msg.type) {
    case "hello":
      applyMeta(msg.meta);
      state.alerts = [...msg.alerts].reverse();
      renderAlerts();
      if (state.selected) loadChart();
      break;
    case "overview":
      state.rows = msg.rows;
      setBadge(state.meta, msg.status, msg.error, msg.feed_error);
      if (!state.selected && msg.rows.length) select(msg.rows[0].symbol);
      renderTable();
      break;
    case "ticks":
      for (const item of msg.items) {
        if (item.ts) $("dataTime").textContent = `data ${istTime(item.ts, true)} IST`;
        if (item.symbol !== state.selected) continue;
        state.price = item.price;
        const bar = item.forming[String(state.tf)];
        if (bar && state.frames) chart.update(bar);
      }
      break;
    case "bar":
      if (msg.symbol === state.selected && msg.tf === state.tf && state.frames) chart.update(msg.bar);
      break;
    case "structure":
      if (msg.symbol === state.selected && state.frames) {
        state.frames = { ...state.frames, ...msg.frames[String(state.tf)] };
        chart.setStructure(state.frames, state.minScore, state.price);
        updateTrendPill(state.frames.trend);
        renderZones();
      }
      break;
    case "alert":
      onAlert(msg.alert);
      break;
    default:
      break;
  }
}

function connect() {
  subscribe(handle, (up) => $("connDot").classList.toggle("ok", up));
}

// ----- controls -------------------------------------------------------------------------------
function wireControls() {
  $("tfSelect").addEventListener("change", (e) => { state.tf = Number(e.target.value); loadChart(); });
  $("minScore").addEventListener("input", (e) => {
    state.minScore = Number(e.target.value);
    $("minScoreOut").textContent = state.minScore;
    renderTable();
    renderZones();
    renderAlerts();
    if (state.frames) chart.setStructure(state.frames, state.minScore, state.price);
  });
  $("search").addEventListener("input", (e) => { state.search = e.target.value; renderTable(); });
  $("scanTable").addEventListener("click", (e) => select(e.target.closest("tr[data-symbol]")?.dataset.symbol, true));
  $("alerts").addEventListener("click", (e) => select(e.target.closest("[data-symbol]")?.dataset.symbol, true));
  $("tabs").addEventListener("click", (e) => { const v = e.target.closest("button")?.dataset.view; if (v) showView(v); });
  $("notifyBtn").addEventListener("click", async () => {
    state.notify = !state.notify;
    if (state.notify && "Notification" in window && Notification.permission === "default") {
      await Notification.requestPermission();
    }
    $("notifyBtn").classList.toggle("on", state.notify);
    $("notifyBtn").textContent = state.notify ? "Alerts on" : "Enable alerts";
    if (state.notify) beep();
  });
}

async function init() {
  let res = await api("GET", "/api/meta");
  while (!res.ok) {  // the engine may still be starting (app launch)
    $("feedBadge").textContent = "starting…";
    await new Promise((r) => setTimeout(r, 500));
    res = await api("GET", "/api/meta");
  }
  state.tf = res.body.timeframes[0];
  applyMeta(res.body);
  showView("scanner");
  wireControls();
  wireSettings();
  if (isNative) $("notifyBtn").hidden = true;  // the app raises system notifications itself
  renderTable();
  renderZones();
  renderAlerts();
  connect();
}

init();
