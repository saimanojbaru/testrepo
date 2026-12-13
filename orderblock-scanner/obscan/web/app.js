import { ZoneChart, IST_OFFSET } from "./chart.js";
import { renderCard } from "./card.js";
import { tweenNumber } from "./fx.js";
import { MarketView, esc, fmtPx } from "./market.js";
import { wireSettings } from "./settings.js";
import { SinceChart } from "./since.js";
import { api, isNative, subscribe } from "./transport.js";

const PHONE = window.matchMedia("(max-width: 900px)");
const SESSION_OPEN_MIN = 9 * 60 + 15;
const SWIPE_CLOSE_PX = 80;

const state = {
  meta: null, tf: 5, selected: null, frames: null, price: null, alerts: [], unseen: 0,
  tiles: {}, count: 0, sheetOpen: false,
};

const $ = (id) => document.getElementById(id);
const istClock = (t) => new Date((t + IST_OFFSET) * 1000).toISOString().slice(11, 19);
const minuteOf = (ts) => Math.floor(((ts + IST_OFFSET) % 86400) / 60) - SESSION_OPEN_MIN;

const chart = new ZoneChart($("chart"));
const market = new MarketView({
  tiles: $("tiles"), picks: $("picks"), sectors: $("sectors"), indices: $("indices"),
  bUp: $("bUp"), bDown: $("bDown"), bUpBar: $("bUpBar"), bDownBar: $("bDownBar"),
}, (symbol) => select(symbol, true));
const since = new SinceChart($("sinceCanvas"), (symbol) => select(symbol, true));

// ----- selection, card, sheet ------------------------------------------------------------
function select(symbol, fromUser = false) {
  if (!symbol) return;
  const changed = symbol !== state.selected;
  state.selected = symbol;
  market.setSelected(symbol);
  since.selected = symbol;
  since.draw();
  renderCards();
  if (fromUser && PHONE.matches) openSheet();
  if (changed) {
    state.frames = null;
    loadChart();
  }
}

function renderCards() {
  const t = state.tiles[state.selected];
  renderCard($("cardDesk"), t, state.count);
  if (state.sheetOpen || !PHONE.matches) renderCard($("cardSheet"), t, state.count);
}

function openSheet() {
  state.sheetOpen = true;
  renderCard($("cardSheet"), state.tiles[state.selected], state.count);
  $("sheet").classList.add("open");
  $("sheet").setAttribute("aria-hidden", "false");
}

function closeSheet() {
  state.sheetOpen = false;
  $("sheet").classList.remove("open");
  $("sheet").setAttribute("aria-hidden", "true");
  $("sheet").querySelector(".sheet-body").style.transform = "";
}

function wireSheet() {
  const sheet = $("sheet");
  const body = sheet.querySelector(".sheet-body");
  sheet.addEventListener("click", (e) => {
    if (e.target.closest("[data-close]")) closeSheet();
    const chartBtn = e.target.closest("[data-chart]");
    if (chartBtn) { closeSheet(); showView("chart"); }
  });
  $("cardDesk").addEventListener("click", (e) => {
    if (e.target.closest("[data-chart]")) $("chart").scrollIntoView({ behavior: "smooth" });
  });
  // A stock tapped in an index's "What's moving" list opens that stock's card.
  for (const host of [$("cardDesk"), $("cardSheet")]) {
    host.addEventListener("pick", (e) => { if (state.tiles[e.detail]) select(e.detail, true); });
  }
  let startY = null;
  const grab = sheet.querySelector(".grab");
  grab.addEventListener("pointerdown", (e) => { startY = e.clientY; grab.setPointerCapture(e.pointerId); });
  grab.addEventListener("pointermove", (e) => {
    if (startY === null) return;
    body.style.transform = `translateY(${Math.max(0, e.clientY - startY)}px)`;
  });
  grab.addEventListener("pointerup", (e) => {
    const dy = startY === null ? 0 : e.clientY - startY;
    startY = null;
    if (dy > SWIPE_CLOSE_PX) closeSheet(); else body.style.transform = "";
  });
}

