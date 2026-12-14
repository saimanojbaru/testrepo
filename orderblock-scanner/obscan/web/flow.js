// The Flow tab: where today's money is going, what it does to each index, and which option strikes
// have liquidity. Description only: nothing here feeds an alert, a grade or the forward test, no row
// has a buy or sell button, and a row opens the stock's existing card. Every number says how fresh
// it is (live, quotes every 30 s, or daily closes) and the estimated ones say "est.".
import { esc, fmtPx } from "./market.js";
import { api, errorText } from "./transport.js";

const FLOW_POLL_MS = 10000;      // the tab's numbers: computed in memory from the live feed
const CHAIN_POLL_MS = 30000;     // option quotes: one broker request per refresh, like the option watch
const HOLD_MS = 4000;            // rows never move under a finger
const INDEX_ORDER = ["NIFTY", "SENSEX", "BANKNIFTY", "BANKEX", "FINNIFTY", "MIDCPNIFTY"];
const SORTS = { value: "value_cr", rvol: "rvol", delta: "delta", heavy: "heavy_cr", vwap: "vwap_dist" };
const COVERAGE_WARN = 0.9;
const LAKH = 1e5;
const VOL_BANDS = [["calm", 25], ["normal", 50], ["elevated", 15], ["stressed", 10]];  // percentile widths
const ACTIVE_RVOL = 1.5;         // the brief's thresholds (obscan/flow.py), shown in the table's note
const ACTIVE_DELTA = 0.25;
const ROWS_SHOWN = 15;           // the table opens on the top 15 by the chosen column; "Show all" lists the rest

