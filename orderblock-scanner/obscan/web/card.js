// The decision card: one stock's plan in the order a trader reads it.
// Side, grade, the action sentence, a price ladder (stop / zone / entry / price / targets),
// the checklist behind the grade and the numbers that matter for an options entry.
// An index gets a context card instead: what is moving it (points by sector and stock, breadth),
// direction, support and resistance, and why there is no plan.
// The layout is built once per stock/state; live numbers are patched in place every second,
// so buttons never disappear under a finger and nothing re-animates.
import { STATE_TEXT, esc, fmtPct, fmtPx } from "./market.js";
import { sparkPath, sparkZero, tweenNumber } from "./fx.js";

const GRADE_NOTE = "Grade from 13 months of NSE 1-minute data, 18,394 zone touches: A averaged +0.16R, "
  + "B +0.07R, C +0.02R per trade over random entries, before costs and option effects.";

let drvWin = "day"; // the index card's drivers window: "day" (vs previous close) or "15m"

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
    });
  }
  if (!t) {
    host._key = null;
    host.innerHTML = '<div class="empty">Tap a stock to see its plan.</div>';
    return;
  }
  const s = t.setup;
  const key = [t.symbol, s.bias, s.state, s.grade, s.zone?.id, s.support?.id, s.resistance?.id, s.targets.length, !!t.drivers,
    s.checks.map((c) => c.ok).join(), s.reasons.join()].join("|");
  if (host._key !== key) {
    const animate = host._symbol !== t.symbol;
    host.innerHTML = s.state === "index" ? indexShell(t, animate) : shell(t, animate);
    host._key = key;
    host._symbol = t.symbol;
  }
  fill(host, t, count);
}

function shell(t, animate) {
  const s = t.setup;
  const bull = s.bias === "bull";
  const side = s.bias === "neutral" ? "NO SIDE" : bull ? "BULLISH" : "BEARISH";
  const hasPlan = s.entry != null && s.stop != null;
  return `
    <div class="card ${s.bias}${animate ? " enter" : ""}">
      <div class="c-head">
        <div><b class="c-name">${esc(t.name)}</b><small>${esc(t.sector)}</small></div>
        <button class="icon c-close" type="button" data-close aria-label="close">✕</button>
      </div>
      <div class="c-price"><span class="num big" data-k="price"></span><span class="num" data-k="chg"></span>
        <small data-k="move"></small></div>
      <div class="c-tags"><span class="bias-tag ${s.bias}">${side}</span>
        ${s.grade !== "-" ? `<span class="grade g${s.grade}">Grade ${s.grade}</span>` : ""}
        <span class="state s-${s.state}">${STATE_TEXT[s.state] || ""}</span><small data-k="rank"></small></div>
      <small class="c-inidx" data-k="inidx"></small>
      <p class="c-action" data-k="action"></p>
      ${hasPlan ? '<div class="ladder" data-k="ladder"></div>' : ""}
      <div class="c-grid">
        ${hasPlan ? cell("Entry", "entry") + cell("Stop", "stop", "down") + cell("Target 1", "t1", "up")
          + cell("Target 2", "t2", "up") + cell("Risk : reward", "rr") + cell("Risk", "risk") : ""}
        ${cell("VWAP", "vwap")}${cell("Day range", "range")}
        ${cell("Zone", "zone")}${cell("Options", "opt")}
      </div>
      ${checks(s)}
      <div class="c-why">${s.reasons.map((r) => `<span>${esc(r)}</span>`).join("")}</div>
      <div class="c-spark"><small>Today from the open</small><svg viewBox="0 0 100 40" preserveAspectRatio="none">
        <line x1="0" x2="100" class="zero"/><path/></svg></div>
      <button class="primary c-chart" type="button" data-chart="${esc(t.symbol)}">Open chart with plan</button>
    </div>`;
}

function indexShell(t, animate) {
  const s = t.setup;
  const dir = s.bias === "bull" ? "UP" : s.bias === "bear" ? "DOWN" : "MIXED";
  return `
    <div class="card ${s.bias}${animate ? " enter" : ""}">
      <div class="c-head">
        <div><b class="c-name">${esc(t.name)}</b><small>${esc(t.full_name || "index")}</small></div>
        <button class="icon c-close" type="button" data-close aria-label="close">✕</button>
      </div>
      <div class="c-price"><span class="num big" data-k="price"></span><span class="num" data-k="chg"></span>
        <small data-k="move"></small></div>
      <div class="c-tags"><span class="bias-tag ${s.bias}">${dir}</span>
        <span class="state s-index">${STATE_TEXT.index}</span></div>
      <p class="c-action" data-k="action"></p>
      ${t.drivers ? driversShell(t) : ""}
      <div class="ladder" data-k="ladder"></div>
      <div class="c-grid">
        ${cell("Support", "sup", "up")}${cell("Resistance", "res", "down")}
        ${cell("Day range", "range")}${cell("Prev close", "pc")}
        ${cell("Structure", "struct")}${cell("Last event", "event")}
        ${t.moves_with?.length ? '<div class="cell wide"><small>Moves with (15-min correlation)</small><b class="num" data-k="mw"></b></div>' : ""}
      </div>
      <div class="c-checks"><div class="c-sub">Why no grade or trade plan</div>
        <small class="note">${esc(s.note || "")}</small></div>
      <div class="c-why">${s.reasons.map((r) => `<span>${esc(r)}</span>`).join("")}</div>
      <div class="c-spark"><small>Today from the open</small><svg viewBox="0 0 100 40" preserveAspectRatio="none">
        <line x1="0" x2="100" class="zero"/><path/></svg></div>
      <button class="primary c-chart" type="button" data-chart="${esc(t.symbol)}">Open chart</button>
    </div>`;
}

