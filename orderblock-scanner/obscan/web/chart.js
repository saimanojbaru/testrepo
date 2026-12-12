// Candles + order-block rectangles + liquidity lines + structure markers.
// Lightweight Charts plots UTC, so times are shifted by +05:30 to read as IST on the axis.
const LWC = window.LightweightCharts;
export const IST_OFFSET = 19800;
const SESSION_ANCHOR = 13500; // 09:15 IST in seconds after 00:00 UTC
const COLORS = {
  bull: [38, 166, 154],
  bear: [239, 83, 80],
  broken: [125, 135, 148],
};
const STATE_GLYPH = { fresh: "★", tested: "T", partial: "½", broken: "✕" };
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
        ctx.font = `${11 * vr}px system-ui, sans-serif`;
        ctx.fillStyle = r.text;
        const width = ctx.measureText(r.label).width;
        ctx.fillText(r.label, Math.max(x1 + 4 * hr, x2 - width - 6 * hr), y + 12 * vr);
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
      const alpha = broken ? 0.08 : 0.08 + 0.22 * (z.score / 100);
      this.rects.push({
        x1, x2, y1, y2,
        fill: rgba(base, alpha),
        stroke: rgba(base, broken ? 0.5 : 0.85),
        text: rgba(base, 1),
        lineWidth: z.tf > this.chartTf ? 2 : 1,
        dashed: broken || z.state === "partial",
        label: `${z.tf}m ${STATE_GLYPH[z.state] || ""} ${z.score}`,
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
      layout: { background: { color: "#151a21" }, textColor: "#9aa4b1", fontSize: 11 },
      grid: { vertLines: { color: "#1b212a" }, horzLines: { color: "#1b212a" } },
      rightPriceScale: { borderColor: "#242b35" },
      timeScale: { borderColor: "#242b35", timeVisible: true, secondsVisible: false, rightOffset: 8 },
      crosshair: { mode: LWC.CrosshairMode.Normal },
    });
    this.series = this.chart.addSeries(LWC.CandlestickSeries, {
      upColor: "#26a69a", downColor: "#ef5350", borderVisible: false,
      wickUpColor: "#26a69a", wickDownColor: "#ef5350",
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
      color: lv.side === "BSL" ? "rgba(239,83,80,.55)" : "rgba(38,166,154,.55)",
      lineWidth: lv.source === "swing" ? 1 : 2,
      lineStyle: LWC.LineStyle.Dotted,
      axisLabelVisible: lv.source !== "swing",
      title: lv.source === "swing" ? "" : `${lv.source}${lv.count > 1 ? "×" + lv.count : ""}`,
    }));
  }

  /** Entry, stop and targets of the current setup, so the plan sits on the chart itself. */
  setPlan(setup) {
    this.planLines.forEach((line) => this.series.removePriceLine(line));
    this.planLines = [];
    if (!setup || setup.entry == null || setup.stop == null) return;
    const line = (price, color, title, style = LWC.LineStyle.Dashed) => this.series.createPriceLine({
      price, color, lineWidth: 2, lineStyle: style, axisLabelVisible: true, title,
    });
    this.planLines.push(line(setup.entry, "#5b9cf5", "entry"));
    this.planLines.push(line(setup.stop, "#ef5350", "stop"));
    setup.targets.forEach((t, i) => this.planLines.push(line(t, "#26a69a", `T${i + 1}`, LWC.LineStyle.LargeDashed)));
  }

  drawMarkers(breaks, sweeps) {
    const have = new Set(this.times);
    const marks = [];
    for (const b of breaks) {
      const time = b.t + IST_OFFSET;
      if (!have.has(time)) continue;
      const bull = b.direction === "bull";
      marks.push({ time, position: bull ? "aboveBar" : "belowBar", color: bull ? "#26a69a" : "#ef5350",
                   shape: bull ? "arrowUp" : "arrowDown", text: b.kind });
    }
    for (const s of sweeps) {
      const time = s.t + IST_OFFSET;
      if (!have.has(time) || !MAJOR_SOURCES.has(s.source)) continue; // minor swing sweeps are noise
      const bull = s.direction === "bull";
      marks.push({ time, position: bull ? "belowBar" : "aboveBar", color: "#f0b429", shape: "circle",
                   text: `sweep ${s.source}` });
    }
    marks.sort((a, b) => a.time - b.time);
    this.markers.setMarkers(marks);
  }
}
