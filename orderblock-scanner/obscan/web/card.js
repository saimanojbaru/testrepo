// The decision card: one stock's plan in the order a trader reads it.
// Price and side, the action sentence, what today's calendar and breadth say, what the plan is worth
// after costs (an estimate, per instrument), the price ladder, the plan's numbers, the option it maps to,
// and the checklist behind the grade.
// An index gets a context card instead: what is moving it (points by sector and stock, breadth),
// direction, support and resistance, its option levels (open interest, walls, the straddle), and why
// there is no plan. Nothing on an index card is a trade: no price to act at, no exit, no size (F-76).
// The layout is built once per stock/state; live numbers are patched in place every second,
// so buttons never disappear under a finger and nothing re-animates.
import { STATE_TEXT, arrow, esc, fmtPct, fmtPx, fmtR, rSign, rTone } from "./market.js";
import { gradeSheetNow, openGrades } from "./guide.js";
import { chainHtml } from "./flow.js";
import { sparkPath, sparkZero, tweenNumber } from "./fx.js";
import { api, errorText } from "./transport.js";

const OPT_NOTE = "Estimates: Black-Scholes at today's implied volatility, charges at FY2025-26 rates; quotes are "
  + "read when you tap, not streamed. Costs in R = spread and charges as a share of what you would lose at the stop.";
const DRIVERS_NOTE = "Points are first-order estimates on fitted index weights, everything else unchanged: they "
  + "explain the move so far, not the next one. On 13 months of data, broad moves continued a little more than "
  + "narrow ones, but not reliably enough to trade on.";
const INSTRUMENTS = { options: "Options", futures: "Futures", cash: "Cash intraday" };
const BREADTH_LEAN = 0.6;  // a side is "most of the market" from 60% of the watched stocks

const optState = new Map(); // symbol -> { data, error, loading }: a stock's plan in option terms
const lvState = new Map();  // index -> { data, error, loading }: its option levels
const ctx = { watched: new Set(), breadth: null, instrument: "options", evidence: null, fromAlert: null };
let drvWin = "day"; // the index card's drivers window: "day" (vs previous close) or "15m"

export function setWatched(symbols) { ctx.watched = new Set(symbols); }
export function setContext({ breadth, instrument, evidence, fromAlert }) {
  if (fromAlert !== undefined) ctx.fromAlert = fromAlert;  // the alert the card was opened from, if any
  if (breadth !== undefined) ctx.breadth = breadth;
  if (instrument !== undefined) ctx.instrument = instrument;
  if (evidence !== undefined) ctx.evidence = evidence;
}

