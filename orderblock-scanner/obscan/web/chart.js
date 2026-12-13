// Candles + order-block rectangles + liquidity lines + structure markers.
// Lightweight Charts plots UTC, so times are shifted by +05:30 to read as IST on the axis.
const LWC = window.LightweightCharts;
export const IST_OFFSET = 19800;
const SESSION_ANCHOR = 13500; // 09:15 IST in seconds after 00:00 UTC
// The validated palette (dark surface #12151b). Zone labels use the text ink, not the zone colour.
const COLORS = {
  bull: [34, 171, 148],
  bear: [242, 54, 69],
  broken: [124, 133, 146],
};
const INK = { label: "#a2abb7", quiet: "#7c8592", up: "#22ab94", down: "#f23645", accent: "#3d8bfd", sweep: "#a2abb7" };
const STATE_WORD = { fresh: "fresh", tested: "tested", partial: "partly filled", broken: "broken" };
const MAX_MARKERS = 8;
const MARKER_GAP_BARS = 4;  // two markers on the same side of the bars closer than this overlap
const EDGE_GAP = 72;    // px kept free at the right edge, where the price-line tags (Entry, Stop, 2R) sit  // the latest breaks and sweeps; older ones are history the zones already show
const MAX_LEVEL_LINES = 10;
const ZONES_PER_SIDE = 4;
const MAJOR_SOURCES = new Set(["PDH", "PDL", "EQH", "EQL", "ORH", "ORL"]);

const rgba = ([r, g, b], a) => `rgba(${r},${g},${b},${a})`;
const toCandle = (b) => ({ time: b.t + IST_OFFSET, open: b.o, high: b.h, low: b.l, close: b.c });
const snap = (t, tf) => t - (((t - SESSION_ANCHOR) % (tf * 60)) + tf * 60) % (tf * 60);

// Nearest few qualifying zones per side, plus recently broken ones; the rest is clutter.
function visibleZones(zones, minScore, price) {
  const ref = price ?? 0;
  const gap = (z) => (ref >= z.bottom && ref <= z.top ? 0 : Math.min(Math.abs(ref - z.top), Math.abs(ref - z.bottom)));
  const pick = (dir) => zones
    .filter((z) => z.direction === dir && z.state !== "broken" && z.score >= minScore)
    .sort((a, b) => gap(a) - gap(b))
    .slice(0, ZONES_PER_SIDE);
  return [...zones.filter((z) => z.state === "broken" && z.score >= minScore), ...pick("bull"), ...pick("bear")];
}

class ZonesRenderer {
  constructor(rects) { this.rects = rects; }

  draw(target) {
    target.useBitmapCoordinateSpace(({ context: ctx, horizontalPixelRatio: hr, verticalPixelRatio: vr, bitmapSize }) => {
      const boxes = [];
      for (const r of this.rects) {
        const x1 = Math.max(0, r.x1 * hr);
        const x2 = r.x2 === null ? bitmapSize.width : r.x2 * hr;
        if (x2 <= x1) continue;
        const y = Math.min(r.y1, r.y2) * vr;
        const h = Math.max(1, Math.abs(r.y2 - r.y1) * vr);
        ctx.fillStyle = r.fill;
        ctx.fillRect(x1, y, x2 - x1, h);
        ctx.lineWidth = r.lineWidth * hr;
        ctx.strokeStyle = r.stroke;
        ctx.setLineDash(r.dashed ? [4 * hr, 3 * hr] : []);
        ctx.strokeRect(x1, y, x2 - x1, h);
        ctx.setLineDash([]);
        boxes.push({ r, x1, x2, y });
      }
      // Labels last, stronger zones first; one that would overlap a label already drawn is left
      // out (the zone itself is still drawn). Broken zones carry no label: the faded dashed box and
      // the legend say what they are, and their labels crowded the live ones.
      ctx.font = `500 ${10 * vr}px Inter, system-ui, sans-serif`;
      const placed = [];
      boxes.sort((a, b) => a.r.rank - b.r.rank);
      for (const { r, x1, x2, y } of boxes) {
        if (!r.label) continue;
        const width = ctx.measureText(r.label).width;
        const lx = Math.max(x1 + 4 * hr, x2 - width - (r.x2 === null ? EDGE_GAP : 6) * hr);
        const box = { l: lx - 2 * hr, r: lx + width + 2 * hr, t: y + 2 * vr, b: y + 15 * vr };
        if (placed.some((p) => box.l < p.r && p.l < box.r && box.t < p.b && p.t < box.b)) continue;
        placed.push(box);
        ctx.fillStyle = r.text;
        ctx.fillText(r.label, lx, y + 12 * vr);
      }
    });
  }
}