// Android back button: close the sheet, then return to the market, then leave the app.
window.__obscanBack = () => {
  if (state.sheetOpen) { closeSheet(); return true; }
  if (document.body.dataset.view !== "market") { showView("market"); return true; }
  return false;
};

function showView(view) {
  document.body.dataset.view = view;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
  if (view === "side") { state.unseen = 0; paintAlertBadge(); }
  if (view === "chart" && !state.frames) loadChart();
}

// ----- chart ---------------------------------------------------------------------------------
let chartRequest = 0;
async function loadChart() {
  if (!state.selected) return;
  const request = ++chartRequest;
  const res = await api("GET", `/api/chart/${encodeURIComponent(state.selected)}?tf=${state.tf}&limit=600`);
  if (!res.ok || request !== chartRequest) return;
  state.frames = res.body;
  state.price = res.body.price;
  chart.load(res.body.bars, state.tf);
  chart.setStructure(res.body, 0, res.body.price);
  paintChartHead();
}

function paintChartHead() {
  const t = state.tiles[state.selected];
  $("chartTitle").textContent = t ? t.name : state.selected || "—";
  tweenNumber($("chartPrice"), state.price ?? t?.price, fmtPx);
  const trend = state.frames?.trend;
  $("chartTrend").textContent = trend ? `${state.tf}m ${trend}` : "";
  $("chartTrend").className = `pill ${trend === "up" ? "up" : trend === "down" ? "down" : ""}`;
  chart.setPlan(t?.setup);
  const s = t?.setup;
  $("planStrip").innerHTML = s ? `<span class="grade g${s.grade}">${s.grade === "-" ? "·" : s.grade}</span>${esc(s.action)}` : "";
}

function buildTfSeg(timeframes) {
  $("tfSeg").innerHTML = timeframes.map((tf) => `<button type="button" data-tf="${tf}" class="${tf === state.tf ? "on" : ""}">${tf}m</button>`).join("");
}

// ----- alerts --------------------------------------------------------------------------------
function renderAlerts() {
  $("alerts").innerHTML = state.alerts.slice(0, 120).map((a) => `
    <button class="alert ${esc(a.severity)}" data-symbol="${esc(a.symbol)}">
      <span class="a-top"><b class="${a.direction === "bull" ? "up" : "down"}">${esc(a.symbol)}</b>
        ${a.grade ? `<span class="grade g${a.grade}">${a.grade}</span>` : ""}<span class="t">${esc(a.time)}</span></span>
      <span class="a-text">${esc(a.text)}</span>${a.plan ? `<span class="a-plan">${esc(a.plan)}</span>` : ""}
    </button>`).join("") || '<div class="empty">No alerts yet. Zone touches, sweeps and breakouts land here with their plan.</div>';
}

function paintAlertBadge() {
  const badge = $("alertBadge");
  badge.hidden = state.unseen === 0;
  badge.textContent = state.unseen > 9 ? "9+" : String(state.unseen);
}

function onAlert(alert) {
  state.alerts.unshift(alert);
  state.alerts.length = Math.min(state.alerts.length, 300);
  if (document.body.dataset.view !== "side" && alert.severity === "high") state.unseen += 1;
  paintAlertBadge();
  renderAlerts();
}

// ----- live messages ---------------------------------------------------------------------------
function setBadge(meta, status, error, feedError) {
  const badge = $("feedBadge");
  const label = meta?.simulated ? "PRACTICE DATA" : (meta?.feed || "").toUpperCase();
  const problem = error || feedError;
  badge.textContent = problem ? `${label} · ${problem}` : status === "live" ? label : `${label} · ${status}`;
  badge.title = badge.textContent;
  badge.className = `badge ${problem ? "error" : meta?.simulated ? "sim" : status === "live" ? "live" : ""}`;
}