const icon = (name) => `<svg class="ico"><use href="#i-${name}"/></svg>`;
const fmtPts = (p) => (p == null ? "—" : `${p >= 0 ? "+" : "−"}${Math.abs(p).toFixed(1)}`);
const rupees = (v) => {
  if (v == null) return "—";
  const n = Number(v);
  return `${n < 0 ? "−" : ""}₹${Math.abs(n).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
};
const grade = (g) => (ctx.evidence?.grades || []).find((r) => r.grade === g);
const GRADE_WORD = { A: "top", B: "middle", C: "lowest" };

export function renderCard(host, t, count) {
  host._t = t;
  host._count = count;
  if (!host._bound) {
    host._bound = true;
    host.addEventListener("click", (e) => {
      const win = e.target.closest("[data-win]")?.dataset.win;
      if (win && win !== drvWin) {
        drvWin = win;
        if (host._t) fill(host, host._t, host._count);
      }
      const sym = e.target.closest("[data-sym]")?.dataset.sym;
      if (sym) host.dispatchEvent(new CustomEvent("pick", { bubbles: true, detail: sym }));
      const opt = e.target.closest("[data-opt]")?.dataset.opt;
      if (opt) loadOption(host, opt);
      const lv = e.target.closest("[data-lv]")?.dataset.lv;
      if (lv) loadLevels(host, lv);
      if (e.target.closest("[data-grades]")) {
        e.preventDefault();  // the page-wide handler would open the sheet without this setup's checks
        openGrades(host._t?.setup);
      }
    });
  }
  if (!t) {
    host._key = null;
    host.innerHTML = '<div class="empty">Tap a stock to see its plan.</div>';
    return;
  }
  const s = t.setup;
  const key = [t.symbol, s.bias, s.state, s.grade, s.zone?.id, s.support?.id, s.resistance?.id, s.targets.length, !!t.drivers,
    !!t.flip, !!t.impact?.length, !!t.costs?.rows, s.checks.map((c) => c.ok).join(), s.reasons.join()].join("|");
  if (host._key !== key) {
    const animate = host._symbol !== t.symbol;
    host.innerHTML = s.state === "index" ? indexShell(t, animate) : shell(t, animate);
    host._key = key;
    host._symbol = t.symbol;
  }
  fill(host, t, count);
}

function head(t, sub) {
  return `
      <div class="c-head">
        <div class="c-title"><b class="c-name">${esc(t.name)}</b><small>${esc(sub)}</small></div>
        <button class="icon-btn c-close" type="button" data-close aria-label="close">${icon("x")}</button>
      </div>
      <div class="c-price"><span class="big" data-k="price"></span><span class="chg num" data-k="chg"></span>
        <small data-k="move"></small></div>`;
}

function shell(t, animate) {
  const s = t.setup;
  const side = s.bias === "neutral" ? "No side" : s.bias === "bull" ? "Bullish" : "Bearish";
  const hasPlan = s.entry != null && s.stop != null;
  return `
    <div class="card ${s.bias}${animate ? " enter" : ""}">
      ${head(t, t.sector)}
      <div class="c-tags"><span class="tag ${s.bias}">${arrow(s.bias)}&nbsp;${side}</span>
        ${GRADE_WORD[s.grade] ? `<button class="grade-chip" type="button" data-grades
          aria-label="grade ${s.grade}, ${GRADE_WORD[s.grade]} of three: what the grades mean"><span class="grade g${s.grade}">${s.grade}</span>
          Grade ${s.grade} · ${GRADE_WORD[s.grade]} of 3</button>` : ""}
        <span class="tag s-${s.state}">${esc(STATE_TEXT[s.state] || "")}</span></div>
      <div class="c-meta" data-k="meta"></div>
      ${hasPlan ? '<p class="c-plain" data-k="plain"></p>' : ""}
      <div class="c-from" data-k="from"></div>
      <p class="c-action" data-k="action"></p>
      <div class="notices" data-k="notices"></div>
      ${hasPlan ? '<div data-k="xp"></div>' : ""}
      ${hasPlan ? `<div class="section"><div class="section-head"><span class="c-sub">Plan</span></div>
        <div class="ladder" data-k="ladder"></div>
        <div class="kv">${kv("Entry", "entry")}${kv("Stop", "stop", "down")}${kv("Target · 2R, as tested", "tgt", "up")}
          ${kv("Next level", "lvl")}${kv("Stop distance", "risk")}</div></div>` : ""}
      <div class="section"><div class="section-head"><span class="c-sub">Context</span></div>
        <div class="kv">${kv("VWAP", "vwap")}${kv("Day range", "range")}${kv("Zone", "zone")}${kv("Option side", "opt")}
          ${hasPlan && t.impact?.length ? `<div class="wide"><small>Index points at target / stop (est., others unchanged)</small>
            <b class="num" data-k="impact"></b></div>` : ""}</div></div>
      ${hasPlan ? optionsShell(t) : ""}
      ${checks(s)}
      <div class="c-why">${s.reasons.map((r) => `<span>${esc(r)}</span>`).join("")}</div>
      <div class="c-spark"><small>Today from the open</small><svg viewBox="0 0 100 40" preserveAspectRatio="none">
        <line x1="0" x2="100" class="zero"/><path/></svg></div>
      <button class="c-chart" type="button" data-chart="${esc(t.symbol)}">Open chart with plan</button>
    </div>`;
}

function indexShell(t, animate) {
  const s = t.setup;
  const dir = s.bias === "bull" ? "Up" : s.bias === "bear" ? "Down" : "Mixed";
  return `
    <div class="card ${s.bias}${animate ? " enter" : ""}">
      ${head(t, t.full_name || "index")}
      <div class="c-tags"><span class="tag ${s.bias}">${arrow(s.bias)}&nbsp;${dir}</span>
        <span class="tag">Context only</span></div>
      <p class="c-action" data-k="action"></p>
      <div class="notices" data-k="notices"></div>
      ${t.drivers ? driversShell(t) : ""}
      <div class="section"><div class="section-head"><span class="c-sub">Levels</span></div>
        <div class="ladder" data-k="ladder"></div>
        <div class="kv">${kv("Support", "sup", "up")}${kv("Resistance", "res", "down")}
          ${kv("Day range", "range")}${kv("Prev close", "pc")}${kv("Structure", "struct")}${kv("Last event", "event")}
          ${t.moves_with?.length ? '<div class="wide"><small>Moves with (15-min correlation)</small><b class="num" data-k="mw"></b></div>' : ""}
        </div></div>
      ${t.flip ? flipShell() : ""}
      ${levelsShell(t)}
      <div class="section"><span class="c-sub">Why no grade or trade plan</span>
        <small class="note">${esc(s.note || "")}</small></div>
      <div class="c-why">${s.reasons.map((r) => `<span>${esc(r)}</span>`).join("")}</div>
      <div class="c-spark"><small>Today from the open</small><svg viewBox="0 0 100 40" preserveAspectRatio="none">
        <line x1="0" x2="100" class="zero"/><path/></svg></div>
      <button class="c-chart" type="button" data-chart="${esc(t.symbol)}">Open chart</button>
    </div>`;
}

const kv = (label, k, cls = "") => `<div><small>${label}</small><b class="num ${cls}" data-k="${k}"></b></div>`;

// ----- notices: what today's calendar, breadth and the option market say about this card ---------------
function noticesHtml(t) {
  const out = [];
  const s = t.setup;
  for (const e of t.events || []) {
    out.push(["warn", "calendar", `Event today: <b>${esc(e)}</b>. The backtest never saw events; expect wider moves.`]);
  }
  if (t.expiry_today) {
    out.push(["warn", "clock", s.state === "index"
      ? `${esc(t.name)} options expire today: premiums swing on gamma, and prices can pin near big strikes.`
      : "Stock options expire today: premiums swing on gamma, and prices can pin near big strikes. "
        + "Held to the close, a stock option settles by delivery of the shares: close it before 15:25."]);
  }
  if (t.opt?.liquidity === "thin") {
    out.push(["warn", "alert", `The option for this plan is thin (${esc(t.opt.liquidity_why)}): costs and slippage run high.`]);
  }
  for (const flag of t.liquidity?.flags || []) {
    out.push(["info", "alert", `Liquidity: ${esc(flag)}. Information only: the backtest did not test it.`]);
  }
  const b = ctx.breadth;
  if (b && b.n && s.state !== "index" && (s.bias === "bull" || s.bias === "bear")) {
    const share = (s.bias === "bull" ? b.down : b.up) / b.n;
    const lean = share >= BREADTH_LEAN ? ` This ${s.bias === "bull" ? "long" : "short"} goes against most of the market.` : "";
    out.push(["info", "pulse", `Breadth ${b.up} up, ${b.down} down.${lean} Context only: the grade does not use it.`]);
  }
  return out.map(([cls, ic, text]) => `<div class="notice ${cls}">${icon(ic)}<span>${text}</span></div>`).join("");
}

// ----- what the plan is worth after costs, per instrument (estimates) ----------------------------------
function expectancyHtml(t) {
  const c = t.costs;
  const s = t.setup;
  if (!c || c.edge_r == null || !c.rows) {
    return `<div class="xp"><div class="xp-head"><span class="c-sub">After costs</span>
      <span class="xp-badge na">No measured edge</span></div>
      <div class="xp-foot"><small class="note">Grade ${esc(s.grade)} has no measured edge to set against costs.</small></div></div>`;
  }
  const mine = ctx.instrument;
  const rows = ["options", "futures", "cash"].map((k) => {
    const r = c.rows[k];
    const who = k === "options" ? (r?.contract ? `<small>${esc(r.contract)} · ${esc(r.basis)}</small>`
      : "<small>not priced yet: tap Price it</small>") : `<small>${esc(r?.basis || "")}</small>`;
    const cls = k === mine ? " mine" : "";
    return `<div class="who${cls}">${INSTRUMENTS[k]}${k === mine ? " · yours" : ""}${who}</div>`
      + `<div class="r${cls}">${r ? `${r.cost_r.toFixed(2)}R` : "—"}</div>`
      + `<div class="r${cls} ${r ? rTone(r.net_r) : ""}">${r ? fmtR(r.net_r) : "—"}</div>`;
  }).join("");
  const own = c.rows[mine];
  const badge = !own ? `<span class="xp-badge na">${INSTRUMENTS[mine]} not priced</span>`
    : rSign(own.net_r) < 0 ? `<span class="xp-badge neg">${icon("alert")}Negative after costs (est.)</span>`
      : own.net_r <= (ctx.evidence?.margin_r ?? 0.03)
        ? `<span class="xp-badge na">No clear edge after costs (est.)</span>`
        : `<span class="xp-badge pos">${icon("alert")}Covers costs here (est., unproven)</span>`;
  const g = grade(s.grade);
  const se = g ? ` ±${g.se.toFixed(2)}` : "";
  const vol = t.opt?.vol_point_r ?? ctx.evidence?.vol_point_r;
  const volText = vol ? ` One point of implied volatility moves the option result by about ${vol.toFixed(2)}R.` : "";
  return `<div class="xp"><div class="xp-head"><span class="c-sub">After costs</span>${badge}</div>
    <div class="xp-table"><div class="h">Instrument</div><div class="h r">Costs</div><div class="h r">Expected</div>${rows}</div>
    <div class="xp-foot"><small class="note">Expected = grade ${esc(s.grade)}'s measured edge
      (${fmtR(c.edge_r)}${se} a trade, before costs) less this plan's costs at a ${c.stop_bps} bps stop.
      Estimates, not a forecast.${volText}</small></div></div>`;
}

// ----- index drivers -------------------------------------------------------------------------------
function driversShell(t) {
  return `
      <div class="drv">
        <div class="drv-head"><span class="c-sub">What's moving ${esc(t.name)}</span>
          <div class="seg drv-win" data-k="drv-win"></div></div>
        <div class="drv-breadth"><div class="wbar" data-k="drv-bar"></div><small data-k="drv-b"></small></div>
        <div class="drv-sec" data-k="drv-sec"></div>
        <div class="drv-cols">
          <div><small class="drv-lab">Adding</small><ul data-k="drv-add"></ul></div>
          <div><small class="drv-lab">Dragging</small><ul data-k="drv-drag"></ul></div>
        </div>
        <small class="note" data-k="drv-foot"></small>
      </div>`;
}

function fillDrivers(set, t) {
  const all = t.drivers;
  if (!all) return;
  const d = all[drvWin] || all.day;
  set("drv-win", ["day", "15m"].map((w) => `<button type="button" data-win="${w}" class="${w === drvWin ? "on" : ""}">`
    + `${w === "day" ? "Today" : "15 min"}</button>`).join(""));
  const upW = Math.round(d.up_weight * 100);
  set("drv-bar", `<i class="up" style="width:${upW}%"></i><i class="down" style="width:${100 - upW}%"></i>`);
  set("drv-b", `${d.up} up · ${d.down} down · <b>${upW}%</b> of the weight rising`);
  const top = Math.max(1e-9, ...d.sectors.map((r) => Math.abs(r.points)));
  set("drv-sec", d.sectors.map((r) => {
    const w = (Math.abs(r.points) / top * 50).toFixed(1);
    const pos = r.points >= 0;
    return `<div class="sec-row"><span>${esc(r.sector)}</span><div class="dbar"><i class="${pos ? "up" : "down"}"
      style="${pos ? "left:50%" : `left:${(50 - w).toFixed(1)}%`};width:${w}%"></i></div>
      <b class="${pos ? "up" : "down"}">${fmtPts(r.points)}</b></div>`;
  }).join("") || '<small class="note">Waiting for member prices.</small>');
  const row = (r) => `<li ${r.watched ? `data-sym="${esc(r.symbol)}"` : ""} class="${r.watched ? "tap" : ""}">
    <b>${esc(r.symbol)}</b><small>${fmtPct(r.pct)} · ${(r.weight * 100).toFixed(1)}%</small>
    <span class="${r.points >= 0 ? "up" : "down"}">${fmtPts(r.points)}</span></li>`;
  set("drv-add", d.adding.map(row).join("") || "<li class=\"none\">—</li>");
  set("drv-drag", d.dragging.map(row).join("") || "<li class=\"none\">—</li>");
  const explain = d.actual != null ? `Members explain ${fmtPts(d.points)} of ${fmtPts(d.actual)} pts`
    : `Members add up to ${fmtPts(d.points)} pts`;
  const cover = d.coverage < 0.9 ? ` · prices for ${Math.round(d.coverage * 100)}% of the weight so far` : "";
  const push = d.points < 0 ? "pulling it down" : "lifting it";
  set("drv-foot", `${explain} · the top 3 carry ${Math.round(d.concentration * 100)}% of the points ${push}${cover}. `
    + `Weights fitted to ${esc(all.fitted)} (R² ${all.r2.toFixed(3)}). ${DRIVERS_NOTE}`);
}

// ----- index reverse map: what it would take from each heavyweight -----------------------------------
function flipShell() {
  return `<div class="section flip"><span class="c-sub">What it takes</span><small class="note" data-k="flip-head"></small>
    <ul data-k="flip"></ul></div>`;
}

function fillFlip(set, t) {
  const f = t.flip;
  if (!f) return;
  set("flip-head", `To move ${esc(t.name)} by ${f.points} pts, one member alone would need to move about `
    + "(estimated weights, everything else unchanged):");
  set("flip", f.members.map((m) => {
    const z = m.zone;
    const tag = z ? `<span class="zone-tag ${z.role}">${z.state === "in_zone" ? "in" : "near"} ${z.tf}m `
      + `${z.role === "support" ? "demand: can hold it up" : "supply: can cap it"}</span>` : "";
    const tap = ctx.watched.has(m.symbol);
    return `<li ${tap ? `data-sym="${esc(m.symbol)}" class="tap"` : ""}><b>${esc(m.symbol)}</b>`
      + `<span class="num">±${m.pct.toFixed(1)}%</span><small>${(m.share * 100).toFixed(0)}% of index</small>${tag}</li>`;
  }).join(""));
}

// ----- a stock's plan in option terms ---------------------------------------------------------------------
function optionsShell(t) {
  return `<div class="section opt"><div class="section-head"><span class="c-sub">In option terms</span>
    <button type="button" data-opt="${esc(t.symbol)}">Price it</button></div>
    <div data-k="opt-body"></div></div>`;
}

async function loadOption(host, symbol) {
  const st = { ...(optState.get(symbol) || {}), loading: true, error: null };
  optState.set(symbol, st);
  if (host._t) fill(host, host._t, host._count);
  const res = await api("GET", `/api/option/${encodeURIComponent(symbol)}`);
  optState.set(symbol, { ...st, loading: false, data: res.ok ? res.body : null, error: res.ok ? null : errorText(res) });
  if (host._t) fill(host, host._t, host._count);
}

// ----- an index's option levels: read, not traded --------------------------------------------------------
function levelsShell(t) {
  return `<div class="section opt"><div class="section-head"><span class="c-sub">Option levels</span>
    <button type="button" data-lv="${esc(t.symbol)}">Read levels</button></div>
    <div class="ch-tags"><span class="tag">Levels, not a plan</span><span class="tag">Not a tested signal on indices</span></div>
    <div data-k="lv-body"></div></div>`;
}

async function loadLevels(host, symbol) {
  const st = { ...(lvState.get(symbol) || {}), loading: true, error: null };
  lvState.set(symbol, st);
  if (host._t) fill(host, host._t, host._count);
  const res = await api("GET", `/api/flow/chain/${encodeURIComponent(symbol)}`);
  lvState.set(symbol, { ...st, loading: false, data: res.ok ? res.body : null, error: res.ok ? null : errorText(res) });
  if (host._t) fill(host, host._t, host._count);
}

function fillLevels(set, t) {
  const st = lvState.get(t.symbol) || {};
  if (st.loading && !st.data) { set("lv-body", '<small class="note">Reading quotes…</small>'); return; }
  if (st.error) { set("lv-body", `<small class="note down">${esc(st.error)}</small>`); return; }
  if (!st.data) {
    set("lv-body", '<small class="note">Read levels shows the nearest expiry around the money: open interest and its '
      + "change, the call and put walls, max pain, what the straddle charges for a move, and which strikes are thin. "
      + "The Flow tab keeps them fresh.</small>");
    return;
  }
  set("lv-body", chainHtml(st.data));
}

function optRow(c, plan) {
  const ev = c.ev_r != null ? `<div class="wide opt-ev ${c.ev_r < 0 ? "neg" : "pos"}">Measured edge `
    + `${fmtR(plan.edge_r)} − costs ${c.cost_r.toFixed(2)}R = ${fmtR(c.ev_r)} a trade (estimate)</div>` : "";
  const priced = c.risk_lot != null ? `
    <div><small>Risk per lot</small>${rupees(c.risk_lot)}</div>
    <div><small>Costs per lot</small>${rupees(c.costs_lot)} (${c.cost_r.toFixed(2)}R)</div>
    <div><small>Reward : risk net</small>${c.rr_after_costs != null ? c.rr_after_costs.toFixed(2) : "no target"}</div>
    <div><small>Delta · IV</small>${c.delta.toFixed(2)} · ${c.iv.toFixed(0)}%</div>
    <div><small>Decay per day</small>${rupees(c.theta_day)}/lot</div>
    <div><small>Lots for your risk</small>${c.lots != null ? c.lots : "set in Settings"}</div>
    ${c.vol_point_r != null ? `<div class="wide"><small>Volatility</small>1 point of IV moves this trade by
      ${c.vol_point_r.toFixed(2)}R</div>` : ""}` : "";
  const thin = c.liquidity === "thin" ? `<div class="wide down">Thin: ${esc(c.liquidity_why)}</div>` : "";
  return `<div class="opt-row num"><div class="wide"><b>${esc(c.label)}</b> · ${esc(c.expiry)}`
    + `${c.expiry_today ? ' · <b class="down">EXPIRY TODAY</b>' : ""} · lot ${c.lot}</div>
    <div><small>Mid</small>${fmtPx(c.mid)}</div>
    <div><small>Spread</small>${c.spread != null ? `${fmtPx(c.spread)}${c.spread_pct != null ? ` (${c.spread_pct.toFixed(1)}%)` : ""}` : "no bid/ask"}</div>
    <div><small>Open interest</small>${c.oi ? Number(c.oi).toLocaleString("en-IN") : "—"}</div>
    ${priced}${ev}${thin}${c.note ? `<div class="wide note">${esc(c.note)}</div>` : ""}</div>`;
}

function fillOption(set, t) {
  if (t.setup.state === "index") { fillLevels(set, t); return; }
  const st = optState.get(t.symbol) || {};
  if (st.loading) { set("opt-body", '<small class="note">Reading quotes…</small>'); return; }
  if (st.error) { set("opt-body", `<small class="note down">${esc(st.error)}</small>`); return; }
  const plan = st.data;
  if (!plan) {
    set("opt-body", '<small class="note">Price it shows the nearest expiry\'s ATM and neighbouring contracts: '
      + "spread, risk per lot, and what costs and volatility do to this plan.</small>");
    return;
  }
  const lv = plan.levels;
  const pin = plan.pin ? ` Expiry-day pin: ${fmtPx(plan.pin.strike)} holds ${Math.round(plan.pin.oi_share * 100)}% of the `
    + `nearby open interest, ${plan.pin.distance_pct.toFixed(2)}% away.` : "";
  const lead = `${plan.practice ? "<b>Practice prices.</b> " : ""}Priced for ${esc(lv.source)}: entry ${fmtPx(lv.entry)}, `
    + `stop ${fmtPx(lv.stop)}, target ${lv.target != null ? fmtPx(lv.target) : "none"}.${pin}`;
  set("opt-body", `<small class="note">${lead}</small>${plan.contracts.map((c) => optRow(c, plan)).join("")}`
    + `<small class="note">${OPT_NOTE}</small>`);
}

function metaText(t, count) {
  const parts = [];
  if (t.rank) parts.push(`#${t.rank} of ${count} by strength`);
  const rows = t.in_index || [];
  if (rows.length) {
    parts.push(`weight in ${rows.slice(0, 3).map((r) => `${esc(r.index)} ${(r.weight * 100).toFixed(1)}%`).join(", ")}`);
    const first = rows[0];
    if (first.points) {
      parts.push(`<span class="${first.points >= 0 ? "up" : "down"}">${fmtPts(first.points)} pts</span> to ${esc(first.index)} today`);
    }
  }
  return parts.join(" · ");
}

