import { ZoneChart, IST_OFFSET } from "./chart.js";
import { BoardView } from "./board.js";
import { renderCard, setContext, setWatched } from "./card.js";
import { paintHead, setClock, setConnection, setDataLine, wireChrome } from "./chrome.js";
import { FlowView } from "./flow.js";
import { wireGuide } from "./guide.js";
import { tweenNumber } from "./fx.js";
import { MarketView, esc, fmtPx, fmtR, rTone } from "./market.js";
import { ReviewView } from "./review.js";
import { wireSettings } from "./settings.js";
import { SinceChart } from "./since.js";
import { api, isNative, subscribe } from "./transport.js";

const PHONE = window.matchMedia("(max-width: 900px)");
const SESSION_OPEN_MIN = 9 * 60 + 15;
const SESSION_CLOSE_MIN = 15 * 60 + 30;
const SWIPE_CLOSE_PX = 80;
const LOUD = new Set(["critical", "high"]);
const TIER_LABEL = { critical: "CRITICAL", high: "HIGH", medium: "MEDIUM", low: "LOW", digest: "DIGEST" };
const TIER_ICON = { critical: "alert", high: "alert", medium: "info", digest: "clock" };
const HEALTH_POLL_MS = 30000;
const WEEKEND = new Set([0, 6]);
const SEEN_KEY = "obscan.seen";

const state = {
  meta: null, tf: 5, selected: null, frames: null, price: null, alerts: [], unseen: 0,
  tiles: {}, count: 0, sheetOpen: false, filter: "priority", seen: loadSeen(), lastTs: 0, instrument: "options",
  openChecks: new Set(),  // alert keys whose factor checklist is open: a re-render keeps it open
};

function loadSeen() {
  try { return new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || "[]")); } catch { return new Set(); }
}
function saveSeen() {
  try { localStorage.setItem(SEEN_KEY, JSON.stringify([...state.seen].slice(-500))); } catch { /* private mode */ }
}
const alertKey = (a) => `${a.ts}|${a.symbol}|${a.kind}|${a.zone_id || ""}`;

const $ = (id) => document.getElementById(id);
const istClock = (t) => new Date((t + IST_OFFSET) * 1000).toISOString().slice(11, 19);
const minuteOf = (ts) => Math.floor(((ts + IST_OFFSET) % 86400) / 60) - SESSION_OPEN_MIN;
const icon = (name) => `<svg class="ico"><use href="#i-${name}"/></svg>`;
const minus = (text) => text.replace(/(^|[\s(])-(?=\d)/g, "$1\u2212");  // typographic minus before numbers

/** Where the exchange day is at `ts`, in words (holidays are not known here: the feed's silence shows them). */
function sessionText(ts, status, practice) {
  if (status !== "live") return status === "ended" ? "replay ended" : status || "";
  if (practice) return "practice session";
  const ist = new Date((ts + IST_OFFSET) * 1000);
  const minute = ist.getUTCHours() * 60 + ist.getUTCMinutes();
  if (WEEKEND.has(ist.getUTCDay())) return "market closed";
  if (minute < SESSION_OPEN_MIN) return "pre-open";
  return minute < SESSION_CLOSE_MIN ? "market open" : "market closed";
}

const chart = new ZoneChart($("chart"));
const market = new MarketView({
  tiles: $("tiles"), picks: $("picks"), sectors: $("sectors"), indices: $("indices"),
  bUp: $("bUp"), bDown: $("bDown"), bUpBar: $("bUpBar"), bDownBar: $("bDownBar"),
}, (symbol) => select(symbol, true));
const since = new SinceChart($("sinceCanvas"), (symbol) => select(symbol, true));
// The Flow tab reads only: a row opens the stock's existing card, a risk chip opens the dialog it names.
const flow = new FlowView($("flow"), {
  onPick: (symbol) => { if (state.tiles[symbol]) select(symbol, true); },
  onHealth: () => openHealth(),
  canPick: (symbol) => Boolean(state.tiles[symbol]),
});
// The Board reads only, like Flow: a row opens the stock's existing card, its footer the evidence.
const board = new BoardView($("board"), {
  onPick: (symbol) => { if (state.tiles[symbol]) select(symbol, true); },
  onEvidence: () => openEvidence(),
  canPick: (symbol) => Boolean(state.tiles[symbol]),
});
let lastRecord = null;   // /api/record: the Alerts screen's record and the Research tab's gate
const research = new ReviewView($("research"), { record: () => lastRecord });
/** Flow, Board and Research are phone tabs, and on a wider screen each takes the left column's place. */
const shown = (tab) => (PHONE.matches ? document.body.dataset.view === tab : document.body.dataset.left === tab);
function paintTabs() {
  flow.setVisible(shown("flow"));
  board.setVisible(shown("board"));
  research.setVisible(shown("research"));
}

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
  paintHead(view);
  if (view === "side") { state.unseen = 0; paintAlertBadge(); }
  if (view === "chart" && !state.frames) loadChart();
  paintTabs();
}

