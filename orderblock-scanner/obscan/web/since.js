// "Since the open": every stock's % move from 09:15 as one line, strongest and weakest labelled,
// the current spread of moves as a strip on the right, and the lead index (NIFTY) as a dashed
// reference line, so "beating the market" is visible at a glance. Tap a line (or a dot) to pick it.

const SESSION_MIN = 375;           // 09:15 -> 15:30
const AFTERNOON_MIN = 225;         // 13:00, start of the backtest's strongest window
const MIN_VIEW = 45;               // early in the day show at least 09:15 -> 10:00
const HEADROOM = 1.25;             // the latest point sits at 80% of the width
const MIN_GUTTER = 48;             // right-hand strip for dots and labels
const LABELLED = 3;                // strongest and weakest lines get a name
const LABEL_FONT = "10px system-ui, sans-serif";
const TICK_GAP = 46;               // px between time labels
const PICK_RADIUS = 14;
const COLORS = { up: "38,166,154", down: "239,83,80", sel: "#f0b429", grid: "rgba(255,255,255,.06)", text: "#7d8794",
  ref: "rgba(230,236,243,.85)" };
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
    new ResizeObserver(() => this.resize()).observe(canvas);
    canvas.addEventListener("click", (e) => this.pick(e));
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
    const named = [...ranked.slice(0, LABELLED), ...ranked.slice(-LABELLED)];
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
    for (const l of L.lines) if (!loud.has(l.s) && l.s !== this.selected) this.line(L, l, 0.22, 1);
    for (const l of L.lines) if (loud.has(l.s) && l.s !== this.selected) this.line(L, l, 0.85, 1.6);
    if (L.ref) this.drawRef(L);
    const sel = [...L.lines, L.ref].find((l) => l && l.s === this.selected);
    if (sel) this.line(L, sel, 1, 2.6, COLORS.sel);
    this.drawStrip(L, ranked, loud);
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
    ctx.fillStyle = COLORS.text;
    let prev = -TICK_GAP;
    for (const [m, label] of TIME_TICKS) {
      if (m > L.end) break;
      const tx = Math.max(0, Math.min(L.x(m) - (m ? 13 : 0), L.plotW - 26));
      if (tx - prev < TICK_GAP) continue;
      ctx.fillText(label, tx, h - 3);
      prev = tx;
    }
    ctx.fillText(`+${L.span.toFixed(1)}%`, 2, 11);
    ctx.fillText(`-${L.span.toFixed(1)}%`, 2, h - 14);
  }

  // The 13:00-15:30 band: shaded once it is on the axis, otherwise a pointer at the right edge.
  drawWindow(L) {
    const { ctx, h } = this;
    ctx.fillStyle = "rgba(240,180,41,.55)";
    if (L.end <= AFTERNOON_MIN) {
      const hint = "best window 13:00+ \u203a";
      ctx.fillText(hint, Math.max(0, L.plotW - ctx.measureText(hint).width - 4), 11);
      return;
    }
    const x0 = L.x(AFTERNOON_MIN);
    const room = L.plotW - x0 - 8;
    ctx.fillStyle = "rgba(240,180,41,.05)";
    ctx.fillRect(x0, 0, L.plotW - x0, h);
    ctx.fillStyle = "rgba(240,180,41,.55)";
    const label = ["13:00+ best window in backtest", "13:00+ best window", "best"]
      .find((t) => ctx.measureText(t).width <= room);
    if (label) ctx.fillText(label, x0 + 4, 11);
  }

  drawRef(L) {
    const { ctx } = this;
    ctx.save();
    ctx.setLineDash([5, 4]);
    this.line(L, L.ref, 1, 1.8, COLORS.ref);
    ctx.restore();
    const [m, v] = L.ref.pts[L.ref.pts.length - 1];
    ctx.font = LABEL_FONT;
    ctx.fillStyle = COLORS.ref;
    const label = `${short(L.ref.s)} ${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
    const width = ctx.measureText(label).width;
    const tx = Math.max(2, Math.min(L.x(m) - width - 4, L.plotW - width));
    const ty = Math.max(22, Math.min(this.h - 16, L.y(v) - 6));
    ctx.fillStyle = "rgba(22,27,34,.88)";  // a backing so the label reads over the stock lines
    ctx.fillRect(tx - 3, ty - 10, width + 6, 13);
    ctx.fillStyle = COLORS.ref;
    ctx.fillText(label, tx, ty);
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

  drawStrip(L, ranked, loud) {
    const { ctx } = this;
    const x0 = L.plotW + 6;
    for (const l of ranked) {
      const v = last(l);
      ctx.fillStyle = l.s === this.selected ? COLORS.sel : `rgba(${v >= 0 ? COLORS.up : COLORS.down},.9)`;
      ctx.beginPath();
      ctx.arc(x0, L.y(v), l.s === this.selected ? 3.5 : 2.2, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.font = LABEL_FONT;
    let lastY = -99;
    for (const l of [...ranked.slice(0, LABELLED), ...ranked.slice(-LABELLED)]) {
      if (!loud.has(l.s)) continue;
      const yy = Math.max(10, Math.min(this.h - 6, L.y(last(l)) + 3));
      if (Math.abs(yy - lastY) < 10) continue;
      lastY = yy;
      ctx.fillStyle = last(l) >= 0 ? `rgb(${COLORS.up})` : `rgb(${COLORS.down})`;
      ctx.fillText(short(l.s), x0 + 6, yy);
    }
  }

  pick(e) {
    const L = this.cache;
    if (!L) return;
    const r = this.canvas.getBoundingClientRect();
    const px = e.clientX - r.left;
    const py = e.clientY - r.top;
    let best = null;
    let bestD = PICK_RADIUS;
    for (const l of L.ref ? [...L.lines, L.ref] : L.lines) {
      const pt = px > L.plotW ? l.pts[l.pts.length - 1] : nearest(l.pts, (px / L.plotW) * L.end);
      const d = Math.abs(L.y(pt[1]) - py);
      if (d < bestD) { bestD = d; best = l.s; }
    }
    if (best) this.onPick(best);
  }
}

const last = (l) => l.pts[l.pts.length - 1][1];
const short = (s) => s.split("|").pop().split(":").pop().slice(0, 10);

function nearest(pts, minute) {
  let lo = 0;
  let hi = pts.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (pts[mid][0] < minute) lo = mid + 1; else hi = mid;
  }
  return pts[lo];
}