// The grade in words: its rule, what it made before costs (from the guide's Grades sheet, which quotes the
// evidence) and what it is not. Until the guide has loaded, the measured numbers alone.
function gradeNote(s) {
  const sheet = gradeSheetNow();
  const row = sheet?.grades.find((g) => g.grade === s.grade);
  const why = s.grade_why ? `<b>${esc(s.grade_why)}</b> ` : "";
  if (row) return `${why}${esc(`${row.before} ${sheet.short}`)}`;
  const ev = grade(s.grade);
  return ev ? why + esc(`Grade ${s.grade} made ${fmtR(ev.edge_r)} a trade before costs on past data (${ev.n
    .toLocaleString("en-IN")} trades). A ranking, not a buy signal.`) : why;
}

function checks(s) {
  if (!s.checks.length) return "";
  const names = Object.fromEntries((gradeSheetNow()?.checks || []).map((c) => [c.key, c.name]));
  const rows = s.checks.map((c) => {
    const mark = c.ok === null ? "" : icon(c.ok ? "check" : "x");
    const name = names[c.key] ? `<b>${esc(names[c.key])}</b> <small>${esc(c.label)}</small>` : esc(c.label);
    return `<li class="${c.ok === null ? "na" : c.ok ? "ok" : "no"}"><i>${mark}</i><span>${name}</span></li>`;
  }).join("");
  return `<div class="section c-checks"><span class="c-sub">Why grade ${esc(s.grade)}</span><ul>${rows}</ul>
    <small class="note" data-k="gnote"></small>
    <button class="g-open" type="button" data-grades>What A, B and C mean</button></div>`;
}