function showLeft(left) {
  document.body.dataset.left = left;
  $("leftSeg").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.left === left));
  paintTabs();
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
  $("chartTrend").className = `tag ${trend === "up" ? "up" : trend === "down" ? "down" : ""}`;
  chart.setPlan(t?.setup);
  const s = t?.setup;
  $("planKey").hidden = !(s && s.entry != null);  // an index has levels, no plan lines
  const own = t?.costs?.rows?.[state.instrument];
  const net = own ? `<span class="tag ${rTone(own.net_r)}" title="an estimate, not a forecast">${fmtR(own.net_r)} after costs</span>` : "";
  $("planStrip").innerHTML = s ? `<span class="grade g${s.grade}">${s.grade === "-" ? "" : s.grade}</span>`
    + `<span>${esc(s.action)}</span>${net}` : "";
}

function buildTfSeg(timeframes) {
  $("tfSeg").innerHTML = timeframes.map((tf) => `<button type="button" data-tf="${tf}" class="${tf === state.tf ? "on" : ""}">${tf}m</button>`).join("");
}

// ----- alerts: priority tiers, why it did or did not buzz, seen / snooze ---------------------
function routeText(a) {
  const parts = [];
  for (const [channel, d] of Object.entries(a.route || {})) {
    const name = channel === "phone" ? (isNative ? "phone" : "desktop") : channel;
    parts.push(d.send ? `buzzed on ${name}` : `no buzz on ${name}: ${d.reason}`);
  }
  return parts.join(" · ");
}

// The risk profile's verdict on a grade-A plan (0.11.0): what it adds to the plan, or why it skips it. Tested
// never gates and its exit is the plan's own, so it shows only what the plan does not already say.
function profileText(v) {
  if (!v.takes) return v.gates ? `${v.label} skips it: ${v.reason}` : "";
  const ex = v.exit;
  const parts = [];
  if (ex.target_r !== 2 || ex.break_even_at != null) {
    const move = ex.break_even_at != null ? `, stop to entry once ${fmtPx(ex.break_even_at)} trades` : "";
    parts.push(`target ${fmtPx(ex.target)} (${ex.target_r}R)${move}`);
  }
  if (v.risk?.per_trade) parts.push(`risk ₹${v.risk.per_trade.toLocaleString("en-IN")} a trade`);
  if (v.max_trades) parts.push(`trade ${v.trades_today} of ${v.max_trades} today`);
  return `${v.label}: ${parts.length ? parts.join(" · ") : "the plan as shown"}`;
}

const groupTitle = (g) => ({
  decides: "Decides the grade and the buzz",
  context: `Context, tested on two years of trades: none reached the bar (|z| ${evidence?.factor_z_select ?? 2.9} `
    + "in the design year, then z 1.645 the same way the year before), so none is used",
  "not measured": "Not measured by the app: check these yourself",
}[g]);
// Every factor behind a grade-A plan, joined with the inventory the evidence screen serves.
function checklistHtml(a, key) {
  const inventory = evidence?.factors || [];
  if (!a.checklist?.length || !inventory.length) return "";
  const values = new Map(a.checklist.map((r) => [r.key, r]));
  const rows = inventory.map((f) => ({ ...f, value: values.get(f.key)?.value ?? null, has: values.get(f.key)?.has ?? null }));
  const mark = (r) => (r.group !== "decides" ? '<b class="ck"></b>' : r.has === true ? '<b class="ck yes">✓</b>'
    : r.has === false ? '<b class="ck no">✗</b>' : '<b class="ck">·</b>');
  const groups = ["decides", "context", "not measured"].map((g) => {
    const part = rows.filter((r) => r.group === g);
    if (!part.length) return "";
    const items = part.map((r) => `<li>${mark(r)}<span class="ck-name">${esc(r.name)}</span>`
      + `<span class="ck-val">${r.value != null ? esc(minus(String(r.value))) : ""}</span>`
      + `<small>${esc(minus(r.note))}</small></li>`).join("");
    return `<h4>${esc(groupTitle(g))}</h4><ul>${items}</ul>`;
  }).join("");
  return `<details class="a-check" data-check="${esc(key)}"${state.openChecks.has(key) ? " open" : ""}>
    <summary>Every factor (${rows.length})</summary>${groups}</details>`;
}

// A sweep is not coloured as a call: tested, the price did not reverse after one any more often than it kept going.
function dirClass(a) {
  if (a.kind === "sweep") return "";
  return a.direction === "bull" ? "up" : a.direction === "bear" ? "down" : "";
}

