// The Board tab: today's plan touches and the stocks near their zones, each translated into the option a
// plan would use, with the forward test's own clock and the after-costs verdict always in view.
// Research rows, not trade calls: no buy or sell word, no button that places anything, and a row opens the
// stock's existing card. Nothing here feeds an alert, a tier or the forward test (tests/test_research.py).
import { esc, fmtPx, fmtR, gradeHint } from "./market.js";
import { api, errorText } from "./transport.js";

const BOARD_POLL_MS = 5000;     // the entry window is 60 s; the countdown ticks every second between reads
const TICK_MS = 1000;
const HOLD_MS = 4000;           // rows never move under a finger
const FILTERS = [["all", "All"], ["actionable", "Actionable"], ["watch", "Watch"], ["context", "Context"],
  ["expired", "Expired"]];
const VERDICT_CLASS = { negative: "neg", no_edge: "na", covers: "pos", unpriced: "na" };
const SESSION_TEXT = { "pre-open": "pre-open", open: "session open", "after 15:25": "after the 15:25 square-off",
  closed: "session closed" };
const CHECK_ORDER = ["time", "tf_low", "vwap", "room", "fresh"];

const icon = (name) => `<svg class="ico"><use href="#i-${name}"/></svg>`;
const strike = (v) => Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 });
const rupees = (v) => (v == null ? "—" : `₹${Math.round(v).toLocaleString("en-IN")}`);
const num = (v, d = 2) => (v == null ? "—" : Number(v).toFixed(d).replace(/^-/, "−"));
const signedNum = (v, d = 2) => (v == null ? "—" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(d)}`);
const clock = (ts) => new Date((ts + 19800) * 1000).toISOString().slice(11, 16);

/** The verdict badge, as the card draws it: the after-costs line is never hidden. */
function verdictHtml(row) {
  const v = row.verdict;
  const cls = VERDICT_CLASS[v.state] || "na";
  const mark = v.state === "negative" || v.state === "covers" ? icon("alert") : "";
  const net = row.costs?.net_r;
  return `<span class="xp-badge ${cls}">${mark}${esc(v.text)}</span>`
    + `<span class="bd-net num">${net == null ? "" : `${fmtR(net)} est.`}</span>`;
}

function checksHtml(checks, labels) {
  const keys = CHECK_ORDER.filter((k) => k in (checks || {}));
  if (!keys.length) return "";
  return `<ul class="bd-checks">${keys.map((k) => {
    const ok = checks[k];
    const mark = ok === null ? "" : icon(ok ? "check" : "x");
    return `<li class="${ok === null ? "na" : ok ? "ok" : "no"}"><i>${mark}</i>${esc(labels?.[k] || k)}</li>`;
  }).join("")}</ul>`;
}

function contractHtml(row) {
  const o = row.option;
  if (!o) return `<span class="bd-side">${esc(row.side)}</span><span class="bd-nq">${esc(row.option_note)}</span>`;
  const exp = o.expiry_today ? '<i class="exp-tag">EXPIRY TODAY</i>' : "";
  return `<span class="bd-side">${esc(o.kind)}</span><span class="num">${strike(o.strike)}</span>`
    + `<span>${esc(o.expiry)}</span>${exp}`;
}

function optionHtml(o) {
  if (!o) return "";
  const thin = o.liquidity === "thin" ? `<div class="wide warn-text">${icon("alert")}Thin contract: ${esc(o.liquidity_why || "wide spread")}</div>` : "";
  return `<div class="kv bd-kv">
      <div><small>Premium (ask · mid)</small><b class="num">${fmtPx(o.ask)} <small>· ${fmtPx(o.mid)}</small></b></div>
      <div><small>IV · spread</small><b class="num">${num(o.iv, 1)}% <small>· ${num(o.spread_pct, 1)}%</small></b></div>
      <div><small>Delta · gamma per 1%</small><b class="num">${signedNum(o.delta)} <small>· ${num(o.gamma_1pct, 3)}</small></b></div>
      <div><small>Theta per lot per day</small><b class="num">${rupees(o.theta_day)}</b></div>