class ZonesPrimitive {
  constructor() {
    this.zones = [];
    this.times = [];
    this.chartTf = 5;
    this.rects = [];
  }

  attached({ chart, series, requestUpdate }) {
    this.chart = chart;
    this.series = series;
    this.requestUpdate = requestUpdate;
  }

  detached() { this.chart = this.series = this.requestUpdate = null; }

  set(zones, times, chartTf) {
    this.zones = zones;
    this.times = times;
    this.chartTf = chartTf;
    this.requestUpdate?.();
  }

  // Bar times are sorted; map a time to its (possibly fractional) logical index.
  logical(t) {
    const times = this.times;
    if (!times.length) return null;
    let lo = 0, hi = times.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (times[mid] < t) lo = mid + 1; else hi = mid;
    }
    return lo;
  }

  updateAllViews() {
    if (!this.chart || !this.series) { this.rects = []; return; }
    const ts = this.chart.timeScale();
    this.rects = [];
    for (const z of this.zones) {
      const i1 = this.logical(snap(z.ob_time, this.chartTf) + IST_OFFSET);
      if (i1 === null) continue;
      const x1 = ts.logicalToCoordinate(i1);
      const x2 = z.broken_time ? ts.logicalToCoordinate(this.logical(snap(z.broken_time - 1, this.chartTf) + IST_OFFSET)) : null;
      const y1 = this.series.priceToCoordinate(z.top);
      const y2 = this.series.priceToCoordinate(z.bottom);
      if (x1 === null || y1 === null || y2 === null) continue;
      const broken = z.state === "broken";
      const base = broken ? COLORS.broken : COLORS[z.direction];
      const alpha = broken ? 0.05 : 0.06 + 0.12 * (z.score / 100);
      this.rects.push({
        x1, x2, y1, y2,
        fill: rgba(base, alpha),
        stroke: rgba(base, broken ? 0.35 : 0.6),
        text: broken ? INK.quiet : INK.label,
        lineWidth: z.tf > this.chartTf ? 1.5 : 1,
        dashed: broken || z.state === "partial",
        label: broken ? "" : `${z.tf}m · ${STATE_WORD[z.state] || z.state} · ${z.score}`,
        rank: 100 - z.score,
      });
    }
  }

  paneViews() {
    return [{ renderer: () => new ZonesRenderer(this.rects), zOrder: () => "bottom" }];
  }
}

export class ZoneChart {
  constructor(el) {
    this.chart = LWC.createChart(el, {
      autoSize: true,
      layout: { background: { color: "#12151b" }, textColor: INK.quiet, fontSize: 11,
        fontFamily: "Inter, system-ui, sans-serif" },
      grid: { vertLines: { color: "rgba(255,255,255,.035)" }, horzLines: { color: "rgba(255,255,255,.035)" } },
      rightPriceScale: { borderColor: "rgba(255,255,255,.08)", scaleMargins: { top: 0.08, bottom: 0.08 } },
      timeScale: { borderColor: "rgba(255,255,255,.08)", timeVisible: true, secondsVisible: false, rightOffset: 8 },
      crosshair: {
        mode: LWC.CrosshairMode.Normal,
        vertLine: { color: "rgba(231,234,240,.3)", labelBackgroundColor: "#252b36" },
        horzLine: { color: "rgba(231,234,240,.3)", labelBackgroundColor: "#252b36" },
      },
    });
    this.series = this.chart.addSeries(LWC.CandlestickSeries, {
      upColor: INK.up, downColor: INK.down, borderVisible: false,
      wickUpColor: INK.up, wickDownColor: INK.down,
    });
    this.zones = new ZonesPrimitive();
    this.series.attachPrimitive(this.zones);
    this.markers = LWC.createSeriesMarkers(this.series, []);
    this.priceLines = [];
    this.planLines = [];
    this.times = [];
    this.tf = 5;
    this.structure = null;
  }