function alertRow(a, fresh) {
  const tier = a.tier || "low";
  const key = alertKey(a);
  const seen = state.seen.has(key);
  const enter = fresh ? " enter" : "";
  const label = `<span class="tier t-${esc(tier)}">${TIER_ICON[tier] ? icon(TIER_ICON[tier]) : ""}${TIER_LABEL[tier] || esc(tier)}</span>`;
  if (a.kind === "digest") {
    return `<div class="alert tier-digest${enter}"><div class="a-main"><span class="a-top">${label}<b>${esc(a.title || "Digest")}</b>
      <span class="t">${esc(a.time || "")}</span></span><span class="a-plan">${esc(a.text)}</span></div></div>`;
  }
  const loud = LOUD.has(tier);
  return `
    <div class="alert tier-${esc(tier)}${seen ? " seen" : ""}${enter}">
      <button class="a-main" type="button" data-symbol="${esc(a.symbol)}" data-key="${esc(key)}">
        <span class="a-top">${label}<b class="${dirClass(a)}">${esc(a.symbol)}</b>
          ${a.grade ? `<span class="grade g${a.grade}">${a.grade}</span>` : ""}${a.practice ? '<span class="tag">practice</span>' : ""}
          <span class="t">${esc(a.time)}</span></span>
        <span class="a-text">${esc(a.text)}</span>${a.plain ? `<span class="a-plain ${dirClass(a)}">${esc(a.plain)}</span>` : ""}
        ${a.plan ? `<span class="a-plan">${esc(a.plan)}</span>` : ""}
        ${a.profile && a.grade === "A" && profileText(a.profile) ? `<span class="a-prof ${a.profile.takes ? "take" : "skip"}">${esc(minus(profileText(a.profile)))}</span>` : ""}
        <span class="a-why">${esc(a.why || "")}${a.route ? ` · ${esc(routeText(a))}` : ""}</span>
      </button>
      ${checklistHtml(a, key)}
      ${loud ? `<div class="a-act">
        ${seen ? "" : `<button type="button" data-seen="${esc(key)}">Seen</button>`}
        <button type="button" data-snooze="${esc(a.symbol)}" data-min="60">Snooze 1h</button>
        <button type="button" data-snooze="${esc(a.symbol)}" data-min="today">Mute today</button></div>` : ""}
    </div>`;
}

const shownAlerts = new Set();  // alert keys already on screen
function renderAlerts() {
  const list = state.filter === "priority" ? state.alerts.filter((a) => LOUD.has(a.tier) || a.kind === "digest")
    : state.alerts;
  const empty = state.filter === "priority"
    ? "Nothing critical or high yet. Critical means a grade-A plan whose stop covers your costs (an estimate); All shows every alert."
    : "No alerts yet. Zone touches, sweeps and breakouts land here with their plan and priority.";
  // Only rows not shown before slide in; a re-render never replays the animation on the whole list.
  const rows = list.slice(0, 120);
  const html = rows.map((a) => alertRow(a, shownAlerts.size > 0 && !shownAlerts.has(alertKey(a)))).join("")
    || `<div class="empty">${empty}</div>`;
  const host = $("alerts");
  if (host._h !== html) { host.innerHTML = html; host._h = html; }
  for (const a of rows) shownAlerts.add(alertKey(a));
}

function paintAlertBadge() {
  const badge = $("alertBadge");
  badge.hidden = state.unseen === 0;
  badge.textContent = state.unseen > 9 ? "9+" : String(state.unseen);
}

function notifyDesktop(a) {
  if (isNative || !("Notification" in window) || Notification.permission !== "granted") return;
  if (!a.route?.phone?.send) return;
  const title = a.kind === "digest" ? a.title : `${a.practice ? "[Practice] " : ""}${TIER_LABEL[a.tier] || ""} ${a.symbol}`;
  const body = [a.plain, a.text, a.plan, a.why].filter(Boolean).join("\n");  // the plain plan first
  const note = new Notification(title, { body, tag: alertKey(a) });
  note.onclick = () => { window.focus(); if (a.symbol) select(a.symbol, true); };
}

function onAlert(alert) {
  state.alerts.unshift(alert);
  state.alerts.length = Math.min(state.alerts.length, 300);
  if (document.body.dataset.view !== "side" && LOUD.has(alert.tier)) state.unseen += 1;
  paintAlertBadge();
  renderAlerts();
  notifyDesktop(alert);
}

function minutesToClose() {
  const istMin = Math.floor(((state.lastTs || Date.now() / 1000) + IST_OFFSET) % 86400 / 60);
  return Math.max(60, SESSION_CLOSE_MIN - istMin);
}

async function snooze(symbol, minutes) {
  const res = await api("POST", "/api/notify/snooze", { symbol, minutes });
  $("record").dataset.msg = res.ok ? `${symbol} will not buzz for ${minutes} min.` : "Could not snooze.";
  paintRecord();
  setTimeout(() => { $("record").dataset.msg = ""; paintRecord(); }, 6000);
}

// ----- live record: how plan alerts actually did -------------------------------------------------
async function loadRecord() {
  const res = await api("GET", "/api/record");
  if (res.ok) { lastRecord = res.body; paintRecord(); research.paintGate(); }
}

