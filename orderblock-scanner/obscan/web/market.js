// The market screen: the index strip, breadth, sector chips, "setups now" cards and one live tile per stock.
import { flash, flipOrder, sparkPath, sparkZero, tweenNumber } from "./fx.js";

export const fmtPx = (v) => (v == null ? "—" : Number(v).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
export const fmtPct = (v) => (v == null ? "—" : `${v > 0 ? "+" : ""}${Number(v).toFixed(2)}%`);
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const STATE_TEXT = {
  in_zone: "IN ZONE", approaching: "NEAR ZONE", extended: "EXTENDED", no_zone: "NO ZONE",
  mixed: "MIXED", caution: "CAUTION", waiting: "WAITING", index: "INDEX · CONTEXT",
};
const STATE_ORDER = { in_zone: 0, approaching: 1, caution: 2, extended: 3, no_zone: 4, mixed: 5, waiting: 6 };
const GRADE_ORDER = { A: 0, B: 1, C: 2, "-": 3 };
const REORDER_MS = 2500;
const HOLD_MS = 4000;            // after a touch or scroll, keep tiles where they are
const HEAT_FULL_PCT = 3;

const SORTS = {
  strength: (a, b) => (b.chg ?? -99) - (a.chg ?? -99),
  weakest: (a, b) => (a.chg ?? 99) - (b.chg ?? 99),
  setups: (a, b) => (STATE_ORDER[a.setup.state] - STATE_ORDER[b.setup.state])
    || (GRADE_ORDER[a.setup.grade] - GRADE_ORDER[b.setup.grade]) || ((b.setup.rr || 0) - (a.setup.rr || 0)),
};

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
    this.chipNodes.get("ALL").querySelector("b").textContent = "All";
    for (const s of sectors) {
      if (!this.chipNodes.has(s.name)) this.chipNodes.set(s.name, chip(s.name));
      const node = this.chipNodes.get(s.name);
      node.querySelector("b").textContent = s.name;
      const pct = node.querySelector(".c-pct");
      pct.textContent = fmtPct(s.chg);
      pct.className = `c-pct ${s.chg >= 0 ? "up" : "down"}`;
      node.querySelector(".c-bar i").style.width = `${s.n ? (s.up / s.n) * 100 : 0}%`;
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
    const html = picks.map((sym) => {
      const t = this.byId[sym];
      const s = t.setup;
      const bull = s.bias === "bull";
      const fresh = this.lastPicks.has(sym) ? "" : " enter";
      const t1 = s.targets[0];
      return `<button class="pick ${bull ? "bull" : "bear"}${fresh}" data-symbol="${esc(sym)}">
        <div class="p-top"><b>${esc(t.name)}</b><span class="grade g${s.grade}">${s.grade}</span></div>
        <div class="p-state">${bull ? "▲ LONG · CE" : "▼ SHORT · PE"} · ${STATE_TEXT[s.state]}</div>
        <div class="p-levels"><span>entry <b>${fmtPx(s.entry)}</b></span><span>stop <b>${fmtPx(s.stop)}</b></span>
          <span>${t1 ? `T1 <b>${fmtPx(t1)}</b>` : "T1 —"}</span></div>
        <div class="p-rr">${s.rr ? `R:R 1:${s.rr.toFixed(1)}` : "no clear target"}${t.rank ? ` · #${t.rank} by strength` : ""}</div>
      </button>`;
    }).join("");
    // Rebuild only when something visible changed, so a card is never replaced under a finger.
    if (html !== this.picksHtml) {
      box.innerHTML = html;
      this.picksHtml = html;
    }
    this.lastPicks = new Set(picks);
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
  el.innerHTML = '<b></b><span class="c-pct"></span><span class="c-bar"><i></i></span>';
  return el;
}

function indexNode(symbol) {
  const el = document.createElement("button");
  el.type = "button";
  el.className = "idx";
  el.dataset.symbol = symbol;
  el.innerHTML = `<div class="i-top"><b></b><span class="t-bias"></span></div>
    <div class="i-px num"></div><div class="i-chg num"></div>
    <svg class="t-spark" viewBox="0 0 100 20" preserveAspectRatio="none"><line x1="0" x2="100" class="zero"/><path/></svg>
    <div class="i-w" title="share of the index weight rising today"><i></i></div>`;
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
  node.dataset.dir = (t.chg || 0) >= 0 ? "up" : "down";
  const bias = t.setup.bias;
  q(".t-bias").textContent = bias === "bull" ? "▲" : bias === "bear" ? "▼" : "•";
  q(".t-bias").className = `t-bias ${bias}`;
  const zeroY = sparkZero(t.spark, 20);
  q(".t-spark path").setAttribute("d", sparkPath(t.spark, 100, 20));
  q(".t-spark path").setAttribute("class", (t.move || 0) >= 0 ? "up" : "down");
  q(".t-spark line").setAttribute("y1", zeroY);
  q(".t-spark line").setAttribute("y2", zeroY);
  const day = t.drivers?.day;
  const bar = q(".i-w");
  bar.hidden = !day || day.up + day.down === 0;
  if (day) q(".i-w i").style.width = `${Math.round(day.up_weight * 100)}%`;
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
  const heat = Math.min(1, Math.abs(t.chg || 0) / HEAT_FULL_PCT);
  node.style.setProperty("--heat", heat.toFixed(2));
  node.dataset.dir = (t.chg || 0) >= 0 ? "up" : "down";
  q(".t-bias").textContent = s.bias === "bull" ? "▲" : s.bias === "bear" ? "▼" : "•";
  q(".t-bias").className = `t-bias ${s.bias}`;
  const grade = q(".t-grade");
  grade.textContent = s.grade === "-" ? "" : s.grade;
  grade.className = `grade t-grade g${s.grade}`;
  const zeroY = sparkZero(t.spark, 24);
  q(".t-spark path").setAttribute("d", sparkPath(t.spark, 100, 24));
  q(".t-spark path").setAttribute("class", (t.move || 0) >= 0 ? "up" : "down");
  q(".t-spark line").setAttribute("y1", zeroY);
  q(".t-spark line").setAttribute("y2", zeroY);
  const state = q(".t-state");
  state.textContent = STATE_TEXT[s.state] || "";
  state.className = `t-state s-${s.state}`;
  q(".t-rr").textContent = s.rr ? `1:${s.rr.toFixed(1)}` : t.brk ? `${t.brk.kind}${t.brk.direction === "bull" ? "↑" : "↓"}` : "";
  node.classList.toggle("hot", s.state === "in_zone" && s.grade === "A");
  node.classList.toggle("stale", Boolean(t.stale));
  node.title = t.stale ? `No price for ${t.age == null ? "a while" : `${Math.round(t.age / 60)} min`}: numbers may be old` : "";
}
