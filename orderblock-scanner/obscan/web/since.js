// "Since the open": every stock's % move from 09:15 as one line, strongest and weakest labelled,
// the current spread of moves as a strip on the right, and the lead index (NIFTY) as a dashed
// reference line, so "beating the market" is visible at a glance. Hover for a readout; tap a line
// (or a dot) to pick it. Only the labelled lines carry colour; the rest are context in grey.

const SESSION_MIN = 375;           // 09:15 -> 15:30
const AFTERNOON_MIN = 225;         // 13:00: grade A needs it (the backtest's strongest window)
const LATE_MIN = 345;              // 15:00: later grade-A plans are not critical (trades too short)
const MIN_VIEW = 45;               // early in the day show at least 09:15 -> 10:00
const HEADROOM = 1.25;             // the latest point sits at 80% of the width
const MIN_GUTTER = 48;             // right-hand strip for dots and labels
const LABELLED = 3;                // strongest and weakest lines get a name
const LABEL_GAP = 11;              // px between names in the strip, so they never overlap
const LABEL_FONT = "500 10px Inter, system-ui, sans-serif";
const TIP_FONT = "600 11px Inter, system-ui, sans-serif";
const TICK_GAP = 46;               // px between time labels
const PICK_RADIUS = 14;
// The validated palette (dark surface #12151b): data marks in up/down, text in the text inks.
const COLORS = { up: "34,171,148", down: "242,54,69", sel: "#3d8bfd", grid: "rgba(255,255,255,.07)", text: "#7c8592",
  ink: "#a2abb7", strong: "#e7eaf0", ref: "#a2abb7", quiet: "rgba(124,133,146,.30)", band: "rgba(61,139,253,.06)",
  bandInk: "#6aa5ff", backing: "rgba(18,21,27,.92)" };
const TIME_TICKS = [[0, "09:15"], [45, "10:00"], [105, "11:00"], [165, "12:00"], [225, "13:00"],
  [285, "14:00"], [345, "15:00"], [375, "15:30"]];