function paintRecord() {
  const host = $("record");
  const msg = host.dataset.msg ? `<small class="ok">${esc(host.dataset.msg)}</small>` : "";
  const rec = lastRecord?.record || {};
  const open = lastRecord?.open || 0;
  const practice = lastRecord?.practice;
  const rows = ["A", "B", "C", "all"].filter((g) => rec[g]).map((g) => {
    const r = rec[g];
    return `<span>${g === "all" ? "All" : `<span class="grade g${g}">${g}</span>`}</span><span>${r.n} · ${Math.round(r.win * 100)}% win</span>`
      + `<b class="${rTone(r.avg_r) === "down" ? "down" : rTone(r.avg_r) ? "up" : ""}">${fmtR(r.avg_r)}</b>`
      + (r.days < 2 ? '<span class="muted" title="The margin of error needs trades from two or more days">±—</span>'
        : `<span class="muted">±${r.se.toFixed(2)}</span>`);
  }).join("");
  const n = rec.all?.n || 0;
  const verdict = n === 0 ? "No plan alert has finished yet; this fills in as the app runs in market hours."
    : n < 30 ? `Too few to judge (${n}); wait for 30+ before trusting the average.` : "";
  const pr = lastRecord?.protocol;
  const next = pr?.next_look || pr?.looks?.[pr.looks.length - 1] || 1;
  const ft = pr ? `<div class="ft"><div class="r-head"><b>Forward test</b><small>grade A, ${esc(lastRecord.instrument)}, `
    + `after costs, real trades only</small></div>
      <div class="ft-bar" title="${pr.n} of ${next} trades to the next look"><i style="width:${Math.min(100, pr.n / next * 100)}%"></i></div>
      <small class="note">${esc(pr.text)}</small></div>` : "";
  host.innerHTML = `<div class="r-head"><b>${practice ? "Practice record" : "Live record"}</b><small>plan alerts, entry at the alert, `
    + `before costs${open ? ` · ${open} open` : ""}</small></div>`
    + `${rows ? `<div class="r-grid"><span class="h">Grade</span><span class="h">Trades</span><span class="h">Avg</span><span class="h">SE</span>${rows}</div>` : ""}`
    + `${verdict ? `<small class="note">${verdict}</small>` : ""}${ft}${msg}`;
}

// ----- live messages ---------------------------------------------------------------------------
function setBadge(meta, status, error, feedError, stale = 0) {
  const badge = $("feedBadge");
  const label = meta?.practice ? "PRACTICE DATA" : (meta?.feed || "").toUpperCase();
  const problem = error || feedError || (stale ? `${stale} stale price${stale > 1 ? "s" : ""}` : "");
  const long = problem ? `${label} · ${problem}` : status === "live" ? `${label} · LIVE` : `${label} · ${status}`;
  const short = problem ? "DATA ERROR" : meta?.practice ? "PRACTICE" : status === "live" ? "LIVE" : String(status).toUpperCase();
  badge.innerHTML = `<span class="long">${esc(long)}</span><span class="short">${esc(short)}</span>`;
  badge.title = long;
  badge.className = `status-chip ${problem ? "is-error" : meta?.practice ? "is-practice" : status === "live" ? "is-live" : ""}`;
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
  $("footMeta").textContent = `obscan ${meta.version || ""}`;
}