/** Opened from an alert: that alert's own plan, the one the record scores, above the card's plan from the price now. */
function fromAlertHtml(t) {
  const a = ctx.fromAlert;
  if (!a || a.symbol !== t.symbol) return "";
  return `<b>The alert at ${esc(a.time)} planned:</b> ${esc(a.plain)}
    <small>The Practice record scores that plan. The lines below plan again from the price now.</small>`;
}

function fill(host, t, count) {
  const s = t.setup;
  const set = (k, html) => { const el = host.querySelector(`[data-k="${k}"]`); if (el && el._h !== html) { el.innerHTML = html; el._h = html; } };
  const priceEl = host.querySelector('[data-k="price"]');
  if (priceEl) tweenNumber(priceEl, t.price, fmtPx);
  set("chg", fmtPct(t.chg));
  host.querySelector('[data-k="chg"]')?.setAttribute("class", `chg num ${t.chg >= 0 ? "up" : "down"}`);
  set("move", t.move == null ? "" : `${fmtPct(t.move)} from the open`);
  set("meta", metaText(t, count));
  set("action", esc(s.action));
  set("plain", s.plain ? esc(s.plain) : "");
  set("from", fromAlertHtml(t));
  set("notices", noticesHtml(t));
  set("xp", expectancyHtml(t));
  set("gnote", gradeNote(s));
  set("entry", fmtPx(s.entry));
  set("stop", fmtPx(s.stop));
  set("tgt", fmtPx(s.target));
  set("lvl", s.targets.length && s.rr ? `${fmtPx(s.targets[0])} <small>${s.rr.toFixed(1)}R away</small>` : "—");
  set("risk", riskText(s, t));
  const vwapWord = t.above_vwap == null ? "" : t.above_vwap ? "above" : "below";
  set("vwap", `${fmtPx(t.vwap)} <small>${vwapWord}</small>`);
  set("range", `${fmtPx(t.low)} – ${fmtPx(t.high)}`);
  set("zone", s.zone ? `${s.zone.tf}m · score ${s.zone.score} · ${esc(s.zone.state)}` : "—");
  set("opt", s.bias === "neutral" ? "wait" : s.bias === "bull" ? "calls (CE)" : "puts (PE)");
  set("impact", (t.impact || []).slice(0, 2).map((r) => `${esc(r.index)} <span class="up">${fmtPts(r.at_target)}</span> / `
    + `<span class="down">${fmtPts(r.at_stop)}</span>`).join(" · "));
  fillOption(set, t);
  if (s.state === "index") {
    set("sup", zoneText(s.support, t.price));
    set("res", zoneText(s.resistance, t.price));
    set("pc", fmtPx(t.prev_close));
    set("struct", Object.entries(t.trends).map(([tf, v]) => `${tf}m ${esc(v)}`).join(" · "));
    set("event", t.sweep ? `sweep ${esc(t.sweep.source)}` : t.brk
      ? `${esc(t.brk.kind)} ${t.brk.direction === "bull" ? "up" : "down"}` : "—");
    set("ladder", indexLadder(t));
    set("mw", (t.moves_with || []).map((m) => `${esc(m.index)} <small>${m.corr.toFixed(2)}</small>`).join(" · "));
    fillDrivers(set, t);
    fillFlip(set, t);
  } else {
    set("ladder", ladder(t));
  }
  paintSpark(host, t);
}