  load(bars, tf) {
    this.tf = tf;
    const candles = bars.map(toCandle);
    this.times = candles.map((c) => c.time);
    this.series.setData(candles);
    this.chart.timeScale().scrollToRealTime();
  }

  update(bar) {
    const candle = toCandle(bar);
    const last = this.times[this.times.length - 1];
    if (last !== undefined && candle.time < last) return; // stale update
    if (candle.time !== last) this.times.push(candle.time);
    this.series.update(candle);
    this.zones.set(this.zones.zones, this.times, this.tf);
  }

  setStructure(frame, minScore, price) {
    this.structure = frame;
    this.zones.set(visibleZones(frame.zones, minScore, price), this.times, this.tf);
    this.drawLevels(frame.levels, price);
    this.drawMarkers(frame.breaks, frame.sweeps);
  }

  drawLevels(levels, price) {
    this.priceLines.forEach((line) => this.series.removePriceLine(line));
    const ref = price ?? levels[0]?.price ?? 0;
    const chosen = [...levels]
      .sort((a, b) => Math.abs(a.price - ref) - Math.abs(b.price - ref))
      .slice(0, MAX_LEVEL_LINES);
    this.priceLines = chosen.map((lv) => this.series.createPriceLine({
      price: lv.price,
      color: lv.side === "BSL" ? "rgba(242,54,69,.45)" : "rgba(34,171,148,.45)",
      lineWidth: 1,
      lineStyle: LWC.LineStyle.Dotted,
      axisLabelVisible: lv.source !== "swing",
      title: lv.source === "swing" ? "" : `${lv.source}${lv.count > 1 ? "×" + lv.count : ""}`,
    }));
  }

  /** Entry, stop and the 2R target of the current setup (the plan the backtest measured), on the chart itself.
   *  The next liquidity levels are already drawn as levels; they are context, not the exit. */
  setPlan(setup) {
    this.planLines.forEach((line) => this.series.removePriceLine(line));
    this.planLines = [];
    if (!setup || setup.entry == null || setup.stop == null) return;
    const line = (price, color, title, width = 2, style = LWC.LineStyle.Solid) => this.series.createPriceLine({
      price, color, lineWidth: width, lineStyle: style, axisLabelVisible: true, title,
    });
    this.planLines.push(line(setup.entry, INK.accent, "Entry"));
    this.planLines.push(line(setup.stop, INK.down, "Stop"));
    if (setup.target != null) this.planLines.push(line(setup.target, INK.up, "2R", 1, LWC.LineStyle.Dashed));
  }

  drawMarkers(breaks, sweeps) {
    const have = new Set(this.times);
    const marks = [];
    for (const b of breaks) {
      const time = b.t + IST_OFFSET;
      if (!have.has(time)) continue;
      const bull = b.direction === "bull";
      marks.push({ time, position: bull ? "aboveBar" : "belowBar", color: bull ? INK.up : INK.down,
                   shape: bull ? "arrowUp" : "arrowDown", text: b.kind });
    }
    for (const s of sweeps) {
      const time = s.t + IST_OFFSET;
      if (!have.has(time) || !MAJOR_SOURCES.has(s.source)) continue; // minor swing sweeps are noise
      const bull = s.direction === "bull";
      marks.push({ time, position: bull ? "belowBar" : "aboveBar", color: INK.sweep, shape: "circle",
                   text: `sweep ${s.source}` });
    }
    // Newest first; a marker that would overlap a newer one on the same side of the bars is left out.
    marks.sort((a, b) => b.time - a.time);
    const gap = MARKER_GAP_BARS * this.tf * 60;
    const kept = [];
    for (const m of marks) {
      if (kept.length >= MAX_MARKERS) break;
      if (kept.some((k) => k.position === m.position && Math.abs(k.time - m.time) < gap)) continue;
      kept.push(m);
    }
    this.markers.setMarkers(kept.reverse());
  }
}
