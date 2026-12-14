// The Research tab: every finished plan trade taken apart (entry at the ask, exit at the bid, what the
// protocol expected against what happened, stock R against option R), and the factor slices with their
// two-way standard errors, the random-entry control and a verdict that counts the ones chance would make.
// For research only: the forward test is running and nothing here changes an alert (tests/test_research.py).
import { esc, fmtPx, fmtR } from "./market.js";
import { api, errorText, saveFile } from "./transport.js";

const REVIEW_POLL_MS = 60000;   // trades finish a few times an hour at most
const PAGE = 100;               // trades per page, as the server's default
const MAX_TRADES = 500;         // the server's cap
const MIN_SCALE_R = 0.5;        // the interval plots never zoom in closer than ±0.5R
const BANNER = "This tab is for research. The forward test is running. Changes to rules that make an alert end the "
  + "test. To act on what you see here, write a new registration and start a new test. "
  + "See docs/forward-test-protocol.md.";
const OUTCOME_TEXT = { win: "2R target", loss: "stop", timeout: "on time" };
const GAP_PARTS = [["stock_move", "Stock move, in option R"], ["spread", "Spread paid"], ["charges", "Charges"],
  ["time_decay", "Time decay (est.)"], ["iv_change", "Volatility change (est.)"], ["other", "Other: curvature, model, quotes"]];
const CHECK_ORDER = ["time", "tf_low", "vwap", "room", "fresh"];

const icon = (name) => `<svg class="ico"><use href="#i-${name}"/></svg>`;
const pct = (v, d = 0) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);
const rupees = (v) => (v == null ? "—" : `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`);
const num = (v, d = 1) => (v == null ? "—" : Number(v).toFixed(d));
const ivText = (v) => (v == null ? "—" : `${Number(v).toFixed(1)}%`);
const meanSe = (s) => (s.mean == null ? "—" : `${fmtR(s.mean)}${s.se == null ? "" : ` ±${s.se.toFixed(2)}`}`);
const tone = (s) => (s.mean == null || !s.se ? "" : Math.abs(s.mean / s.se) <= 1 ? "" : s.mean > 0 ? "warn-text" : "down");

/** Mean with ±1 SE (thick) and ±2 SE (thin) around a zero line, all slices of a factor on one scale. */
function intervalHtml(s, scale, why) {
  if (s.mean == null) return `<div class="rv-ci none"><span>${esc(why)}</span></div>`;
  const x = (v) => Math.max(0, Math.min(100, 50 + (v / scale) * 50));
  const span = (k) => {
    if (!s.se) return "";
    const lo = x(s.mean - k * s.se);
    const hi = x(s.mean + k * s.se);
    return `<i class="w${k}" style="left:${lo.toFixed(2)}%;width:${(hi - lo).toFixed(2)}%"></i>`;
  };
  const label = `mean ${fmtR(s.mean)}${s.se ? `, standard error ${s.se.toFixed(2)}R` : ", one trade: no standard error"}`;
  return `<div class="rv-ci" role="img" aria-label="${esc(label)}" title="${esc(label)}">${span(2)}${span(1)}`
    + `<b style="left:${x(s.mean).toFixed(2)}%"></b></div>`;
}

function scaleOf(slices) {
  const ends = slices.flatMap((s) => (s.net.mean == null ? [] : [Math.abs(s.net.mean) + 2 * (s.net.se || 0)]));
  return Math.max(MIN_SCALE_R, ...ends);
}

function sliceHtml(s, label, instrument, scale) {
  const option = s.option.n ? `option ${meanSe(s.option)} <small>(${pct(s.coverage)} priced)</small>` : "option —";
  const control = s.control.n ? ` · control ${meanSe(s.control)} · vs control <span class="${tone(s.edge)}">${meanSe(s.edge)}</span>
    <small>(${esc(s.edge_verdict)})</small>` : " · no control yet";
  const note = s.note ? `<small class="note warn-text">${esc(s.note)}</small>` : "";
  return `<div class="rv-slice">
      <div class="rv-s1"><b>${esc(label)}</b><small class="num">${s.n} trade${s.n === 1 ? "" : "s"} · ${s.days} day${s.days === 1 ? "" : "s"}</small>
        <span class="rv-net"><small>${esc(instrument)} after costs</small> <b class="num ${tone(s.net)}">${meanSe(s.net)}</b></span></div>
      ${intervalHtml(s.net, scale, s.n && instrument === "options"
        ? "no option result yet: every trade here lacked a quote at the entry or the exit" : "no finished trade")}
      <div class="rv-verdict ${tone(s.net)}">${esc(s.verdict)}</div>
      <small class="rv-s3 num">Stock ${meanSe(s.stock)} · ${option} · target hit ${pct(s.hit)}${control}</small>
      ${note}</div>`;
}