function zoneText(z, price) {
  if (!z) return "—";
  const inside = price != null && z.bottom <= price && price <= z.top;
  const away = price ? Math.min(Math.abs(price - z.top), Math.abs(price - z.bottom)) / price * 100 : null;
  const where = inside ? "inside" : away == null ? "" : `${away.toFixed(2)}% away`;
  return `${fmtPx(z.bottom)} – ${fmtPx(z.top)} <small>${z.tf}m · ${where}</small>`;
}

function riskText(s, t) {
  if (s.entry == null || s.stop == null || !t.price) return "—";
  const bps = t.costs?.stop_bps ?? Math.abs(s.entry - s.stop) / s.entry * 1e4;
  return `${(Math.abs(s.entry - s.stop) / t.price * 100).toFixed(2)}% <small>${Math.round(bps)} bps</small>`;
}

/** A vertical price ladder: where price sits between stop, zone, entry, the 2R target and the next level. */
function ladder(t) {
  const s = t.setup;
  if (s.entry == null || s.stop == null || t.price == null) return "";
  const marks = [
    { p: s.stop, label: "stop", cls: "stop" },
    { p: s.entry, label: "entry", cls: "entry" },
    { p: t.price, label: "now", cls: "now" },
  ];
  if (s.target != null) marks.push({ p: s.target, label: "2R", cls: "tgt" });
  if (s.targets.length) marks.push({ p: s.targets[0], label: "next", cls: "lvl" });
  return ladderHtml(marks, s.zone ? [s.zone] : []);
}