function onPulse(msg) {
  const indices = msg.indices || [];
  state.tiles = Object.fromEntries([...msg.tiles, ...indices].map((t) => [t.symbol, t]));
  setWatched(Object.keys(state.tiles));
  state.count = msg.breadth.n;
  state.instrument = msg.instrument || "options";
  setContext({ breadth: msg.breadth, instrument: state.instrument });
  paintCalendar(msg.calendar);
  document.body.classList.toggle("warming", msg.status !== "live" && msg.status !== "ended");
  setBadge(state.meta, msg.status, msg.error, msg.feed_error, msg.stale || 0);
  if (msg.ts) { setClock(istClock(msg.ts)); state.lastTs = msg.ts; }
  $("sessionLabel").textContent = sessionText(msg.ts || state.lastTs, msg.status, msg.practice);
  market.update(msg);
  if (msg.paths) since.paths = msg.paths;
  since.visible = market.visibleSet();
  since.setReference(indices[0]?.symbol, new Set(indices.map((t) => t.symbol)));
  $("sinceRef").textContent = indices.length ? `dashed: ${indices[0].name}` : "";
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
      loadRecord();
      if (state.selected) loadChart();
      break;
    case "outcome":
    case "option_outcome":
      loadRecord();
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

// ----- today's calendar: expiries and the events entered in Settings ---------------------------------
function paintCalendar(cal) {
  const host = $("calendar");
  if (!cal) { host.hidden = true; return; }
  const items = [];
  if (cal.expiries.length) {
    items.push(`<span class="cal-item expiry" title="options expiring today (holiday shifts aside)">${icon("clock")}`
      + `Expiry: ${esc(cal.expiries.join(", "))}</span>`);
  }
  for (const e of cal.events) {
    items.push(`<span class="cal-item event">${icon("calendar")}${e.time ? `${esc(e.time)} ` : ""}${esc(e.label)}</span>`);
  }
  for (const e of cal.upcoming.slice(0, 2)) {
    items.push(`<span class="cal-item">${icon("calendar")}${esc(e.date.slice(5))} ${esc(e.label)}</span>`);
  }
  const html = items.join("");
  if (host._h !== html) { host.innerHTML = html; host._h = html; }
  host.hidden = !items.length;
}

// ----- evidence: what the backtest measured, and where the forward test stands ---------------------
let evidence = null;
async function loadEvidence() {
  const res = await api("GET", "/api/evidence");
  if (!res.ok) return;
  evidence = res.body;
  setContext({ evidence });
  market.margin = evidence.margin_r ?? market.margin;
  $("fitnessText").textContent = minus(evidence.fitness_plain || evidence.fitness);  // the exact one is in Evidence
  $("fitnessBadge").textContent = evidence.badge;
  renderCards();
  renderAlerts();  // the plan checklists name their factors from the evidence's inventory
}

const pct = (x) => `${Math.round(x * 100)}%`;
const seCell = (se) => `±${se.toFixed(3)}`;
const table = (head, rows) => `<table class="ev-table"><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr>${rows}</table>`;

/** The evidence screen. Stock results are measurements; anything for an option, a future or a cash trade
 *  is an estimate (costs, fills and volatility are assumed), and every recommendation follows from them. */
function evidenceHtml(ev) {
  const g = ev.grades.map((r) => `<tr class="${r.grade === "A" ? "em" : ""}"><td>Grade ${r.grade}</td>`
    + `<td>${r.n.toLocaleString("en-IN")}</td><td>${fmtR(r.edge_r)}</td><td>${seCell(r.se)}</td></tr>`).join("");
  const samples = (ev.samples || []).map((r) => `<tr><td>${esc(r.label)}</td><td>${r.n.toLocaleString("en-IN")}</td>`
    + `<td>${fmtR(r.edge_r)}</td><td>${seCell(r.se)}</td></tr>`).join("");
  const name = (k) => (k === "cash" ? "Cash intraday" : "Futures");
  const sens = (ev.sensitivity || []).map((r) => `<tr><td>${name(r.instrument)}</td><td>${r.spread_bps} bp</td>`
    + `<td>${fmtR(r.mean_r)}</td><td>${seCell(r.se)}</td></tr>`).join("");
  const opt = ev.options.map((r) => `<tr><td>IV ${r.iv_pct}%</td><td>${r.spread_pct}% of premium</td>`
    + `<td>${fmtR(r.mean_r)}</td><td>${seCell(r.se)}</td></tr>`).join("");
  const noise = (ev.iv_noise || []).map((r) => `<tr><td>${r.sd_points} point${r.sd_points === 1 ? "" : "s"}</td>`
    + `<td>${fmtR(r.mean_r)}</td><td>${seCell(r.se)}</td><td>${r.sd_r.toFixed(2)}R</td></tr>`).join("");
  const oc = (ev.oc_options || []).map((r) => `<tr><td>${fmtR(r.mean_r)}</td><td>${pct(r.futility)}</td>`
    + `<td>${pct(r.success)}</td><td>${pct(r.inconclusive)}</td></tr>`).join("");
  const halves = ev.halves.map((h) => `<tr><td>${esc(h.period)}</td><td>${fmtR(h.edge_r)}</td></tr>`).join("");
  const cv = ev.card_vs_2r;
  const ex = ev.expiry_square_off;
  const pr = ev.protocol;
  return `<div class="ev"><p class="ev-lead">${esc(minus(ev.fitness))}</p>
    <h3>Before costs, by grade (measured on the stock)</h3>
    ${table(["Grade", "Alerts", "Mean R", "SE"], g)}
    <p>${esc(ev.source)}. Standard errors are clustered by trading day and by stock. Every figure is for the plan the
      app shows: a fixed ${ev.plan_rr}R target, the stop, or the time limit.</p>
    <h3>Grade A, sample by sample</h3>
    ${table(["Sample", "Alerts", "Mean R", "SE"], samples)}
    <p>The held-out stocks in the design year, the sample closest to today, made the least. None of these samples is
      a forward test: all of it is history that existed when the rules were fixed.</p>
    <h3>Grade A after costs, every alert at its own stop (estimates)</h3>
    ${table(["Instrument", "Spread", "Mean R", "SE"], sens)}
    <p>Charges by formula, the spread paid once a round trip, and for futures one tick a fill. Futures are judged on the
      stock's price: the assumption is that the future moves with the stock for the minutes a trade lasts. Nothing
      beyond the spread is modelled; a stop that fills through in a fast market costs more. The median grade-A stop is
      ${ev.median_stop_bps} bps: costs are a fixed number of bps, so they take more R the tighter the stop. Stops of
      25 bps and wider only reach break-even, and none clears it beyond the margin of error.</p>
    <h3>Grade A as an option trade: a sensitivity grid, not a measurement</h3>
    ${table(["Volatility", "Spread", "Mean R", "SE"], opt)}
    <p>The ATM option of the nearest monthly expiry, bought at the ask and sold at the bid along each trade's real price
      path. There are no historical intraday option quotes, so volatility and spread are assumed. With volatility changing at
      random between entry and exit (IV 25%, 1% spread):</p>
    ${table(["Volatility noise", "Mean R", "SE", "SD a trade"], noise)}
    <p>One point of implied volatility moves a grade-A option trade by about ${ev.vol_point_r.toFixed(2)}R (median), more
      than the whole edge: the option result is mostly a bet on volatility.${ex ? ` On expiry day ${ex.open} of
      ${ex.trades} grade-A trades were still open at the square-off, ${ex.in_the_money} of them in the money: the
      replay sold them before the close; held, a stock option settles by delivery.` : ""}</p>
    ${cv ? `<h3>The card's level vs the tested 2R</h3>
    <p>Exiting at the card's first structural level instead of 2R changed the result by ${fmtR(cv.diff_r)} ${seCell(cv.se)}
      over ${cv.n.toLocaleString("en-IN")} paired alerts: no measurable difference. The plan exits at 2R, as tested; the
      structural level is shown as context.</p>` : ""}
    <h3>Grade A by half-year</h3>${table(["Period", "Mean R"], halves)}
    ${profilesHtml(ev)}
    ${indexHtml(ev)}
    <h3>Forward test: the only truly forward check</h3>
    <p>Registered ${esc(pr.registered)} (amended ${esc(pr.amended || pr.registered)}), before any forward trade:
      grade-A trades in your instrument (${esc(ev.instrument)}), after real costs, judged at ${pr.looks.join(", ")}
      trades with errors clustered by day and stock. Option trades with no quote count against coverage: above
      ${pct(pr.max_missing ?? 0.25)} missing, the test cannot succeed and ends inconclusive. Stock R of every grade-A
      trade is reported alongside (intent to treat), and results by session hour and by implied volatility are
      descriptive only.</p>
    <p>If the option replay is right (−0.01R to −0.11R), the test most likely ends <b>inconclusive</b>: it reaches
      futility only 7-36% of the time and can almost never succeed. Simulated outcomes of the registered rules:</p>
    ${table(["True mean", "Futility", "Success", "Inconclusive"], oc)}
    <p>${ev.trades_to_confirm} trades would be needed to tell +0.12R from zero. Run it on paper: it can catch a clear
      loser, and it cannot prove a small edge.</p>
    <p><b>Now:</b> ${esc(pr.text)}</p></div>`;
}

// Risk profiles and the factors behind them (0.11.0): replayed on the two held-out years as the app runs them.
function profilesHtml(ev) {
  const choices = ev.profile_choices || [];
  if (!choices.length || !ev.profiles) return "";
  const basis = choices[0].basis;
  const now = ev.profile?.key;
  const rows = choices.map((p) => {
    const r = ev.profiles[p.key][basis];
    return `<tr class="${p.key === now ? "em" : ""}"><td>${esc(p.label)}${p.key === now ? " (yours)" : ""}</td>`
      + `<td>${r.per_day.toFixed(1)}</td><td>${fmtR(r.mean_r)} <span class="muted">${seCell(r.se)}</span></td>`
      + `<td>${pct(r.losing_share)}</td><td>${pct(r.full_stop_share)}</td>`
      + `<td>${fmtR(r.worst_day_r)}</td><td>${fmtR(r.max_drawdown_r)}</td></tr>`;
  }).join("");
  const rules = choices.map((p) => `<li><b>${esc(p.label)}.</b> ${esc(minus(p.blurb))}</li>`).join("");
  const asPlanned = ev.bold_as_planned?.[basis];
  const names = new Map((ev.factors || []).map((f) => [f.key, f.name]));
  const zCell = ([d, z]) => `${fmtR(d)} <span class="muted">z ${minus(z.toFixed(2))}</span>`;
  const tests = (ev.factor_tests || []).map((t) => `<tr><td>${esc(names.get(t.key) || t.key)}</td>`
    + `<td>${zCell(t.design)}</td><td>${zCell(t.earlier)}</td></tr>`).join("");
  return `<h3>Risk profiles: three ways to trade the same plans</h3><ul class="ev-list">${rules}</ul>
    ${table(["Profile", "A day", "After costs, a trade", "Lost money", "Whole stop lost", "Worst day", "Worst run"],
      rows)}
    <p>The two held-out years, ${basis === "cash" ? "cash intraday" : "futures"} costs${ev.instrument === "options"
      ? " (options have no price history to replay a profile on; futures shown)" : ""}, each profile's own exit and
      limits. None is told apart from zero or from the others: a profile changes how often you trade and how a bad
      day looks, not the edge. Careful is not a high win rate: more than half its trades still lose after costs, about
      as often as Tested's (a trade closed at its entry loses the costs). What its limits make smaller is the bad day.
      ${asPlanned ? `Bold as first planned also took plans whose costs exceed their edge: ${fmtR(asPlanned.mean_r)}
      a trade, worst day ${fmtR(asPlanned.worst_day_r)}. The app's Bold never takes those.` : ""}</p>
    ${tests ? `<h3>Every factor tested: the grade-A edge with it against without it, before costs</h3>
    ${table(["Factor", "Dec 2025 - Dec 2026", "The year before"], tests)}
    <p>A factor would join the grade only with |z| of ${ev.factor_z_select} or more in the design year (the bar after
      ${(ev.factor_tests || []).length} tries) and z of 1.645 or more the same way the year before. None did, so none is
      used; each plan
      still shows its value. News, the F&amp;O ban list, results, global cues and order flow are not measured at all:
      check them yourself.</p>` : ""}`;
}

// Indices and index options (0.9.1): every other alert kind, what option buyers paid, and the option levels.
function indexHtml(ev) {
  const nw = (text) => `<span class="nw">${text}</span>`;
  const bp = (m, se) => nw(`${m > 0 ? "+" : ""}${minus(m.toFixed(2))} <span class="muted">± ${se.toFixed(2)}</span>`);
  const alerts = (ev.alert_tests || []).map((r) => `<tr><td>${esc(r.what)}</td><td>${bp(r.design_bp, r.design_se)}</td>`
    + `<td>${bp(r.earlier_bp, r.earlier_se)}${r.earlier_sample === "NIFTY" ? "*" : ""}</td></tr>`).join("");
  const chain = ev.chain_tests || [];
  const v = ev.vix_test;
  if (!alerts && !chain.length) return "";
  const row = (label, cell) => `<tr><td>${label}</td>${chain.map((r) => `<td>${nw(cell(r))}</td>`).join("")}</tr>`;
  const levels = [
    row("Call wall broken the next session / any level that far", (r) => `${pct(r.call_wall[0])} / ${pct(r.call_wall[1])}`),
    row("Put wall broken / any level that far", (r) => `${pct(r.put_wall[0])} / ${pct(r.put_wall[1])}`),
    row("Expiry close from max pain / from the money the evening before",
      (r) => `${r.max_pain_pct.toFixed(2)}% / ${r.atm_pct.toFixed(2)}%`),
    row("Straddle from a close to expiry: payoff over price",
      (r) => `${r.straddle[0].toFixed(2)} <span class="muted">± ${r.straddle[1].toFixed(2)}</span>`),
  ].join("");
  return `<h3>Every other alert, tested: the next ${ev.alert_tests?.[0]?.horizon_min ?? 30} minutes its way</h3>
    ${table(["Alert", "Dec 2025 - Dec 2026, bp", "The year before, bp"], alerts)}
    <p>* the index alerts were tested on NIFTY the year before. Gross, before any cost; a cash round trip costs about
      5.5 bps and an option's spread and decay more. None of these is a signal: every sweep and change of character
      is <i>low</i>, breakouts on indices and heavyweights <i>medium</i>, and only grade-A plans reach the phone at
      the default level.</p>
    ${v ? `<h3>Index options: what buyers paid</h3>
    <p>Over two years NIFTY moved ${v.ratio.toFixed(2)} <span class="muted">± ${v.se.toFixed(2)}</span> of the daily move
      India VIX priced; a straddle at that price paid more than it cost on ${pct(v.won)} of days. Before any signal
      or charge, buying options started behind.</p>` : ""}
    ${chain.length ? `<h3>Option levels against what followed (NSE end-of-day files, two years)</h3>
    ${table(["Read at the close before", ...chain.map((r) => esc(r.symbol))], levels)}
    <p>The walls broke as often as any level the same distance away; expiry closes were no nearer max pain (or the
      pin) than the strike at the money the evening before; a NIFTY straddle held to expiry paid back less than its
      price on average, before charges. They describe positioning; they did not predict.</p>` : ""}`;
}

function openEvidence() {
  $("evBody").innerHTML = evidence ? evidenceHtml(evidence) : '<p class="empty">Loading…</p>';
  $("evidence").showModal();
  loadEvidence().then(() => { if (evidence) $("evBody").innerHTML = evidenceHtml(evidence); });
}

// ----- data health: can the numbers on screen be trusted right now ----------------------------------
let health = null;
async function loadHealth() {
  const res = await api("GET", "/api/health");
  if (!res.ok) return;
  health = res.body;
  const problems = [];
  if (health.error || health.feed_error) problems.push(["bad", "Feed error"]);
  if (health.stale?.length) problems.push(["warn", `${health.stale.length} stale`]);
  if (health.gaps_last_hour) problems.push(["warn", `${health.gaps_last_hour} gap${health.gaps_last_hour > 1 ? "s" : ""}`]);
  if (!health.practice && health.clock_skew_sec != null && Math.abs(health.clock_skew_sec) > 5) {
    problems.push(["warn", "Clock skew"]);
  }
  if (health.price_jumps?.length) problems.push(["warn", "Price jump"]);
  const [level, text] = problems.find((p) => p[0] === "bad") || problems[0] || ["ok", "Data OK"];
  const btn = $("healthBtn");
  btn.className = `status-chip health ${level}`;
  $("healthText").textContent = text;
  btn.title = problems.length ? problems.map((p) => p[1]).join(" · ") : "Feed, clock and prices look fine";
  setDataLine(level, dataLine(health, level === "ok" ? "Data OK" : text));
  if ($("health").open) $("hlBody").innerHTML = healthHtml(health);
}

/** The phone's data-quality summary, in parts (setDataLine joins them): always on screen, under the top bar. */
function dataLine(h, head) {
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const parts = [head, `${plural(h.gaps_last_30m || 0, "gap")} in 30 min`,
    `${plural(h.cuts_today || 0, "corporate-action cut")} today`];
  if (h.large_gaps?.length) parts.push(`${plural(h.large_gaps.length, "large gap")} to check`);
  if (h.stale?.length) parts.push(`${h.stale.length} stale`);
  return parts;
}

function healthHtml(h) {
  const skew = h.practice ? "simulated (practice data runs on its own clock)"
    : h.clock_skew_sec == null ? "no ticks yet" : `${h.clock_skew_sec >= 0 ? "+" : ""}${h.clock_skew_sec}s vs this device`;
  const rows = [
    ["Feed", `${esc(h.feed)}${h.practice ? " (practice data)" : ""} · ${esc(h.status)}`],
    ["Problem", esc(h.error || h.feed_error || "none")],
    ["Exchange clock", skew],
    ["Stale prices", h.stale?.length ? esc(h.stale.join(", ")) : "none"],
    ["Gaps, last hour", h.gaps_last_hour ? h.gaps.map((g) => `${esc(g.symbol)} ${g.minutes} min`).join(", ") : "none"],
    ["Gaps, last 30 min", String(h.gaps_last_30m ?? 0)],
    ["Corporate actions", h.price_jumps?.length ? h.price_jumps.map(esc).join("<br>") : "none found in the warm-up"],
    ["Large gaps (not cut)", h.large_gaps?.length ? h.large_gaps.map(esc).join("<br>") : "none"],
    ["History cache", h.history_cache ? `${h.history_cache.hits} days from disk, ${h.history_cache.misses} fetched` : "off"],
    ["Option watch", h.option_watch ? `${h.option_watch.priced} plans priced${h.option_watch.practice ? " (practice)" : ""}` : "off"],
    ["Open plans", String(h.open_plans)],
    ["Alert channels", esc((h.channels || []).join(", "))],
    ["Journal", h.journal ? `on · schema ${h.schema}` : "off"],
    ["Config", `${esc(h.config_hash || "—")} · weights ${esc(h.weights_version || "—")}`],
  ];
  return `<dl class="hl">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>`;
}

function openHealth() {
  $("hlBody").innerHTML = health ? healthHtml(health) : '<p class="empty">Loading…</p>';
  $("health").showModal();
  loadHealth();
}

// ----- controls ----------------------------------------------------------------------------------
function wireControls() {
  $("tabs").addEventListener("click", (e) => { const v = e.target.closest("button")?.dataset.view; if (v) showView(v); });
  $("chartBack").addEventListener("click", () => showView("market"));
  $("leftSeg").addEventListener("click", (e) => { const v = e.target.closest("[data-left]")?.dataset.left; if (v) showLeft(v); });
  PHONE.addEventListener("change", paintTabs);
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
  $("alerts").addEventListener("toggle", (e) => {  // toggle does not bubble: caught on the way down
    const key = e.target.dataset?.check;
    if (key) { if (e.target.open) state.openChecks.add(key); else state.openChecks.delete(key); }
  }, true);
  $("alerts").addEventListener("click", (e) => {
    if (e.target.closest(".a-check")) return;  // the checklist opens in place; it does not select the stock
    const seen = e.target.closest("[data-seen]")?.dataset.seen;
    if (seen) { state.seen.add(seen); saveSeen(); renderAlerts(); return; }
    const sn = e.target.closest("[data-snooze]");
    if (sn) { snooze(sn.dataset.snooze, sn.dataset.min === "today" ? minutesToClose() : Number(sn.dataset.min)); return; }
    const key = e.target.closest("[data-key]")?.dataset.key;
    const alert = key ? state.alerts.find((a) => alertKey(a) === key) : null;
    // The card re-plans from the price now; it also shows this alert's own plan, the one the record scores.
    setContext({ fromAlert: alert?.plain ? { symbol: alert.symbol, time: alert.time, plain: alert.plain } : null });
    select(e.target.closest("[data-symbol]")?.dataset.symbol, true);
  });
  $("alertSeg").addEventListener("click", (e) => {
    const b = e.target.closest("[data-filter]");
    if (!b) return;
    state.filter = b.dataset.filter;
    $("alertSeg").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    renderAlerts();
  });
  wireSheet();
  $("fitnessMore").addEventListener("click", openEvidence);
  $("evidenceBtn").addEventListener("click", openEvidence);
  $("evClose").addEventListener("click", () => $("evidence").close());
  $("healthBtn").addEventListener("click", openHealth);
  $("dataLine").addEventListener("click", openHealth);
  $("hlClose").addEventListener("click", () => $("health").close());
}

async function init() {
  document.body.classList.add("warming");
  wireChrome();  // the phone's bar first: the tab's name and the breadth's place do not wait for the engine
  let res = await api("GET", "/api/meta");
  while (!res.ok) {  // the engine may still be starting (app launch)
    $("feedBadge").textContent = "STARTING…";
    await new Promise((r) => setTimeout(r, 500));
    res = await api("GET", "/api/meta");
  }
  state.tf = res.body.timeframes[0];
  applyMeta(res.body);
  wireControls();
  wireSettings();
  wireGuide();  // opens itself the first time the app runs
  document.body.classList.toggle("native", isNative);
  renderAlerts();
  paintRecord();
  loadEvidence();
  loadHealth();
  setInterval(loadHealth, HEALTH_POLL_MS);
  subscribe(handle, setConnection);
}

init();
