// The market screen: the index strip, breadth, sector chips, "setups now" cards and one live tile per stock.
import { flash, flipOrder, sparkPath, sparkZero, tweenNumber } from "./fx.js";

export const fmtPx = (v) => (v == null ? "—" : Number(v).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
export const fmtPct = (v) => (v == null ? "—" : `${v > 0 ? "+" : ""}${Number(v).toFixed(2)}%`);
// What a grade letter means, on hold (phone) or hover (computer). No numbers here: the Grades sheet in the guide
// quotes them from the evidence, so this text cannot drift from what was measured.
const GRADE_HINT = {
  A: "Grade A, top of three: a first touch in the afternoon that passes two of three more checks. Even A lost money "
    + "after costs in tests: a ranking, not a buy signal.",
  B: "Grade B, middle of three: an afternoon touch or two of three checks, not both. It made less than trading costs "
    + "in tests.",
  C: "Grade C, lowest of three: neither, or a zone touched before. It made less than trading costs in tests.",
};
const MORE = " For the full sheet: ? at the top, then Grades.";

/** A grade letter with its meaning in its hint, for lists and tiles. */
export function gradeHint(g) {
  return GRADE_HINT[g] ? GRADE_HINT[g] + MORE : "";
}

export function gradeBadge(g, cls = "") {
  if (!GRADE_HINT[g]) return "";
  return `<span class="grade g${g}${cls ? ` ${cls}` : ""}" title="${esc(gradeHint(g))}">${g}</span>`;
}

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const arrow = (bias) => (bias === "bull" || bias === "bear"
  ? `<svg class="ico tri"><use href="#i-${bias === "bull" ? "up" : "down"}"/></svg>` : "");
/** Sign of an R value as displayed (to 2 decimals), so -0.003 reads and colours as 0.00R: -1, 0 or 1. */
export const rSign = (v) => Math.sign(Math.round(v * 100));
/** Colour class for an after-cost estimate: losses red, break-even plain, a positive estimate amber (unproven). */
export const rTone = (v) => ["down", "", "warn"][rSign(v) + 1];
/** An after-cost estimate reads as positive only above the margin of error (evidence.margin_r). */
export const netClass = (v, margin) => (v == null ? " na" : rSign(v) < 0 ? " neg" : v > margin ? " pos" : " na");
export const fmtR = (v) => (v == null ? "—" : rSign(v) === 0 ? "0.00R" : `${v > 0 ? "+" : "−"}${Math.abs(v).toFixed(2)}R`);
export const STATE_TEXT = {
  in_zone: "In zone", approaching: "Near zone", extended: "Extended", no_zone: "No zone",
  mixed: "Mixed", caution: "Caution", waiting: "Waiting", index: "Index · context",
};
const STATE_ORDER = { in_zone: 0, approaching: 1, caution: 2, extended: 3, no_zone: 4, mixed: 5, waiting: 6 };
const GRADE_ORDER = { A: 0, B: 1, C: 2, "-": 3 };
const REORDER_MS = 2500;
const HOLD_MS = 4000;            // after a touch or scroll, keep tiles where they are

const SORTS = {
  strength: (a, b) => (b.chg ?? -99) - (a.chg ?? -99),
  weakest: (a, b) => (a.chg ?? 99) - (b.chg ?? 99),
  setups: (a, b) => (STATE_ORDER[a.setup.state] - STATE_ORDER[b.setup.state])
    || (GRADE_ORDER[a.setup.grade] - GRADE_ORDER[b.setup.grade]) || ((b.setup.rr || 0) - (a.setup.rr || 0)),
};

const calIcon = (name) => `<svg class="ico"><use href="#i-${name}"/></svg>`;

// ----- today's calendar: expiries and the events entered in Settings ---------------------------------
/** The Market tab's calendar strip, painted into ``host`` (hidden when the day has nothing). */
export function paintCalendar(host, cal) {
  if (!cal) { host.hidden = true; return; }
  const items = [];
  if (cal.expiries.length) {
    items.push(`<span class="cal-item expiry" title="options expiring today (holiday shifts aside)">${calIcon("clock")}`
      + `Expiry: ${esc(cal.expiries.join(", "))}</span>`);
  }
  for (const e of cal.events) {
    items.push(`<span class="cal-item event">${calIcon("calendar")}${e.time ? `${esc(e.time)} ` : ""}${esc(e.label)}</span>`);
  }
  for (const e of cal.upcoming.slice(0, 2)) {
    items.push(`<span class="cal-item">${calIcon("calendar")}${esc(e.date.slice(5))} ${esc(e.label)}</span>`);
  }
  const html = items.join("");
  if (host._h !== html) { host.innerHTML = html; host._h = html; }
  host.hidden = !items.length;
}

export class MarketView {
  constructor(els, onSelect) {
    this.els = els;
    this.onSelect = onSelect;
    this.nodes = new Map();      // symbol -> tile element
    this.chipNodes = new Map();  // sector -> chip element
    this.indexNodes = new Map(); // index symbol -> strip card
    this.tiles = [];
    this.sort = "strength";
    this.sector = null;
    this.search = "";
    this.selected = null;
    this.lastOrder = 0;
    this.lastChipOrder = 0;
    this.holdUntil = 0;
    this.lastPicks = new Set();
    this.margin = 0.03;          // evidence.margin_r once loaded: below it an estimate is no clear edge
    // Never move a tile or chip out from under a finger: re-sorting pauses while you interact.
    const hold = () => { this.holdUntil = performance.now() + HOLD_MS; };
    const scroller = els.tiles.closest(".market");
    for (const el of [els.tiles, els.picks, els.sectors, scroller]) {
      if (!el) continue;
      el.addEventListener("pointerdown", hold, { passive: true });
      el.addEventListener("scroll", hold, { passive: true });
      el.addEventListener("wheel", hold, { passive: true });
    }
    els.tiles.addEventListener("click", (e) => this.pickFrom(e));
    els.picks.addEventListener("click", (e) => this.pickFrom(e));
    els.indices?.addEventListener("click", (e) => this.pickFrom(e));
    els.sectors.addEventListener("click", (e) => {
      const chip = e.target.closest("[data-sector]");
      if (!chip) return;
      this.sector = chip.dataset.sector === "ALL" || chip.dataset.sector === this.sector ? null : chip.dataset.sector;
      this.render(true);
    });
  }

  pickFrom(e) {
    const el = e.target.closest("[data-symbol]");
    if (el) this.onSelect(el.dataset.symbol);
  }

  setSort(sort) { this.sort = sort; this.render(true); }
  setSearch(term) { this.search = term.trim().toUpperCase(); this.render(true); }
  setSelected(symbol) {
    this.selected = symbol;
    for (const [s, node] of this.nodes) node.classList.toggle("sel", s === symbol);
    for (const [s, node] of this.indexNodes) node.classList.toggle("sel", s === symbol);
  }

  /** Symbols the filters let through, for the since-open chart. */
  visibleSet() {
    if (!this.sector && !this.search) return null;
    return new Set(this.tiles.filter((t) => this.passes(t)).map((t) => t.symbol));
  }

  passes(t) {
    return (!this.sector || t.sector === this.sector) && (!this.search || t.symbol.includes(this.search));
  }

  update(pulse) {
    this.instrument = pulse.instrument || "options";
    this.tiles = pulse.tiles;
    this.byId = Object.fromEntries(pulse.tiles.map((t) => [t.symbol, t]));
    this.renderIndices(pulse.indices || []);
    this.renderBreadth(pulse.breadth);
    this.renderSectors(pulse.sectors);
    this.renderPicks(pulse.picks);
    this.render(false);
  }

  renderBreadth(b) {
    const { up, down, n } = b;
    tweenNumber(this.els.bUp, up, (v) => Math.round(v));
    tweenNumber(this.els.bDown, down, (v) => Math.round(v));
    this.els.bUpBar.style.width = `${n ? (up / n) * 100 : 0}%`;
    this.els.bDownBar.style.width = `${n ? (down / n) * 100 : 0}%`;
  }

  renderSectors(sectors) {
    const box = this.els.sectors;
    const keys = ["ALL", ...sectors.map((s) => s.name)];
    if (!this.chipNodes.has("ALL")) this.chipNodes.set("ALL", chip("ALL"));
    this.chipNodes.get("ALL").querySelector("b").textContent = "All sectors";
    for (const s of sectors) {
      if (!this.chipNodes.has(s.name)) this.chipNodes.set(s.name, chip(s.name));
      const node = this.chipNodes.get(s.name);
      node.querySelector("b").textContent = s.name;
      const pct = node.querySelector(".c-pct");
      pct.textContent = fmtPct(s.chg);
      pct.className = `c-pct ${s.chg >= 0 ? "up" : "down"}`;
      node.title = `${s.name}: ${s.up} up, ${s.down} down · leader ${s.leader}, laggard ${s.laggard}`;
    }
    for (const [k, node] of this.chipNodes) {
      node.classList.toggle("on", (k === "ALL" && !this.sector) || k === this.sector);
      if (!keys.includes(k)) { node.remove(); this.chipNodes.delete(k); }
    }
    const now = performance.now();
    const added = keys.some((k) => !this.chipNodes.get(k).isConnected);
    if (!added && (this.held(now) || now - this.lastChipOrder < REORDER_MS)) return;
    this.lastChipOrder = now;
    flipOrder(box, this.chipNodes, keys);
  }

  held(now) { return now < this.holdUntil; }

  /** Indices in a fixed order (the server's): context for every stock below, never re-sorted. */
  renderIndices(list) {
    const box = this.els.indices;
    if (!box) return;
    box.hidden = !list.length;
    const keep = new Set(list.map((t) => t.symbol));
    for (const [s, node] of this.indexNodes) if (!keep.has(s)) { node.remove(); this.indexNodes.delete(s); }
    for (const t of list) {
      if (!this.indexNodes.has(t.symbol)) {
        const node = indexNode(t.symbol);
        this.indexNodes.set(t.symbol, node);
        box.appendChild(node);
      }
      const node = this.indexNodes.get(t.symbol);
      paintIndex(node, t);
      node.classList.toggle("sel", t.symbol === this.selected);
    }
  }

  renderPicks(picks) {
    const box = this.els.picks;
    if (!picks.length) {
      box.innerHTML = '<div class="empty small">No graded setup is in or near its zone. The tiles below show who is close.</div>';
      this.picksHtml = "";
      this.lastPicks = new Set();
      return;
    }
    const html = picks.map((sym) => this.pickRow(sym)).join("");
    // Rebuild only when something visible changed, so a row is never replaced under a finger.
    if (html !== this.picksHtml) {
      box.innerHTML = html;
      this.picksHtml = html;
    }
    this.lastPicks = new Set(picks);
  }

  pickRow(sym) {
    const t = this.byId[sym];
    const s = t.setup;
    const bull = s.bias === "bull";
    const fresh = this.lastPicks.has(sym) ? "" : " enter";
    const row = t.costs?.rows?.[this.instrument];
    const net = row ? row.net_r : null;
    const netCls = netClass(net, this.margin);
    const netText = net == null ? "\u2014" : fmtR(net);
    const netNote = net != null ? "after costs" : this.instrument === "options" ? "not priced" : "no estimate";
    return `<button class="pick ${bull ? "bull" : "bear"}${fresh}" data-symbol="${esc(sym)}"
        title="${esc(`${t.name}: ${bull ? "long" : "short"}, grade ${s.grade}; the after-cost figure is an estimate`)}">
      <span class="p-side">${arrow(s.bias)}</span>
      <span class="p-main">
        <span class="p-name"><b>${esc(t.name)}</b>${gradeBadge(s.grade)}
          <small>${bull ? "Long · CE" : "Short · PE"} · ${STATE_TEXT[s.state].toLowerCase()}</small></span>
        <span class="p-levels num"><span>Entry <b>${fmtPx(s.entry)}</b></span><span>Stop <b>${fmtPx(s.stop)}</b></span>`
      + `<span class="p-t1">2R <b>${s.target != null ? fmtPx(s.target) : "\u2014"}</b></span></span>
      </span>
      <span class="p-net${netCls}"><b class="num">${netText}</b><small>${netNote}</small></span>
    </button>`;
  }

  render(force) {
    for (const t of this.tiles) {
      if (!this.nodes.has(t.symbol)) this.nodes.set(t.symbol, tileNode(t.symbol));
      const node = this.nodes.get(t.symbol);
      paintTile(node, t);
      node.hidden = !this.passes(t);
      node.classList.toggle("sel", t.symbol === this.selected);
    }
    const now = performance.now();
    const complete = this.els.tiles.childElementCount === this.nodes.size;
    if (!force && complete && (this.held(now) || now - this.lastOrder < REORDER_MS)) return;
    this.lastOrder = now;
    const order = [...this.tiles].sort(SORTS[this.sort]).map((t) => t.symbol);
    for (const s of [...this.nodes.keys()]) if (!this.byId?.[s]) { this.nodes.get(s).remove(); this.nodes.delete(s); }
    flipOrder(this.els.tiles, this.nodes, order);
  }
}

function chip(name) {
  const el = document.createElement("button");
  el.type = "button";
  el.className = "chip";
  el.dataset.sector = name;
  el.innerHTML = '<b></b><span class="c-pct"></span>';
  return el;
}

function indexNode(symbol) {
  const el = document.createElement("button");
  el.type = "button";
  el.className = "idx";
  el.dataset.symbol = symbol;
  el.innerHTML = `<div class="i-top"><b></b><span class="exp-tag" hidden>EXPIRY</span><span class="t-bias"></span></div>
    <div class="i-px num"></div><div class="i-chg num"></div>
    <svg class="t-spark" viewBox="0 0 100 20" preserveAspectRatio="none"><line x1="0" x2="100" class="zero"/><path/></svg>
    <div class="i-w" title="share of the index weight rising today"><i class="up"></i><i class="down"></i></div>`;
  return el;
}

function paintIndex(node, t) {
  const q = (sel) => node.querySelector(sel);
  q("b").textContent = t.name;
  node.title = t.full_name || t.name;
  const prev = node._price;
  node._price = t.price;
  tweenNumber(q(".i-px"), t.price, fmtPx);
  if (prev != null && t.price != null && prev !== t.price) flash(node, t.price - prev);
  const chg = q(".i-chg");
  chg.textContent = fmtPct(t.chg);
  chg.className = `i-chg num ${t.chg > 0 ? "up" : t.chg < 0 ? "down" : ""}`;
  const bias = t.setup.bias;
  setBias(q(".t-bias"), bias);
  q(".exp-tag").hidden = !t.expiry_today;
  q(".exp-tag").title = t.expiry_today ? `${t.name} options expire today: gamma and pin risk` : "";
  const zeroY = sparkZero(t.spark, 20);
  q(".t-spark path").setAttribute("d", sparkPath(t.spark, 100, 20));
  q(".t-spark path").setAttribute("class", (t.move || 0) >= 0 ? "up" : "down");
  q(".t-spark line").setAttribute("y1", zeroY);
  q(".t-spark line").setAttribute("y2", zeroY);
  const day = t.drivers?.day;
  const bar = q(".i-w");
  bar.hidden = !day || day.up + day.down === 0;
  if (day) q(".i-w .up").style.width = `${Math.round(day.up_weight * 100)}%`;
}

/** The bias mark: an up or down triangle, or nothing when there is no side. */
function setBias(el, bias) {
  if (el._b === bias) return;
  el._b = bias;
  el.innerHTML = arrow(bias);
  el.className = `t-bias ${bias}`;
  el.title = bias === "bull" ? "bullish" : bias === "bear" ? "bearish" : "no side";
}

function tileNode(symbol) {
  const el = document.createElement("button");
  el.type = "button";
  el.className = "tile";
  el.dataset.symbol = symbol;
  el.innerHTML = `<div class="t-top"><b class="t-name"></b><span class="t-bias"></span><span class="grade t-grade"></span></div>
    <div class="t-mid"><span class="t-price num"></span><span class="t-chg num"></span></div>
    <svg class="t-spark" viewBox="0 0 100 24" preserveAspectRatio="none"><line x1="0" x2="100" class="zero"/><path/></svg>
    <div class="t-foot"><span class="t-state"></span><span class="t-rr"></span></div>`;
  return el;
}

function paintTile(node, t) {
  const s = t.setup;
  const q = (sel) => node.querySelector(sel);
  q(".t-name").textContent = t.name;
  const prev = node._price;
  node._price = t.price;
  tweenNumber(q(".t-price"), t.price, fmtPx);
  if (prev != null && t.price != null && prev !== t.price) flash(node, t.price - prev);
  const chg = q(".t-chg");
  chg.textContent = fmtPct(t.chg);
  chg.className = `t-chg num ${t.chg > 0 ? "up" : t.chg < 0 ? "down" : ""}`;
  setBias(q(".t-bias"), s.bias);
  const grade = q(".t-grade");
  grade.textContent = s.grade === "-" ? "" : s.grade;
  grade.className = `grade t-grade g${s.grade}`;
  if (grade.title !== gradeHint(s.grade)) grade.title = gradeHint(s.grade);
  const zeroY = sparkZero(t.spark, 24);
  q(".t-spark path").setAttribute("d", sparkPath(t.spark, 100, 24));
  q(".t-spark path").setAttribute("class", (t.move || 0) >= 0 ? "up" : "down");
  q(".t-spark line").setAttribute("y1", zeroY);
  q(".t-spark line").setAttribute("y2", zeroY);
  const state = q(".t-state");
  state.textContent = STATE_TEXT[s.state] || "";
  state.className = `t-state s-${s.state}`;
  const rr = q(".t-rr");
  rr.textContent = s.rr ? `room ${s.rr.toFixed(1)}R` : t.brk ? `${t.brk.kind} ${t.brk.direction === "bull" ? "up" : "down"}` : "";
  rr.title = s.rr ? "room to the next liquidity or zone, in multiples of the risk (grade A needs 2R); "
    + "the plan itself exits at a fixed 2R, as tested" : "";
  node.classList.toggle("hot", s.state === "in_zone" && s.grade === "A");
  node.classList.toggle("stale", Boolean(t.stale));
  node.title = t.stale ? `No price for ${t.age == null ? "a while" : `${Math.round(t.age / 60)} min`}: numbers may be old` : "";
}