function checksHtml(checks, labels) {
  const keys = CHECK_ORDER.filter((k) => k in (checks || {}));
  if (!keys.length) return '<small class="muted">not recorded</small>';
  return `<ul class="bd-checks">${keys.map((k) => {
    const ok = checks[k];
    return `<li class="${ok === null ? "na" : ok ? "ok" : "no"}"><i>${ok === null ? "" : icon(ok ? "check" : "x")}</i>${esc(labels?.[k] || k)}</li>`;
  }).join("")}</ul>`;
}

function gapHtml(g) {
  if (!g) return '<small class="muted">No option result: the contract had no quote at the entry or the exit.</small>';
  const head = `Stock ${fmtR(g.stock_r)} · option ${fmtR(g.option_r)} · gap ${fmtR(g.gap_r)}`;
  if (!g.parts) return `<div>${head}</div><small class="muted">The contract's lot or risk was not recorded, so the gap is not split.</small>`;
  const scale = Math.max(0.1, ...GAP_PARTS.map(([k]) => Math.abs(g.parts[k] || 0)));
  const rows = GAP_PARTS.map(([k, label]) => {
    const v = g.parts[k];
    if (v == null) return `<div class="sec-row"><span>${label}</span><div class="dbar"></div><b class="muted">—</b></div>`;
    const w = (Math.abs(v) / scale * 50).toFixed(1);
    return `<div class="sec-row"><span>${label}</span><div class="dbar"><i class="${v >= 0 ? "up" : "down"}"
      style="${v >= 0 ? "left:50%" : `left:${(50 - w).toFixed(1)}%`};width:${w}%"></i></div><b class="num">${fmtR(v)}</b></div>`;
  }).join("");
  return `<div>${head}</div><div class="rv-gap">${rows}</div>
    <small class="note">Option R = the parts. The stock's move counts for less in option R because the option's 1R also
      carries its costs; decay and the volatility change are estimates from theta and vega at the alert.</small>`;
}

function tradeHtml(t, labels) {
  const opt = t.option_r == null ? (t.option_error ? `option: ${esc(t.option_error)}` : "option —") : `option ${fmtR(t.option_r)}`;
  const entry = t.entry.time ? `${esc(t.entry.time)} at the ask ${fmtPx(t.entry.ask)}`
    + `${t.entry.spread != null ? `, spread ${rupees(t.entry.spread)} (${num(t.entry.spread_pct)}%)` : ""}` : "no quote at the entry";
  const exit = t.exit.time ? `${esc(t.exit.time)}${t.exit.bid != null ? ` at the bid ${fmtPx(t.exit.bid)}` : ""}`
    + `${t.exit.spread != null ? `, spread ${rupees(t.exit.spread)}` : ""}, by ${esc(t.exit.reason || "—")}` : "—";
  const p = t.paid;
  const paid = p.spread_rupees == null && p.charges == null ? "not priced"
    : `spread ${rupees(p.spread_rupees)} (${p.spread_r == null ? "—" : `${p.spread_r.toFixed(2)}R`}) · charges `
      + `${rupees(p.charges)} (${p.charges_r == null ? "—" : `${p.charges_r.toFixed(2)}R`}) per lot`;
  const c = t.control;
  const control = c ? `Same minute on ${c.n} past session${c.n === 1 ? "" : "s"}: ${c.mean_r == null ? "—" : fmtR(c.mean_r)} a trade`
    + `${c.edge_r == null ? "" : `; this trade ${fmtR(c.edge_r)} against it`}.` : "No past session to compare yet.";
  const plan = t.plan;
  return `<details class="rv-trade" data-rid="${esc(t.id)}">
    <summary><span class="num">${esc(t.day.slice(5))} ${esc(t.time)}</span><b>${esc(t.symbol)}</b>
      <span class="tag grade">${esc(t.grade || "?")}</span><span>${esc(t.side || "")}</span>
      <span class="rv-out o-${esc(t.outcome || "open")}">${esc(OUTCOME_TEXT[t.outcome] || "open")}</span>
      <span class="num rv-r">${t.stock_r == null ? "—" : fmtR(t.stock_r)} <small>stock</small></span>
      <small class="num">${opt}</small></summary>
    <dl class="rv-dl">
      <dt>Plan</dt><dd class="num">entry ${fmtPx(plan.entry)} · stop ${fmtPx(plan.stop)} · 2R ${fmtPx(plan.target)}
        ${plan.risk_bps != null ? `· ${Math.round(plan.risk_bps)} bps` : ""} · ${esc(t.tier || "")} tier</dd>
      <dt>Contract</dt><dd>${esc(t.contract || "none priced at the alert")}</dd>
      <dt>Entry</dt><dd class="num">${entry}</dd>
      <dt>Exit</dt><dd class="num">${exit}</dd>
      <dt>IV</dt><dd class="num">${ivText(t.iv.alert)} at the alert → ${ivText(t.iv.entry)} at the entry → ${ivText(t.iv.exit)} at the exit</dd>
      <dt>Paid</dt><dd class="num">${paid}</dd>
      <dt>Checks</dt><dd>${checksHtml(t.checks, labels)}</dd>
      <dt>Expected</dt><dd>${esc(t.expected.text)}</dd>
      <dt>Happened</dt><dd>${esc(t.happened.text)}</dd>
      <dt>Stock vs option</dt><dd>${gapHtml(t.gap)}</dd>
      <dt>Control</dt><dd>${control}</dd>
    </dl></details>`;
}