export class SinceChart {
  constructor(canvas, onPick) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onPick = onPick;
    this.paths = {};       // symbol -> [[minute, pct], ...] from the server
    this.live = {};        // symbol -> [minute, pct] from the latest pulse
    this.selected = null;
    this.visible = null;   // Set of symbols to draw, or null for all
    this.ref = null;       // the index drawn as the dashed reference line
    this.indices = new Set();  // index symbols: never drawn as stock lines
    this.hover = null;     // {s, m, v} under the pointer
    new ResizeObserver(() => this.resize()).observe(canvas);
    canvas.addEventListener("click", (e) => { const hit = this.hit(e); if (hit) this.onPick(hit.s); });
    canvas.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse") this.setHover(this.hit(e)); });
    canvas.addEventListener("pointerleave", () => this.setHover(null));
  }

  setHover(hit) {
    if (hit?.s === this.hover?.s && hit?.m === this.hover?.m) return;
    this.hover = hit;
    this.draw();
  }

  resize() {
    const dpr = window.devicePixelRatio || 1;
    const { width, height } = this.canvas.getBoundingClientRect();
    if (!width || !height) return;
    this.canvas.width = Math.round(width * dpr);
    this.canvas.height = Math.round(height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.w = width;
    this.h = height;
    this.draw();
  }

  setPaths(paths) { this.paths = paths; this.draw(); }

  setReference(ref, indices) {
    this.ref = ref || null;
    this.indices = indices || new Set();
  }

  setLive(tiles, minuteOf) {
    for (const t of tiles) if (t.move !== null && t.ts) this.live[t.symbol] = [minuteOf(t.ts), t.move];
    this.draw();
  }

  series(symbol) {
    const base = this.paths[symbol] || [];
    const tip = this.live[symbol];
    if (!tip) return base;
    const last = base[base.length - 1];
    if (last && last[0] > tip[0]) return base;  // a new day's paths arrived before the tick
    return last && last[0] === tip[0] ? [...base.slice(0, -1), tip] : [...base, tip];
  }

  layout() {
    const symbols = Object.keys({ ...this.paths, ...this.live })
      .filter((s) => !this.indices.has(s) && (!this.visible || this.visible.has(s)));
    const lines = symbols.map((s) => ({ s, pts: this.series(s) })).filter((l) => l.pts.length);
    const refPts = this.ref ? this.series(this.ref) : [];
    const ref = refPts.length ? { s: this.ref, pts: refPts } : null;
    let span = 0.6;
    let now = 0;
    for (const l of ref ? [...lines, ref] : lines) {
      for (const [, v] of l.pts) span = Math.max(span, Math.abs(v));
      now = Math.max(now, l.pts[l.pts.length - 1][0]);
    }
    span *= 1.08;
    // The time axis grows with the day, so the first hour fills the chart instead of a sliver.
    const end = Math.min(SESSION_MIN, Math.max(MIN_VIEW, now * HEADROOM));
    const plotW = Math.max(10, this.w - this.gutter(lines));
    const x = (m) => (Math.max(0, Math.min(end, m)) / end) * plotW;
    const y = (v) => this.h / 2 - (v / span) * (this.h / 2 - 8);
    return { lines, ref, span, end, plotW, x, y };
  }

  gutter(lines) {
    const ranked = [...lines].sort((a, b) => last(b) - last(a));
    const named = [...ranked.slice(0, LABELLED), ...ranked.slice(-LABELLED), ...lines.filter((l) => l.s === this.selected)];
    this.ctx.font = LABEL_FONT;
    let widest = 0;
    for (const l of named) widest = Math.max(widest, this.ctx.measureText(short(l.s)).width);
    return Math.min(this.w * 0.3, Math.max(MIN_GUTTER, widest + 18));
  }

  draw() {
    if (!this.w) return;
    const { ctx, w, h } = this;
    const L = this.layout();
    this.cache = L;
    ctx.clearRect(0, 0, w, h);
    this.drawFrame(L);
    const ranked = [...L.lines].sort((a, b) => last(b) - last(a));
    const loud = new Set([...ranked.slice(0, LABELLED), ...ranked.slice(-LABELLED)].map((l) => l.s));
    const focus = this.hover?.s;
    for (const l of L.lines) if (!loud.has(l.s) && l.s !== this.selected && l.s !== focus) this.line(L, l, 1, 1, COLORS.quiet);
    for (const l of L.lines) if (loud.has(l.s) && l.s !== this.selected && l.s !== focus) this.line(L, l, 0.9, 2);
    if (L.ref) this.drawRef(L);
    const hov = focus && focus !== this.selected ? [...L.lines, L.ref].find((l) => l && l.s === focus) : null;
    if (hov) this.line(L, hov, 1, 2, COLORS.strong);
    const sel = [...L.lines, L.ref].find((l) => l && l.s === this.selected);
    if (sel) this.line(L, sel, 1, 2.5, COLORS.sel);
    // Text goes on top of every line, so nothing is struck through.
    this.drawScale(L);
    if (L.ref) this.drawRefLabel(L);
    this.drawStrip(L, ranked, loud);
    if (this.hover) this.drawReadout(L);
  }

  // Crosshair at the hovered minute and a readout of the line under the pointer.
  drawReadout(L) {
    const { ctx, h } = this;
    const { s, m, v } = this.hover;
    const px = L.x(m);
    ctx.strokeStyle = "rgba(231,234,240,.25)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(px + 0.5, 0);
    ctx.lineTo(px + 0.5, h - 14);
    ctx.stroke();
    ctx.fillStyle = s === this.selected ? COLORS.sel : COLORS.strong;
    ctx.beginPath();
    ctx.arc(px, L.y(v), 3.5, 0, Math.PI * 2);
    ctx.fill();
    const text = `${short(s)}  ${v >= 0 ? "+" : "\u2212"}${Math.abs(v).toFixed(2)}%  ${clock(m)}`;
    ctx.font = TIP_FONT;
    const tw = ctx.measureText(text).width + 14;
    const tx = px + 10 + tw > L.plotW ? px - 10 - tw : px + 10;
    const ty = Math.max(4, Math.min(h - 40, L.y(v) - 26));
    ctx.fillStyle = COLORS.backing;
    roundRect(ctx, Math.max(0, tx), ty, tw, 22, 6);
    ctx.fill();
    ctx.strokeStyle = "rgba(255,255,255,.12)";
    ctx.stroke();
    ctx.fillStyle = COLORS.strong;
    ctx.fillText(text, Math.max(0, tx) + 7, ty + 15);
  }

  drawFrame(L) {
    const { ctx, h } = this;
    ctx.font = LABEL_FONT;
    this.drawWindow(L);
    ctx.strokeStyle = COLORS.grid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, L.y(0));
    ctx.lineTo(L.plotW, L.y(0));
    ctx.stroke();
    ctx.strokeStyle = COLORS.grid;
    ctx.setLineDash([2, 3]);
    for (const v of [L.span / 2, -L.span / 2]) {
      ctx.beginPath();
      ctx.moveTo(0, Math.round(L.y(v)) + 0.5);
      ctx.lineTo(L.plotW, Math.round(L.y(v)) + 0.5);
      ctx.stroke();
    }
    ctx.setLineDash([]);
    ctx.fillStyle = COLORS.text;
    let prev = -TICK_GAP;
    for (const [m, label] of TIME_TICKS) {
      if (m > L.end) break;
      const tx = Math.max(0, Math.min(L.x(m) - (m ? 13 : 0), L.plotW - 26));
      if (tx - prev < TICK_GAP) continue;
      ctx.fillText(label, tx, h - 3);
      prev = tx;
    }
  }

  // The % scale sits at the right edge of the plot: the lines stop short of it until late in the day.
  drawScale(L) {
    const { ctx } = this;
    ctx.font = LABEL_FONT;
    const half = (L.span / 2).toFixed(1);
    this.scaleW = 0;
    for (const [v, text] of [[L.span / 2, `+${half}%`], [0, "0%"], [-L.span / 2, `\u2212${half}%`]]) {
      const width = ctx.measureText(text).width;
      this.scaleW = Math.max(this.scaleW, width);
      backed(ctx, text, L.plotW - width - 3, Math.round(L.y(v)) - 3, COLORS.text);
    }
  }

  // The grade-A window, 13:00-15:00: shaded once it is on the axis, otherwise a pointer at the right edge.
  drawWindow(L) {
    const { ctx, h } = this;
    ctx.font = LABEL_FONT;
    ctx.fillStyle = COLORS.bandInk;
    if (L.end <= AFTERNOON_MIN) {
      const hint = "grade-A window from 13:00 \u203a";
      ctx.fillText(hint, Math.max(0, L.plotW - ctx.measureText(hint).width - 4), 11);
      return;
    }
    const x0 = L.x(AFTERNOON_MIN);
    const x1 = L.x(Math.min(LATE_MIN, L.end));
    ctx.fillStyle = COLORS.band;
    ctx.fillRect(x0, 0, x1 - x0, h - 14);
    ctx.fillStyle = COLORS.bandInk;
    const label = ["Grade-A window 13:00\u201315:00", "Grade-A window", "Grade A"]
      .find((t) => ctx.measureText(t).width <= x1 - x0 - 8);
    if (label) ctx.fillText(label, x0 + 4, 11);
  }

  drawRef(L) {
    const { ctx } = this;
    ctx.save();
    ctx.setLineDash([5, 4]);
    this.line(L, L.ref, 1, 1.5, COLORS.ref);
    ctx.restore();
  }

  // NIFTY's own label, at the end of its dashed line, with a backing so it reads over the stock lines.
  drawRefLabel(L) {
    const { ctx } = this;
    const [m, v] = L.ref.pts[L.ref.pts.length - 1];
    ctx.font = LABEL_FONT;
    const label = `${short(L.ref.s)} ${v >= 0 ? "+" : "\u2212"}${Math.abs(v).toFixed(2)}%`;
    const width = ctx.measureText(label).width;
    // Right-aligned to the end of the line, but never into the % scale at the right edge.
    const limit = L.plotW - (this.scaleW || 0) - 10;
    const tx = Math.max(2, Math.min(L.x(m) - width - 4, limit - width));
    const ty = Math.max(22, Math.min(this.h - 16, L.y(v) - 6));
    backed(ctx, label, tx, ty, COLORS.ref);
  }

  line(L, l, alpha, width, color) {
    const { ctx } = this;
    const up = last(l) >= 0;
    ctx.strokeStyle = color || `rgba(${up ? COLORS.up : COLORS.down},${alpha})`;
    ctx.lineWidth = width;
    ctx.beginPath();
    l.pts.forEach(([m, v], i) => (i ? ctx.lineTo(L.x(m), L.y(v)) : ctx.moveTo(L.x(m), L.y(v))));
    ctx.stroke();
  }

  // Today's spread of moves as dots; the labelled names sit beside them in text ink, keyed by a dot.
  drawStrip(L, ranked, loud) {
    const { ctx } = this;
    const x0 = L.plotW + 6;
    for (const l of ranked) {
      const v = last(l);
      const on = loud.has(l.s) || l.s === this.selected;
      ctx.fillStyle = l.s === this.selected ? COLORS.sel : on ? `rgb(${v >= 0 ? COLORS.up : COLORS.down})` : COLORS.quiet;
      ctx.beginPath();
      ctx.arc(x0, L.y(v), l.s === this.selected ? 3.5 : on ? 2.6 : 2, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.font = LABEL_FONT;
    // The picked line is always named; the strongest and weakest follow wherever they fit.
    const picked = ranked.filter((l) => l.s === this.selected);
    const extremes = [...ranked.slice(0, LABELLED), ...ranked.slice(-LABELLED)]
      .filter((l) => loud.has(l.s) && l.s !== this.selected);
    const taken = [];
    for (const l of [...picked, ...extremes]) {
      const yy = Math.max(10, Math.min(this.h - 6, L.y(last(l)) + 3));
      if (taken.some((t) => Math.abs(t - yy) < LABEL_GAP)) continue;
      taken.push(yy);
      ctx.fillStyle = l.s === this.selected ? COLORS.strong : COLORS.ink;
      ctx.fillText(short(l.s), x0 + 7, yy);
    }
  }

  /** The line nearest the pointer, within reach: {s, m, v}, or null. */
  hit(e) {
    const L = this.cache;
    if (!L) return null;
    const r = this.canvas.getBoundingClientRect();
    const px = e.clientX - r.left;
    const py = e.clientY - r.top;
    let best = null;
    let bestD = PICK_RADIUS;
    for (const l of L.ref ? [...L.lines, L.ref] : L.lines) {
      const pt = px > L.plotW ? l.pts[l.pts.length - 1] : nearest(l.pts, (px / L.plotW) * L.end);
      const d = Math.abs(L.y(pt[1]) - py);
      if (d < bestD) { bestD = d; best = { s: l.s, m: pt[0], v: pt[1] }; }
    }
    return best;
  }
}

const last = (l) => l.pts[l.pts.length - 1][1];
const short = (s) => s.split("|").pop().split(":").pop().slice(0, 10);
const clock = (m) => { const t = 555 + m; return `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`; };

// Text on a small panel of the chart's own background, so lines under it never strike it through.
function backed(ctx, text, x, y, color) {
  const width = ctx.measureText(text).width;
  ctx.fillStyle = COLORS.backing;
  ctx.fillRect(x - 3, y - 10, width + 6, 13);
  ctx.fillStyle = color;
  ctx.fillText(text, x, y);
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function nearest(pts, minute) {
  let lo = 0;
  let hi = pts.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (pts[mid][0] < minute) lo = mid + 1; else hi = mid;
  }
  return pts[lo];
}