function applyMeta(meta) {
  const changed = !state.meta || state.meta.timeframes.join() !== meta.timeframes.join();
  state.meta = meta;
  if (changed) {
    if (!meta.timeframes.includes(state.tf)) state.tf = meta.timeframes[0];
    buildTfSeg(meta.timeframes);
  }
  if (state.selected && !meta.symbols.includes(state.selected)) {
    state.selected = null;
    state.frames = null;
  }
  setBadge(meta, meta.status, meta.error, meta.feed_error);
}

function onPulse(msg) {
  const indices = msg.indices || [];
  state.tiles = Object.fromEntries([...msg.tiles, ...indices].map((t) => [t.symbol, t]));
  state.count = msg.breadth.n;
  document.body.classList.toggle("warming", msg.status !== "live" && msg.status !== "ended");
  setBadge(state.meta, msg.status, msg.error, msg.feed_error);
  if (msg.ts) $("clock").textContent = istClock(msg.ts);
  market.update(msg);
  if (msg.paths) since.paths = msg.paths;
  since.visible = market.visibleSet();
  since.setReference(indices[0]?.symbol, new Set(indices.map((t) => t.symbol)));
  $("sinceRef").textContent = indices.length ? `· dashed: ${indices[0].name}` : "";
  since.setLive([...msg.tiles, ...indices], minuteOf);
  if (!state.selected && msg.tiles.length) select(msg.picks[0] || market.tiles[0]?.symbol);
  renderCards();
  if (state.frames) paintChartHead();
}

function handle(msg) {
  switch (msg.type) {
    case "hello":
      applyMeta(msg.meta);
      state.alerts = [...msg.alerts].reverse();
      renderAlerts();
      if (state.selected) loadChart();
      break;
    case "pulse":
      onPulse(msg);
      break;
    case "ticks":
      for (const item of msg.items) {
        if (item.symbol !== state.selected) continue;
        state.price = item.price;
        tweenNumber($("chartPrice"), item.price, fmtPx);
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
        chart.setStructure(state.frames, 0, state.price);
        paintChartHead();
      }
      break;
    case "alert":
      onAlert(msg.alert);
      break;
    default:
      break;
  }
}

// ----- controls ----------------------------------------------------------------------------------
function wireControls() {
  $("tabs").addEventListener("click", (e) => { const v = e.target.closest("button")?.dataset.view; if (v) showView(v); });
  $("chartBack").addEventListener("click", () => showView("market"));
  $("sortSeg").addEventListener("click", (e) => {
    const b = e.target.closest("[data-sort]");
    if (!b) return;
    $("sortSeg").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    market.setSort(b.dataset.sort);
  });
  $("search").addEventListener("input", (e) => {
    market.setSearch(e.target.value);
    since.visible = market.visibleSet();
    since.draw();
  });
  $("sectors").addEventListener("click", () => setTimeout(() => { since.visible = market.visibleSet(); since.draw(); }));
  $("tfSeg").addEventListener("click", (e) => {
    const b = e.target.closest("[data-tf]");
    if (!b) return;
    state.tf = Number(b.dataset.tf);
    buildTfSeg(state.meta.timeframes);
    loadChart();
  });
  $("alerts").addEventListener("click", (e) => select(e.target.closest("[data-symbol]")?.dataset.symbol, true));
  wireSheet();
}

async function init() {
  document.body.classList.add("warming");
  let res = await api("GET", "/api/meta");
  while (!res.ok) {  // the engine may still be starting (app launch)
    $("feedBadge").textContent = "starting…";
    await new Promise((r) => setTimeout(r, 500));
    res = await api("GET", "/api/meta");
  }
  state.tf = res.body.timeframes[0];
  applyMeta(res.body);
  wireControls();
  wireSettings();
  document.body.classList.toggle("native", isNative);
  renderAlerts();
  subscribe(handle, (up) => $("connDot").classList.toggle("ok", up));
}

init();