function driversShell(t) {
  return `
      <div class="drv">
        <div class="drv-head"><div class="c-sub">What's moving ${esc(t.name)}</div>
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

const DRIVERS_NOTE = "Points are exact arithmetic on fitted index weights: they explain the move so far, "
  + "not the next one. On 13 months of data, broad moves continued a little more than narrow ones, "
  + "but not reliably enough to trade on.";

function fillDrivers(set, t) {
  const all = t.drivers;
  if (!all) return;
  const d = all[drvWin] || all.day;
  set("drv-win", ["day", "15m"].map((w) => `<button type="button" data-win="${w}" class="${w === drvWin ? "on" : ""}">`
    + `${w === "day" ? "Today" : "15 min"}</button>`).join(""));
  const upW = Math.round(d.up_weight * 100);
  set("drv-bar", `<i class="up" style="width:${upW}%"></i><i class="down" style="width:${100 - upW}%"></i>`);
  set("drv-b", `${d.up} up · ${d.down} down · <b>${upW}%</b> of weight rising`);
  const top = Math.max(1e-9, ...d.sectors.map((r) => Math.abs(r.points)));
  set("drv-sec", d.sectors.map((r) => {
    const w = (Math.abs(r.points) / top * 50).toFixed(1);
    const pos = r.points >= 0;
    return `<div class="sec-row"><span>${esc(r.sector)}</span><div class="dbar"><i class="${pos ? "up" : "down"}"
      style="${pos ? "left:50%" : `left:${(50 - w).toFixed(1)}%`};width:${w}%"></i></div>
      <b class="num ${pos ? "up" : "down"}">${fmtPts(r.points)}</b></div>`;
  }).join("") || '<small class="note">Waiting for member prices.</small>');
  const row = (r) => `<li ${r.watched ? `data-sym="${esc(r.symbol)}"` : ""} class="${r.watched ? "tap" : ""}">
    <b>${esc(r.symbol)}</b><small>${fmtPct(r.pct)} · ${(r.weight * 100).toFixed(1)}%</small>
    <span class="num ${r.points >= 0 ? "up" : "down"}">${fmtPts(r.points)}</span></li>`;
  set("drv-add", d.adding.map(row).join("") || "<li class=\"none\">—</li>");
  set("drv-drag", d.dragging.map(row).join("") || "<li class=\"none\">—</li>");
  const explain = d.actual != null ? `Members explain ${fmtPts(d.points)} of ${fmtPts(d.actual)} pts`
    : `Members add up to ${fmtPts(d.points)} pts`;
  const cover = d.coverage < 0.9 ? ` · prices for ${Math.round(d.coverage * 100)}% of the weight so far` : "";
  const push = d.points < 0 ? "pulling it down" : "lifting it";
  set("drv-foot", `${explain} · the top 3 carry ${Math.round(d.concentration * 100)}% of the points ${push}${cover}. `
    + `Weights fitted to ${esc(all.fitted)} (R² ${all.r2.toFixed(3)}). ${DRIVERS_NOTE}`);
}

const fmtPts = (p) => (p == null ? "—" : `${p >= 0 ? "+" : "−"}${Math.abs(p).toFixed(1)}`);

function inIndexText(t) {
  const rows = t.in_index || [];
  if (!rows.length) return "";
  const parts = rows.slice(0, 3).map((r) => `${esc(r.index)} ${(r.weight * 100).toFixed(1)}%`);
  const first = rows[0];
  const pts = first.points ? ` · <span class="${first.points >= 0 ? "up" : "down"}">${fmtPts(first.points)} pts</span> `
    + `to ${esc(first.index)} today` : "";
  return `Weight in ${parts.join(" · ")}${pts}`;
}

const cell = (label, k, cls = "") => `<div class="cell"><small>${label}</small><b class="num ${cls}" data-k="${k}"></b></div>`;

function fill(host, t, count) {
  const s = t.setup;
  const set = (k, html) => { const el = host.querySelector(`[data-k="${k}"]`); if (el && el._h !== html) { el.innerHTML = html; el._h = html; } };
  const priceEl = host.querySelector('[data-k="price"]');
  if (priceEl) tweenNumber(priceEl, t.price, fmtPx);
  set("chg", fmtPct(t.chg));
  host.querySelector('[data-k="chg"]')?.setAttribute("class", `num ${t.chg >= 0 ? "up" : "down"}`);
  set("move", t.move == null ? "" : `${fmtPct(t.move)} from open`);
  set("rank", t.rank ? `#${t.rank} of ${count} by strength` : "");
  set("action", esc(s.action));
  set("inidx", inIndexText(t));
  set("entry", fmtPx(s.entry));
  set("stop", fmtPx(s.stop));
  set("t1", fmtPx(s.targets[0]));
  set("t2", fmtPx(s.targets[1]));
  set("rr", s.rr ? `1 : ${s.rr.toFixed(1)}` : "—");
  set("risk", riskPct(s, t.price));
  const vwapWord = t.above_vwap == null ? "" : t.above_vwap ? "above" : "below";
  set("vwap", `${fmtPx(t.vwap)} <small>${vwapWord}</small>`);
  set("range", `${fmtPx(t.low)} – ${fmtPx(t.high)}`);
  set("zone", s.zone ? `${s.zone.tf}m · score ${s.zone.score} · ${esc(s.zone.state)}` : "—");
  set("opt", s.bias === "neutral" ? "wait" : s.bias === "bull" ? "calls (CE)" : "puts (PE)");
  if (s.state === "index") {
    set("sup", zoneText(s.support, t.price));
    set("res", zoneText(s.resistance, t.price));
    set("pc", fmtPx(t.prev_close));
    set("struct", Object.entries(t.trends).map(([tf, v]) => `${tf}m ${esc(v)}`).join(" · "));
    set("event", t.sweep ? `sweep ${esc(t.sweep.source)}` : t.brk
      ? `${esc(t.brk.kind)} ${t.brk.direction === "bull" ? "↑" : "↓"}` : "—");
    set("ladder", indexLadder(t));
    set("mw", (t.moves_with || []).map((m) => `${esc(m.index)} <small>${m.corr.toFixed(2)}</small>`).join(" · "));
    fillDrivers(set, t);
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

function riskPct(s, price) {
  if (s.entry == null || s.stop == null || !price) return "—";
  return `${(Math.abs(s.entry - s.stop) / price * 100).toFixed(2)}% of price`;
}

function checks(s) {
  if (!s.checks.length) return "";
  const rows = s.checks.map((c) => {
    const mark = c.ok === null ? "·" : c.ok ? "✓" : "✕";
    return `<li class="${c.ok === null ? "na" : c.ok ? "ok" : "no"}"><i>${mark}</i>${esc(c.label)}</li>`;
  }).join("");
  return `<div class="c-checks"><div class="c-sub">Why grade ${s.grade}</div><ul>${rows}</ul>
    <small class="note">${GRADE_NOTE}</small></div>`;
}

/** A vertical price ladder: where price sits between stop, zone, entry and targets. */
function ladder(t) {
  const s = t.setup;
  if (s.entry == null || s.stop == null || t.price == null) return "";
  return ladderHtml([
    { p: s.stop, label: "stop", cls: "stop" },
    { p: s.entry, label: "entry", cls: "entry" },
    { p: t.price, label: "now", cls: "now" },
    ...s.targets.map((p, i) => ({ p, label: `T${i + 1}`, cls: "tgt" })),
  ], s.zone ? [s.zone] : []);
}

/** For an index: price between the nearest support and resistance zones. */
function indexLadder(t) {
  const s = t.setup;
  if (t.price == null || (!s.support && !s.resistance)) return "";
  const marks = [{ p: t.price, label: "now", cls: "now" }];
  if (s.resistance) marks.push({ p: s.resistance.bottom, label: "resistance", cls: "stop" });
  if (s.support) marks.push({ p: s.support.top, label: "support", cls: "tgt" });
  return ladderHtml(marks, [s.support, s.resistance].filter(Boolean));
}

function ladderHtml(marks, zones) {
  const prices = [...marks.map((m) => m.p), ...zones.flatMap((z) => [z.top, z.bottom])].filter((p) => p != null);
  const lo = Math.min(...prices);
  const hi = Math.max(...prices);
  const pos = (p) => (hi === lo ? 50 : ((p - lo) / (hi - lo)) * 100).toFixed(1);
  const bands = zones.map((z) => `<div class="l-zone ${z.direction}" style="bottom:${pos(z.bottom)}%;
    height:${Math.max(2, pos(z.top) - pos(z.bottom))}%"></div>`).join("");
  const ticks = marks.map((m) => `<div class="l-mark ${m.cls}" style="bottom:${pos(m.p)}%">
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