export class ReviewView {
  /**
   * @param {HTMLElement} host
   * @param {{record?: () => any}} [opts] the live record app.js keeps (its forward test is this tab's gate)
   */
  constructor(host, { record = () => null } = {}) {
    this.host = host;
    this.record = record;
    this.data = null;
    this.error = null;
    this.factor = "grade";
    this.limit = PAGE;
    this.visible = false;
    this.timer = null;
    this.loading = false;
    this.cache = new Map();
    host.innerHTML = SHELL;
    host.addEventListener("click", (e) => this.click(e));
    document.addEventListener("visibilitychange", () => { if (!document.hidden && this.visible) this.refresh(); });
  }

  setVisible(on) {
    if (on === this.visible) return;
    this.visible = on;
    clearInterval(this.timer);
    this.timer = null;
    if (!on) return;
    this.refresh();
    this.timer = setInterval(() => this.refresh(), REVIEW_POLL_MS);
  }

  async refresh() {
    if (document.hidden || this.loading) return;
    this.loading = true;
    const res = await api("GET", `/api/review?limit=${this.limit}`);
    this.loading = false;
    if (res.ok) {
      this.data = res.body;
      this.error = null;
    } else {
      this.error = errorText(res);
    }
    this.paint();
  }

  async click(e) {
    const t = e.target;
    const factor = t.closest("[data-rfactor]")?.dataset.rfactor;
    if (factor) { this.factor = factor; this.paint(); return; }
    if (t.closest("[data-rmore]")) {
      this.limit = Math.min(MAX_TRADES, this.limit + PAGE);
      this.refresh();
      return;
    }
    const what = t.closest("[data-rexport]")?.dataset.rexport;
    if (what) await this.export(what);
  }

  async export(what) {
    this.set("msg", "Preparing the file…");
    const res = await api("GET", `/api/review/export?what=${what}`);
    if (!res.ok) { this.set("msg", `Export failed: ${esc(errorText(res))}`); return; }
    const how = saveFile(res.body.filename, res.body.csv, res.body.mime);
    this.set("msg", how === "native" ? `Sharing ${esc(res.body.filename)}…` : `Saved ${esc(res.body.filename)}.`);
  }

  set(key, html) {
    if (this.cache.get(key) === html) return;
    const el = this.host.querySelector(`[data-k="${key}"]`);
    if (!el) return;
    el.innerHTML = html;
    this.cache.set(key, html);
  }

  /** The forward test, as the Alerts screen shows it: until it ends, nothing here is acted on. */
  paintGate() {
    this.set("gate", gateHtml(this.record()));
  }