${o.at_entry == null ? "" : `
      <div class="wide"><small>The plan in option terms (est., at today's IV)</small><b class="num">entry
        ${fmtPx(o.at_entry)} <small>·</small> stop ${fmtPx(o.at_stop)} <small>·</small> 2R ${fmtPx(o.at_target)}</b></div>`}
      <div class="wide"><small>Option risk at the stop (est.)</small><b class="num">${rupees(o.risk_lot)} per lot of ${esc(o.lot)}
        <small>· costs ${num(o.cost_r)}R</small></b></div>${thin}
    </div>`;
}

function planHtml(row) {
  const p = row.plan;
  const risk = p.risk_bps == null ? "" : ` · risk ${Math.round(p.risk_bps)} bps`;
  return `<div class="bd-plan num"><span class="c-sub">Stock plan</span>
    <span>Entry <b>${fmtPx(p.entry)}</b></span><span>Stop <b>${fmtPx(p.stop)}</b></span>
    <span>2R <b>${fmtPx(p.target)}</b></span><small>${row.direction === "bear" ? "short side" : "long side"}${risk}</small></div>`;
}

function timeHtml(row, replay) {
  const t = row.time;
  const left = row.class === "expired" || t.enter_by == null ? ""
    : replay ? '<b class="bd-cd">replay: no countdown</b>' : `<b class="bd-cd num" data-until="${t.enter_by}"></b>`;
  return `<div class="bd-time">
      <div>${icon("clock")}<span>${esc(t.enter_text)}</span>${left}</div>
      <div>${icon("clock")}<span>${esc(t.exit_text)}</span></div>
      <small>${esc(t.detected_text)}</small></div>`;
}

function stockRow(row, board) {
  const tags = row.grade ? `<span class="tag grade" title="${esc(gradeHint(row.grade) || "grade")}">${esc(row.grade)}</span>` : "";
  const caps = (row.caps || []).map((c) => `<div class="notice warn">${icon("alert")}<span>${esc(c)}</span></div>`).join("");
  const warn = row.warning ? `<div class="notice warn">${icon("alert")}<span>${esc(row.warning)}</span></div>` : "";
  const why = row.class === "watch" && row.why
    ? `<small class="note">Why not Actionable (${esc(row.tier_basis)}): ${esc(row.why)}.</small>` : "";
  const impact = row.impact_text ? `<small class="note">Index impact (est.): ${esc(row.impact_text)}</small>` : "";
  const result = row.result ? `<div class="bd-result r-${esc(row.result.status)}">${esc(row.result.text)}</div>` : "";
  const head = `<div class="bd-head"><b class="bd-sym">${esc(row.symbol)}</b>${contractHtml(row)}<span class="bd-tags">${tags}</span></div>
    <div class="bd-verdict"><span class="bd-class c-${esc(row.class)}">${esc(row.label)}</span>${verdictHtml(row)}</div>`;
  const body = `${planHtml(row)}${optionHtml(row.option)}${timeHtml(row, board.replay)}${caps}${warn}${why}
    ${checksHtml(row.checks, board.check_labels)}${impact}
    <small class="bd-foot">${esc(board.footer)} <button type="button" class="link" data-go="evidence">Evidence</button></small>`;
  if (row.class === "expired") {
    return `<div class="bd-row c-expired" data-bsym="${esc(row.symbol)}">${head}${result}
      <details class="bd-more"><summary>Plan, option and clock</summary>${body}</details></div>`;
  }
  return `<div class="bd-row c-${row.class}" data-bsym="${esc(row.symbol)}">${head}${result}${body}</div>`;
}

function levelHtml(z, word) {
  if (!z) return "";
  const where = z.inside ? "inside" : `${z.distance_pct.toFixed(2)}% ${word}`;
  return `<span>${esc(z.kind)} <b class="num">${fmtPx(z.low)}–${fmtPx(z.high)}</b> <small>${z.tf}m · ${where}</small></span>`;
}

function indexRow(row) {
  const lv = row.levels;
  const contested = lv.contested ? '<small class="warn-text">zones overlap: no clean side</small>' : "";
  return `<div class="bd-idx" data-bsym="${esc(row.symbol)}"><b>${esc(row.symbol)}</b><span class="tag">${esc(row.bias)}</span>
    <span class="bd-lv">${levelHtml(lv.below, "below")}${levelHtml(lv.above, "above")}${contested}</span></div>`;
}

export class BoardView {
  /**
   * @param {HTMLElement} host
   * @param {{onPick: (s: string) => void, onEvidence: () => void, canPick: (s: string) => boolean}} handlers
   */
  constructor(host, { onPick, onEvidence, canPick }) {
    this.host = host;
    this.onPick = onPick;
    this.onEvidence = onEvidence;
    this.canPick = canPick;
    this.data = null;
    this.error = null;
    this.filter = "all";
    this.visible = false;
    this.timers = [];
    this.holdUntil = 0;
    this.skew = 0;               // server clock minus this device's, from the last read
    this.replay = false;         // the simulator's clock runs faster than this device's: no countdown
    this.lastRead = null;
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
    this.timers = [setInterval(() => this.refresh(), BOARD_POLL_MS), setInterval(() => this.tick(), TICK_MS)];
  }

  async refresh() {
    if (document.hidden) return;
    const res = await api("GET", "/api/board");
    if (res.ok) {
      const here = Date.now() / 1000;
      if (this.lastRead && here - this.lastRead.here >= 2) {  // a replay's clock outruns the wall clock
        this.replay = (res.body.ts - this.lastRead.ts) / (here - this.lastRead.here) > 2;
      }
      this.lastRead = { here, ts: res.body.ts };
      this.data = { ...res.body, replay: this.replay };
      this.error = null;
      this.skew = res.body.ts - here;
    } else {
      this.error = errorText(res);
    }
    this.paint();
  }

  /** The entry-window countdowns. When one runs out the board is read again: the server moves the row. */
  tick() {
    const now = Date.now() / 1000 + this.skew;
    const windowSec = this.data?.window_sec ?? 60;   // never more than the entry window
    let lapsed = false;
    this.host.querySelectorAll("[data-until]").forEach((el) => {
      const left = Math.min(windowSec, Math.ceil(Number(el.dataset.until) - now));
      if (left <= 0) {
        el.textContent = "window closed";
        el.classList.add("over");
        lapsed = true;
      } else {
        el.textContent = `${left} s left`;
      }
    });
    if (lapsed && !this.lapsedOnce) {
      this.lapsedOnce = true;
      setTimeout(() => { this.lapsedOnce = false; this.refresh(); }, 1500);
    }
  }

  click(e) {
    const t = e.target;
    const filter = t.closest("[data-bfilter]")?.dataset.bfilter;
    if (filter) { this.filter = filter; this.paint(true); return; }
    if (t.closest('[data-go="evidence"]')) { this.onEvidence(); return; }
    if (t.closest("summary, details")) return;   // opening the details is not a pick
    const symbol = t.closest("[data-bsym]")?.dataset.bsym;
    if (symbol && this.canPick(symbol)) this.onPick(symbol);
  }

  set(key, html) {
    if (this.cache.get(key) === html) return;
    const el = this.host.querySelector(`[data-k="${key}"]`);
    if (!el) return;
    el.innerHTML = html;
    this.cache.set(key, html);
  }

  paint(force = false) {
    if (!force && performance.now() < this.holdUntil) {
      clearTimeout(this.retry);
      this.retry = setTimeout(() => this.paint(), HOLD_MS);
      return;
    }
    const d = this.data;
    if (!d) {
      this.set("rows", `<div class="empty">${this.error ? esc(this.error) : "Reading the board…"}</div>`);
      return;
    }
    const open = new Set(this.host.querySelectorAll("details[open]").length
      ? [...this.host.querySelectorAll("details[open]")].map((x) => x.closest("[data-bsym]")?.dataset.bsym) : []);
    this.set("sub", `${esc(SESSION_TEXT[d.session] || d.session)} · read ${clock(d.ts)}${d.practice ? " · practice prices" : ""}`);
    // Each chip counts the rows it lists. The indices sit in their own block below, so no chip counts them
    // (the server's counts include them in Context, which is right for the chat text, where they are listed).
    const listed = d.rows.filter((r) => r.source !== "index");
    this.set("filter", FILTERS.map(([k, label]) => {
      const n = k === "all" ? listed.length : listed.filter((r) => r.class === k).length;
      return `<button type="button" data-bfilter="${k}" class="${k === this.filter ? "on" : ""}">${label}`
        + `<small class="num">${n}</small></button>`;
    }).join(""));
    const stocks = listed.filter((r) => this.filter === "all" || r.class === this.filter);
    const groups = ["actionable", "watch", "context", "expired"].map((cls) => {
      const rows = stocks.filter((r) => r.class === cls);
      if (!rows.length) return "";
      return `<div class="bd-group"><div class="bd-gh"><h3>${esc(d.labels[cls])}</h3>`
        + `<small>${rows.length}</small></div>${rows.map((r) => stockRow(r, d)).join("")}</div>`;
    }).join("");
    const empty = d.session === "open"
      ? "No stock is in or near a zone right now, and none touched one today."
      : d.session === "pre-open" ? "The board fills once the session opens at 09:15."
        : "No plan touched a zone today.";
    this.set("rows", groups || `<div class="empty">${this.filter === "all" ? empty : "Nothing in this class."}</div>`);
    if (open.size) {   // keep what the reader opened
      this.host.querySelectorAll("[data-bsym]").forEach((el) => {
        const det = el.querySelector("details");
        if (det && open.has(el.dataset.bsym)) det.open = true;
      });
    }
    const indices = d.rows.filter((r) => r.source === "index");
    this.set("idx", indices.length ? indices.map(indexRow).join("")
      : '<div class="empty small">No index on the watchlist.</div>');
    this.set("idx-note", `${esc(d.index_label)}. ${esc(d.index_note)}`);
    this.set("note", `${esc(d.note)} Classes: Actionable (est.) is a critical alert still in its window: grade A, a
      1-minute bar closed in the zone before 15:00 and less than ${d.window_sec} s ago, the after-costs estimate above
      ${d.margin_r.toFixed(2)}R (one standard error of grade A's edge, never under 0.03R), the contract not thin and its
      IV under 25%, and not an expiry day. Watch is grade A near the zone (0.35%), or touched without all of that.
      Context is grade B or C, and every index. Expired is a touch more than ${d.window_sec} s old, or past 15:25:
      the row then shows what the protocol's trade did. ${esc(d.badge)}`);
    this.tick();
  }
}

const SHELL = `
  <div class="flow-head"><h2>Board</h2><small data-k="sub"></small></div>
  <div class="bd-banner notice info"><svg class="ico"><use href="#i-info"/></svg><span>Research rows, not trade calls.
    Not a tested signal. Paper only.</span></div>
  <div class="seg bd-filter" data-k="filter" role="tablist" aria-label="class"></div>
  <div class="bd-rows" data-k="rows"></div>
  <div class="block">
    <div class="block-head"><h2>Indices</h2><small>levels only, never a contract</small></div>
    <div class="bd-idxs" data-k="idx"></div>
    <small class="note" data-k="idx-note"></small>
  </div>
  <small class="note f-note" data-k="note"></small>`;