const minus = (s) => s.replace(/^-/, "−");
const signed = (v, d = 2) => (v == null ? "—" : minus(`${v > 0 ? "+" : ""}${Number(v).toFixed(d)}`));
const pts = (v) => (v == null ? "—" : minus(`${v >= 0 ? "+" : ""}${Number(v).toFixed(1)}`));
const tone = (v) => (v == null || Math.abs(v) < 1e-9 ? "" : v > 0 ? "up" : "down");
const crore = (v) => (v == null ? "—" : Number(v).toLocaleString("en-IN",
  v >= 100 ? { maximumFractionDigits: 0 } : { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
const lakh = (v) => (v == null ? "—" : Math.abs(v) >= LAKH ? `${(v / LAKH).toFixed(1)} L` : Number(v).toLocaleString("en-IN"));
const lakhChg = (v) => (v == null ? "" : minus(Math.abs(v) >= 1000 ? `${v > 0 ? "+" : ""}${(v / LAKH).toFixed(2)} L`
  : `${v > 0 ? "+" : ""}${Number(v).toLocaleString("en-IN")}`));
const strike = (v) => Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 });
const clock = (ts) => new Date((ts + 19800) * 1000).toISOString().slice(11, 19);
const src = (text, live = false) => `<span class="src${live ? " live" : ""}">${text}</span>`;

/** The option levels of one underlying (shared with the index card): walls, max pain, the straddle, and
 * calls and puts around the money as open-interest bars either side of the strike. No entry, no exit. */
export function chainHtml(v) {
  const w = v.walls;
  const sum = [];
  if (w.call != null) sum.push(`<div><small>Call wall</small><b class="num">${strike(w.call)}</b><small>OI ${lakh(w.call_oi)}</small></div>`);
  if (w.put != null) sum.push(`<div><small>Put wall</small><b class="num">${strike(w.put)}</b><small>OI ${lakh(w.put_oi)}</small></div>`);
  if (v.max_pain != null) sum.push(`<div><small>Max pain</small><b class="num">${strike(v.max_pain)}</b><small>of ${v.strikes_read} strikes</small></div>`);
  if (v.straddle) sum.push(`<div><small>Straddle ${strike(v.straddle.strike)}</small><b class="num">±${v.straddle.move_pct.toFixed(2)}%</b>`
    + `<small>${fmtPx(v.straddle.price)} to expiry</small></div>`);
  const rows = new Map();
  for (const r of v.rows) {
    if (!rows.has(r.strike)) rows.set(r.strike, {});
    rows.get(r.strike)[r.kind] = r;
  }
  const top = Math.max(1, ...v.rows.map((r) => r.oi || 0));
  const fresh = (r) => r.oi_since != null && r.oi_since < v.priced_at;
  const side = (r, kind) => {
    if (!r) return `<div class="oc-cell ${kind}"><small class="muted">no quote</small></div>`;
    const flags = r.flags.map((f) => `<i class="oc-flag ${f}">${f}</i>`).join("");
    const width = ((r.oi || 0) / top * 100).toFixed(1);
    // A label stays with its value (no-break space): a narrow card wraps only between the parts.
    const detail = [r.iv != null ? `IV ${r.iv.toFixed(0)}%` : "IV —",
      r.spread_pct != null ? `spr ${r.spread_pct.toFixed(1)}%` : "no bid/ask",
      r.gamma_1pct != null ? `γ ${r.gamma_1pct.toFixed(2)}` : ""].filter(Boolean).join(" · ");
    return `<div class="oc-cell ${kind}${r.flags.includes("wall") ? " wall" : ""}${r.liquidity === "thin" ? " thin" : ""}">
      <div class="oc-bar"><i style="width:${width}%"></i></div>
      <div class="oc-oi num"><b>${lakh(r.oi)}</b>${fresh(r) ? `<small>${lakhChg(r.oi_chg)}</small>` : ""}${flags}</div>
      <small class="oc-d num">${detail}</small></div>`;
  };
  const body = [...rows.entries()].sort((a, b) => a[0] - b[0]).map(([k, s]) => `
    <div class="oc-row${k === v.atm ? " atm" : ""}">${side(s.CE, "ce")}<div class="oc-k num">${strike(k)}${k === v.atm ? "<small>ATM</small>" : ""}</div>${side(s.PE, "pe")}</div>`).join("");
  const since = v.rows.map((r) => r.oi_since).filter((t) => t != null && t < v.priced_at);
  const sinceText = since.length ? `OI change since ${clock(Math.min(...since)).slice(0, 5)}, this app's first read today.`
    : "OI change shows from the next read: this is the app's first read of these contracts today.";
  const pin = v.pin ? `<div class="notice warn"><svg class="ico"><use href="#i-clock"/></svg><span>Expiry today: ${strike(v.pin.strike)}
    holds ${Math.round(v.pin.oi_share * 100)}% of the nearby open interest, ${signed(v.pin.distance_pct)}% away. Gamma is
    extreme: small moves swing premiums.</span></div>` : "";
  return `<div class="oc-sum">${sum.join("")}</div>${pin}
    <div class="oc" role="table" aria-label="${esc(v.symbol)} options around the money">
      <div class="oc-row oc-h"><small>Calls · open interest</small><small>Strike</small><small>Puts · open interest</small></div>
      ${body}</div>
    <small class="note">${v.practice ? "<b>Practice prices and open interest, made up.</b> " : ""}Expiry ${esc(v.expiry)}${v.expiry_today
      ? " (today)" : ""}, spot ${fmtPx(v.spot)}. ${sinceText} Bars: open interest against the largest shown; spr: the
      bid-ask spread in % of the price; γ: how far delta moves on a 1% move in the underlying. ${esc(v.note)}</small>`;
}

export class FlowView {
  /**
   * @param {HTMLElement} host
   * @param {{onPick: (s: string) => void, onHealth: () => void, canPick: (s: string) => boolean}} handlers
   */
  constructor(host, { onPick, onHealth, canPick }) {
    this.host = host;
    this.onPick = onPick;
    this.onHealth = onHealth;
    this.canPick = canPick;
    this.data = null;
    this.error = null;
    this.index = "NIFTY";
    this.sort = "value";
    this.asc = false;
    this.filter = "all";
    this.sector = null;
    this.showAll = false;
    this.chain = null;
    this.chainError = null;
    this.chainLoading = false;
    this.visible = false;
    this.timers = [];
    this.holdUntil = 0;
    this.cache = new Map();
    host.innerHTML = SHELL;
    const hold = () => { this.holdUntil = performance.now() + HOLD_MS; };
    host.addEventListener("pointerdown", hold, { passive: true });
    host.addEventListener("scroll", hold, { passive: true });
    host.addEventListener("click", (e) => this.click(e));
    document.addEventListener("visibilitychange", () => { if (!document.hidden && this.visible) this.refresh(); });
  }

  setVisible(on) {
    if (on === this.visible) return;
    this.visible = on;
    this.timers.forEach(clearInterval);
    this.timers = [];
    if (!on) return;
    this.refresh();
    this.refreshChain();
    this.timers = [setInterval(() => this.refresh(), FLOW_POLL_MS), setInterval(() => this.refreshChain(), CHAIN_POLL_MS)];
  }

  async refresh() {
    if (document.hidden) return;
    const res = await api("GET", "/api/flow");
    if (res.ok) {
      this.data = res.body;
      this.error = null;
    } else {
      this.error = errorText(res);
    }
    this.paint();
  }

  async refreshChain() {
    if (document.hidden || this.chainLoading) return;
    const symbol = this.index;
    this.chainLoading = true;
    this.paintChain();
    const res = await api("GET", `/api/flow/chain/${encodeURIComponent(symbol)}`);
    this.chainLoading = false;
    if (symbol !== this.index) { this.refreshChain(); return; }  // the index changed while quotes were read
    if (res.ok) {
      this.chain = res.body;
      this.chainError = null;
    } else {
      this.chain = null;
      this.chainError = res.status === 404 ? `${symbol} is not on your watchlist: add it in Settings to read its options.`
        : errorText(res);
    }
    this.paintChain();
  }

  click(e) {
    const t = e.target;
    const sort = t.closest("[data-fsort]")?.dataset.fsort;
    if (sort) {
      this.asc = sort === this.sort ? !this.asc : false;
      this.sort = sort;
      this.paint(true);
      return;
    }
    if (t.closest("[data-fall]")) { this.showAll = !this.showAll; this.paint(true); return; }
    const filter = t.closest("[data-ffilter]")?.dataset.ffilter;
    if (filter) {
      this.filter = filter;
      if (filter !== "sector") this.sector = null;
      this.paint(true);
      return;
    }
    const sector = t.closest("[data-fsector]")?.dataset.fsector;
    if (sector) {
      this.sector = sector === this.sector ? null : sector;
      this.paint(true);
      return;
    }
    const index = t.closest("[data-findex]")?.dataset.findex;
    if (index && index !== this.index) {
      this.index = index;
      this.chain = null;
      this.chainError = null;
      this.paint(true);
      this.refreshChain();
      return;
    }
    if (t.closest("[data-fchain]")) { this.refreshChain(); return; }
    const go = t.closest("[data-go]")?.dataset.go;
    if (go === "health") { this.onHealth(); return; }
    if (go === "vol") {
      const vol = this.host.querySelector('[data-k="vol"]');
      vol.scrollIntoView({ behavior: "smooth", block: "center" });
      vol.classList.remove("ping");
      void vol.offsetWidth;  // restart the highlight
      vol.classList.add("ping");
      return;
    }
    const symbol = go || t.closest("[data-fsym]")?.dataset.fsym;
    if (symbol) this.onPick(symbol);
  }

  set(key, html) {
    if (this.cache.get(key) === html) return;
    const el = this.host.querySelector(`[data-k="${key}"]`);
    if (!el) return;
    el.innerHTML = html;
    this.cache.set(key, html);
  }

  paint(force = false) {
    if (!force && performance.now() < this.holdUntil) {  // try again once the finger is off
      clearTimeout(this.retry);
      this.retry = setTimeout(() => this.paint(), HOLD_MS);
      return;
    }
    const d = this.data;
    if (!d) {
      this.set("stocks", `<div class="empty">${this.error ? esc(this.error) : "Reading today's flow…"}</div>`);
      return;
    }
    const indices = INDEX_ORDER.filter((i) => d.indices[i]);
    if (indices.length && !indices.includes(this.index)) this.index = indices[0];
    this.set("src", this.sourcesHtml(d));
    this.set("vol", this.volHtml(d.volatility));
    this.paintStocks(d);
    this.set("idx-sel", indices.map((i) => `<button type="button" class="chip${i === this.index ? " on" : ""}" data-findex="${i}">`
      + `<b>${i}</b>${d.indices[i].level != null ? `<span class="c-pct ${tone(d.indices[i].actual)}">${pts(d.indices[i].actual)}</span>` : ""}`
      + "</button>").join("") || '<small class="note">No index has member prices yet.</small>');
    this.set("impact", d.indices[this.index] ? this.impactHtml(d.indices[this.index]) : "");
    this.set("risk", this.riskHtml(d.risk));
    this.set("note", esc(d.note));
    this.paintChain();
  }

  sourcesHtml(d) {
    const v = d.volatility;
    const exchange = d.stocks.some((s) => s.value_source === "exchange");
    return [src("Prices live", true), src(`Value: ${exchange ? "exchange" : "1-min bars"}, live`, true),
      src("Rel vol: last 5 sessions"), src("Options: every 30 s"),
      src(v.live ? "VIX live · rank: daily" : `VIX: close ${esc(v.as_of)}`, v.live)].join("");
  }

  volHtml(v) {
    let left = 0;
    const bands = VOL_BANDS.map(([name, width]) => {
      const html = `<i class="vb-${name}${name === v.state ? " on" : ""}" style="left:${left}%;width:${width}%"></i>`;
      left += width;
      return html;
    }).join("");
    const range = v.nifty_range != null ? ` · NIFTY's range today ${v.nifty_range.toFixed(2)}% (median ${v.nifty_median_range.toFixed(2)}%)` : "";
    const chg = v.chg_pct != null ? ` <span class="${tone(v.chg_pct)}">${signed(v.chg_pct)}%</span>` : "";
    return `<span class="fv-top"><b>India VIX <span class="num">${v.vix.toFixed(2)}</span>${chg}</b>
        <span class="tag fv-state">${esc(v.state)}</span>
        <small>above ${v.pct}% of the last ${v.sessions} closes${range}</small></span>
      <span class="fv-bar" aria-hidden="true">${bands}<b style="left:${Math.min(99.5, Math.max(0.5, v.pct))}%"></b></span>
      <small class="fv-note">What NIFTY options cost for the next 30 days, against the last year's closes (${esc(v.first)} to
        ${esc(v.last)}). A description, not a risk-on/off call; the quartile cut-offs are a convention. India has no
        three-month VIX to compare against.</small>`;
  }

  rowsFor(d) {
    const core = new Set(d.core || []);
    let rows = d.stocks;
    if (this.filter === "core") rows = rows.filter((r) => core.has(r.symbol));
    if (this.filter === "active") rows = rows.filter((r) => r.active);
    if (this.filter === "sector" && this.sector) rows = rows.filter((r) => r.sector === this.sector);
    const key = SORTS[this.sort];
    const dir = this.asc ? 1 : -1;
    return [...rows].sort((a, b) => {
      const x = a[key];
      const y = b[key];
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      return (x - y) * dir;
    });
  }

  paintStocks(d) {
    const rows = this.rowsFor(d);
    const active = d.stocks.filter((r) => r.active).length;
    const sectors = [...new Set(d.stocks.map((r) => r.sector))].sort();
    this.set("st-filter", [["all", "All"], ["core", "Core"], ["active", `Active ${active}`], ["sector", "Sector"]]
      .map(([k, label]) => `<button type="button" data-ffilter="${k}" class="${k === this.filter ? "on" : ""}">${label}</button>`).join(""));
    this.set("st-sectors", this.filter === "sector" ? sectors.map((s) => `<button type="button" class="chip${s === this.sector ? " on" : ""}" `
      + `data-fsector="${esc(s)}"><b>${esc(s)}</b></button>`).join("") : "");
    const head = [["value", "Value", "₹ cr"], ["rvol", "Rel vol", "× usual"], ["delta", "Delta", "est."],
      ["heavy", "Heavy", "₹ cr est."], ["vwap", "VWAP", "% away"]]
      .map(([k, label, unit]) => `<button type="button" data-fsort="${k}" class="fs-h r${k === this.sort ? " on" : ""}"
        aria-sort="${k === this.sort ? (this.asc ? "ascending" : "descending") : "none"}">`
        + `${label}${k === this.sort ? (this.asc ? " ▴" : " ▾") : ""}<small>${unit}</small></button>`).join("");
    const empty = this.filter === "core" && !(d.core || []).length
      ? "No core symbols yet: add them in Settings, Notifications."
      : d.stocks.length ? "No stock matches this filter." : "No stocks on the watchlist (indices have no traded volume).";
    const shown = this.showAll ? rows : rows.slice(0, ROWS_SHOWN);
    const body = shown.map((r) => {
      const rv = r.rvol == null ? `<span class="muted" title="needs 3 past sessions">—</span>`
        : `<span class="${r.rvol > ACTIVE_RVOL ? "hi" : ""}">${r.rvol.toFixed(1)}×</span>`;
      const heavy = r.heavy_minutes ? `<span class="${tone(r.heavy_cr)}" title="${r.heavy_minutes} heavy minute(s)">${signed(r.heavy_cr, 1)}</span>`
        : '<span class="muted">0</span>';
      return `<button type="button" class="fs-row${r.active ? " active" : ""}" data-fsym="${esc(r.symbol)}">
        <span class="fs-name"><b>${esc(r.symbol)}</b>${r.active ? '<i class="fs-act">active</i>' : ""}<small>${esc(r.sector)}</small></span>
        <span class="r num">${crore(r.value_cr)}</span><span class="r num">${rv}</span>
        <span class="r num ${tone(r.delta)}">${signed(r.delta)}</span><span class="r num">${heavy}</span>
        <span class="r num ${tone(r.vwap_dist)}">${r.vwap_dist == null ? "—" : `${signed(r.vwap_dist)}%`}</span></button>`;
    }).join("");
    const more = rows.length > ROWS_SHOWN ? `<button type="button" class="fs-more" data-fall>${this.showAll
      ? `Show the top ${ROWS_SHOWN}` : `Show all ${rows.length}`}</button>` : "";
    this.set("stocks", `<div class="fs-row fs-head"><span>Stock</span>${head}</div>${body || `<div class="empty">${empty}</div>`}${more}`);
    this.set("st-sub", `${d.stocks.length} stocks · ${active} active`);
    this.set("act-test", esc(d.active_test || ""));
    this.set("rv-test", esc(d.rvol_test || ""));
  }

  impactHtml(x) {
    const move = x.actual != null ? x.actual : x.points;
    const pct = x.level != null && x.level - move ? ` <small>${signed(move / (x.level - move) * 100)}%</small>` : "";
    const scale = Math.max(1e-9, Math.abs(x.top_points), Math.abs(x.rest_points));
    const bar = (label, v) => {
      const w = (Math.abs(v) / scale * 50).toFixed(1);
      return `<div class="sec-row"><span>${label}</span><div class="dbar"><i class="${v >= 0 ? "up" : "down"}"
        style="${v >= 0 ? "left:50%" : `left:${(50 - w).toFixed(1)}%`};width:${w}%"></i></div><b class="${tone(v)}">${pts(v)}</b></div>`;
    };
    const rest = x.up + x.down + x.flat - x.top.length;
    const members = x.top.map((m) => `<li${this.canPick(m.symbol) ? ` data-fsym="${esc(m.symbol)}" class="tap"` : ""}><b>${esc(m.symbol)}</b>
      <small>${signed(m.pct)}%</small><span class="${tone(m.points)}">${pts(m.points)}</span></li>`).join("");
    const sScale = Math.max(1e-9, ...x.sectors.map((s) => Math.abs(s.day)));
    const sectors = x.sectors.map((s) => {
      const w = (Math.abs(s.day) / sScale * 50).toFixed(1);
      return `<div class="fx-sec"><span>${esc(s.sector)}</span><div class="dbar"><i class="${s.day >= 0 ? "up" : "down"}"
        style="${s.day >= 0 ? "left:50%" : `left:${(50 - w).toFixed(1)}%`};width:${w}%"></i></div>
        <b class="num ${tone(s.day)}">${pts(s.day)}</b><b class="num ${tone(s.hour)}">${pts(s.hour)}</b><b class="num ${tone(s.m15)}">${pts(s.m15)}</b></div>`;
    }).join("");
    const valueBreadth = x.value_breadth == null ? "—" : `${Math.round(x.value_breadth * 100)}%`;
    const cover = x.coverage < COVERAGE_WARN ? ` Prices for ${Math.round(x.coverage * 100)}% of the index weight so far.` : "";
    const explained = x.actual != null ? `Members add up to ${pts(x.points)} of the index's ${pts(x.actual)} pts.` : `Members add up to ${pts(x.points)} pts.`;
    return `<div class="fx-head"><b>${esc(x.index)}</b><span class="num ${tone(move)}">${pts(move)} pts</span>${pct}
        ${src("live", true)}</div>
      <div class="fx-split">${bar(`Top ${x.top.length}`, x.top_points)}${bar(`Other ${Math.max(0, rest)}`, x.rest_points)}</div>
      <ul class="fx-top">${members}</ul>
      <div class="kv">
        <div><small>Traded value rising</small><b class="num">${valueBreadth} <small>of members' value</small></b></div>
        <div><small>Weight rising</small><b class="num">${Math.round(x.up_weight * 100)}% <small>${x.up} up · ${x.down} down</small></b></div>
        <div class="wide"><small>Top 3 share of the points</small><b class="num">${Math.round(x.concentration * 100)}%
          <small>${x.concentration >= 0.5 ? "a narrow move: a few stocks made it" : "a broad move"}</small></b></div>
      </div>
      <div class="fx-secs"><div class="fx-sec fx-sec-h"><span>Sector pts</span><span></span><small>Today</small><small>1 h</small><small>15 min</small></div>
        ${sectors || '<small class="note">Waiting for member prices.</small>'}</div>
      <small class="note">${explained}${cover} First-order estimates on weights fitted to ${esc(x.fitted)}
        (R² ${x.r2.toFixed(3)}), all else unchanged. Value breadth covers members with traded value
        (${Math.round(x.value_coverage * 100)}% of the weight). Breadth and concentration were tested as predictors of the
        next move and failed: a narrow or a broad move explains the day so far, it does not forecast the next one.</small>`;
  }

  riskHtml(items) {
    return items.map((i) => {
      const go = i.go ? ` data-go="${esc(i.go)}"` : "";
      const who = i.symbols?.length && i.key !== "stale" ? `<small>${i.symbols.slice(0, 3).map(esc).join(", ")}</small>` : "";
      const icon = i.warn ? "alert" : "check";
      return `<button type="button" class="risk${i.warn ? " warn" : ""}"${go}${i.go ? "" : " disabled"}>`
        + `<svg class="ico"><use href="#i-${icon}"/></svg><span>${esc(i.text)}</span>${who}</button>`;
    }).join("");
  }

  paintChain() {
    const name = this.index;
    const read = this.chainLoading ? "reading…" : this.chain ? `read ${clock(this.chain.priced_at)}` : "";
    this.set("ch-sub", `${esc(name)} · quotes every 30 s · ${read}`);
    if (this.chainError) {
      this.set("chain", `<div class="empty">${esc(this.chainError)}</div>`);
      return;
    }
    if (!this.chain) {
      this.set("chain", `<div class="empty">${this.chainLoading ? "Reading option quotes…" : "No option quotes yet."}</div>`);
      return;
    }
    this.set("chain", chainHtml(this.chain));
  }
}

const SHELL = `
  <div class="flow-head"><h2>Flow</h2><small>where today's money is going · a description, not a signal</small></div>
  <div class="f-src" data-k="src"></div>
  <button type="button" class="f-vol" data-k="vol" data-go="vol" aria-label="volatility"></button>
  <div class="block">
    <div class="block-head"><h2>Stocks</h2><small data-k="st-sub"></small><span class="src live">live</span></div>
    <div class="f-filter"><div class="seg" data-k="st-filter"></div></div>
    <div class="chips" data-k="st-sectors"></div>
    <div class="fs" data-k="stocks" role="table" aria-label="stocks by traded value"></div>
    <small class="note">Tap a stock for its card. Relative volume: today so far against the median of the last five
      sessions by the same minute. <b data-k="rv-test"></b> Delta (est.): buy minus sell volume over all volume today,
      split by the quote or tick rule live and by where each warm-up bar closed. Heavy (est.): buy minus sell value,
      ₹ cr, in minutes that traded at least five times the stock's usual volume for that time of day (each of the first
      five minutes against the same minute on past days); the feeds carry no trade sizes. Active: relative volume over
      ${ACTIVE_RVOL} and delta beyond ±${ACTIVE_DELTA}, thresholds from the design brief, not from data.
      <b data-k="act-test"></b></small>
  </div>
  <div class="block">
    <div class="block-head"><h2>Index impact</h2><small>est., all else unchanged</small></div>
    <div class="chips f-idx" data-k="idx-sel"></div>
    <div class="fx" data-k="impact"></div>
  </div>
  <div class="block">
    <div class="block-head"><h2>Option levels</h2><small data-k="ch-sub"></small></div>
    <div class="ch-tags"><span class="tag">Levels, not a plan</span><span class="tag">Not a tested signal</span>
      <button type="button" class="f-refresh" data-fchain aria-label="read option quotes again">Refresh</button></div>
    <div data-k="chain"></div>
  </div>
  <div class="block">
    <div class="block-head"><h2>Risk strip</h2><small>already flagged elsewhere; nothing here gates an alert</small></div>
    <div class="f-risk" data-k="risk"></div>
  </div>
  <small class="note f-note" data-k="note"></small>`;