/** For an index: price between the nearest support and resistance zones. */
function indexLadder(t) {
  const s = t.setup;
  if (t.price == null || (!s.support && !s.resistance)) return "";
  const marks = [{ p: t.price, label: "now", cls: "now" }];
  if (s.resistance) marks.push({ p: s.resistance.bottom, label: "resistance", cls: "res" });
  if (s.support) marks.push({ p: s.support.top, label: "support", cls: "sup" });
  return ladderHtml(marks, [s.support, s.resistance].filter(Boolean));
}

// Labels closer than this (in % of the ladder's height, about one line of text) are pushed apart;
// the tick itself stays at its true price.
const LABEL_GAP = 11;

/** Label heights for ticks at `ys` (0-100, any order): at least LABEL_GAP apart, kept inside 0-100. */
function spreadLabels(ys) {
  const order = ys.map((y, i) => i).sort((a, b) => ys[a] - ys[b]);
  const out = ys.slice();
  order.forEach((i, k) => { if (k > 0) out[i] = Math.max(ys[i], out[order[k - 1]] + LABEL_GAP); });
  for (let k = order.length - 1; k >= 0; k -= 1) {
    const cap = k === order.length - 1 ? 100 : out[order[k + 1]] - LABEL_GAP;
    out[order[k]] = Math.min(out[order[k]], cap);
  }
  return out;
}