  paint() {
    this.paintGate();
    const d = this.data;
    if (!d) {
      this.set("body", `<div class="empty">${this.error ? esc(this.error) : "Reading the journal…"}</div>`);
      return;
    }
    this.set("banner", esc(d.banner));
    const kind = d.practice ? "practice" : "real";
    const other = d.other_kind ? ` ${d.other_kind} ${d.practice ? "real" : "practice"} trade(s) are kept apart.` : "";
    if (!d.finished) {
      this.set("sub", `no finished ${kind} plan trade yet`);
      this.set("body", `<div class="empty">Each plan alert is followed to its stop, its 2R target or the clock (120 minutes
        or 15:25) and lands here, with its option at the quotes when the broker login can read them.${other}</div>`);
      return;
    }
    this.set("sub", `${d.finished} finished ${kind} plan trade${d.finished === 1 ? "" : "s"} · ${esc(d.first_day)} to ${esc(d.last_day)}`
      + `${d.unfinished ? ` · ${d.unfinished} not followed to the end` : ""}`);
    const factor = d.factors.find((f) => f.key === this.factor) || d.factors[0];
    const scale = scaleOf([d.overall, ...factor.slices]);
    const chips = d.factors.map((f) => `<button type="button" class="chip${f.key === factor.key ? " on" : ""}" `
      + `data-rfactor="${f.key}"><b>${esc(f.label)}</b><small class="num">${f.slices.length}</small></button>`).join("");
    const slices = factor.slices.map((s) => sliceHtml(s, s.key, d.instrument, scale)).join("");
    const shown = d.trades.length;
    const more = shown < d.finished && this.limit < MAX_TRADES
      ? `<button type="button" class="fs-more" data-rmore>Show ${Math.min(PAGE, d.finished - shown)} more</button>` : "";
    const open = new Set([...this.host.querySelectorAll("details[open][data-rid]")].map((x) => x.dataset.rid));
    this.set("body", `
      <div class="block">
        <div class="block-head"><h2>All finished trades</h2><small>${esc(d.instrument)} after costs, the verdict's measure</small></div>
        ${sliceHtml(d.overall, "All", d.instrument, scale)}
        <div class="notice info">${icon("info")}<span>${esc(d.chance.text)}</span></div>
      </div>
      <div class="block">
        <div class="block-head"><h2>By factor</h2><small>${esc(factor.label)}</small></div>
        <div class="chips rv-factors">${chips}</div>
        <div class="rv-slices">${slices}</div>
        <small class="note">${esc(d.verdict_rule)} The bars: the mean (dot), ±1 standard error (thick) and ±2 (thin),
          every slice of the factor on one scale, zero in the middle.${other}</small>
        <small class="note">${esc(d.control_note)}</small>
      </div>
      <div class="block">
        <div class="block-head"><h2>Trades</h2><small>latest ${shown} of ${d.finished}, newest first</small></div>
        <div class="rv-trades">${d.trades.map((t) => tradeHtml(t, d.check_labels)).join("")}${more}</div>
      </div>`);
    this.host.querySelectorAll("details[data-rid]").forEach((el) => { if (open.has(el.dataset.rid)) el.open = true; });
  }
}

/** Where the forward test stands: the loop's gate (the brief's 4.5). The same status the Alerts screen shows. */
function gateHtml(rec) {
  const pr = rec?.protocol;
  if (!pr) return "";
  const next = pr.next_look || pr.looks?.[pr.looks.length - 1] || 1;
  const when = pr.decision === "continue"
    ? `${pr.n} of ${next} grade-A trades to the next look. Read the slices below as questions for the next registration, `
      + "to be written when the test ends (futility, success, or the last look), never as changes now."
    : "The test has ended: a change goes into a new registration and starts a new test.";
  return `<div class="ft rv-gate"><div class="r-head"><b>Forward test</b><small>grade A, ${esc(rec.instrument)}, after costs, `
    + `real trades only</small></div><div class="ft-bar" title="${pr.n} of ${next} trades to the next look">`
    + `<i style="width:${Math.min(100, (pr.n / next) * 100)}%"></i></div>`
    + `<small class="note">${esc(pr.text)} ${when}</small></div>`;
}

const SHELL = `
  <div class="rv-banner notice warn" role="note"><svg class="ico"><use href="#i-alert"/></svg><span data-k="banner">${BANNER}</span></div>
  <div class="flow-head"><h2>Research</h2><small data-k="sub"></small></div>
  <div data-k="gate"></div>
  <div class="rv-export"><button type="button" data-rexport="trades">Trades CSV</button>
    <button type="button" data-rexport="slices">Slices CSV</button><small class="msg" data-k="msg"></small></div>
  <div class="rv-body" data-k="body"></div>`;