function ladderHtml(marks, zones) {
  const prices = [...marks.map((m) => m.p), ...zones.flatMap((z) => [z.top, z.bottom])].filter((p) => p != null);
  const lo = Math.min(...prices);
  const hi = Math.max(...prices);
  const pos = (p) => (hi === lo ? 50 : ((p - lo) / (hi - lo)) * 100);
  const bands = zones.map((z) => `<div class="l-zone ${z.direction}" style="bottom:${pos(z.bottom).toFixed(1)}%;
    height:${Math.max(2, pos(z.top) - pos(z.bottom)).toFixed(1)}%"></div>`).join("");
  const ys = marks.map((m) => pos(m.p));
  const labels = spreadLabels(ys);
  const ticks = marks.map((m, i) => `<div class="l-mark ${m.cls}" style="bottom:${ys[i].toFixed(1)}%"></div>
    <div class="l-mark l-text ${m.cls}" style="bottom:${labels[i].toFixed(1)}%">
    <span>${m.label}</span><b class="num">${fmtPx(m.p)}</b></div>`).join("");
  return `<div class="l-rail">${bands}</div>${ticks}`;
}

function paintSpark(host, t) {
  const path = host.querySelector(".c-spark path");
  if (!path) return;
  const z = sparkZero(t.spark, 40);
  path.setAttribute("d", sparkPath(t.spark, 100, 40));
  path.setAttribute("class", (t.move || 0) >= 0 ? "up" : "down");
  const line = host.querySelector(".c-spark line");
  line.setAttribute("y1", z);
  line.setAttribute("y2", z);
}
