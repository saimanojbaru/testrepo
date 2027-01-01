// The Trading ideas tab: two strategies from research (the results-day short, the main signal, and the gap-down
// rebound buy), run here on the live feed as paper trades. Each idea says what to buy or sell, when to get in and out,
// the stop rule and the size, why it was picked, and its confidence grade by a fixed rule, with the reasons as ticks
// and crosses and the research's evidence behind them (obscan/confidence.py). The registered tally counts only trades
// made under the registered settings; the shadow bucket (two NIFTY options experiments) is shown apart and never
// counted with it.
// Display and alerts only: no button places anything, and nothing here reaches a zone alert, a grade or the forward
// test (tests/test_strategydesk.py).
import { esc, fmtPx } from "./market.js";
import { api, errorText, isNative, shareChainFile } from "./transport.js";

const POLL_MS = 10000;          // pushes repaint at once; the poll keeps an open trade's running result fresh
const icon = (name) => `<svg class="ico"><use href="#i-${name}"/></svg>`;
const safeHref = (url) => (/^https?:\/\/[^\s]+$/i.test(url || "") ? url : "");
const sign = (v) => (v > 0 ? "+" : v < 0 ? "−" : "");
const pct = (v) => (v == null ? "—" : `${sign(v)}${Math.abs(v).toFixed(1)}%`);
const bps = (v) => (v == null ? "—" : `${sign(v)}${Math.abs(v).toFixed(1)} bps`);
const tone = (v) => (v == null || v === 0 ? "" : v > 0 ? "up" : "down");
const rupee = (v) => (v == null ? "—" : `${sign(v)}₹${Math.abs(Math.round(v)).toLocaleString("en-IN")}`);
const px = (v) => (v == null ? "—" : `₹${fmtPx(v)}`);

const MARK = { pass: ["✓", "passed"], fail: ["✗", "failed"], unknown: ["–", "no result or not known yet"],
  na: ["○", "does not apply"] };
const GRADE_CLASS = { High: "g-high", Medium: "g-medium", Experimental: "g-exp" };
const NOT_TRADED = new Set(["dropped", "missed"]);

/** Reasons as ticks, crosses and dashes, each with its word for a screen reader. */
function marksHtml(marks) {
  if (!marks?.length) return "";
  return `<ul class="sg-marks">${marks.map((m) => {
    const [sym, word] = MARK[m.state] || MARK.unknown;
    return `<li class="m-${esc(m.state)}"><b aria-hidden="true">${sym}</b><span><span class="sr">${word}: </span>${
      esc(m.text)}</span></li>`;
  }).join("")}</ul>`;
}

function gradeChip(g) {
  if (!g?.grade) return "";
  return `<span class="sg-grade ${GRADE_CLASS[g.grade] || "g-exp"}">${esc(g.grade)} confidence</span>`;
}

/** The research behind an idea: the backtest by period, the robustness checks, and the forward test so far. */
function evidenceHtml(ev, forward, grade) {
  if (!ev) return "";
  const rows = ev.periods.map((p) => `<tr><th scope="row">${esc(p.label)}${p.span ? `<small>${esc(p.span)}</small>`
    : ""}</th><td class="num">${esc(p.net)}</td><td class="num">${esc(p.trades)}</td><td class="num">${esc(p.win)}</td>
    </tr>`).join("");
  const passed = grade?.checks ? ` · ${grade.passed} of ${grade.checks} checks passed${grade.na
    ? `, ${grade.na} does not apply` : ""}` : "";
  const notes = (ev.notes || []).map((n) => `<li>${esc(n)}</li>`).join("");
  return `<details class="sg-plain sg-ev"><summary>Why ${esc(grade?.grade || "this grade")}: the evidence${passed}
    </summary>
    ${marksHtml(grade?.marks)}
    <table class="sg-evt"><caption>${esc(ev.caption || "Backtest, the average trade after costs")}</caption>
      <thead><tr><th scope="col">Period</th><th scope="col" class="num">Average</th><th scope="col" class="num">Trades</th>
      <th scope="col" class="num">Won</th></tr></thead><tbody>${rows}</tbody></table>
    ${notes ? `<ul class="sg-notes">${notes}</ul>` : ""}
    ${ev.tested ? `<h4>What was tested</h4><p>${esc(ev.tested)}</p>` : ""}
    <h4>Robustness checks</h4>${marksHtml(ev.checks)}
    <h4>Live forward test so far</h4>${marksHtml(forward ? [forward] : [])}
    <p><small>${esc(ev.source)} Research code: ${esc(ev.code)}.</small></p>
  </details>`;
}

/** The reason line names the filing; this only links to it, so it can be read before acting. */
function filingsHtml(r) {
  const linked = r.filings.filter((f) => safeHref(f.link));
  if (!linked.length) return "";
  return `<div class="sg-files">${linked.map((f) => `<a href="${esc(safeHref(f.link))}" target="_blank"
    rel="noopener noreferrer">${f.filing ? "Open the filing" : "Open the report"}</a>
    <small>${esc(f.source)}, ${esc(f.time)}</small>`).join(" ")}</div>`;
}

function tradeHtml(r) {
  const entry = r.entry == null ? `<small>entry</small> ${r.state === "watch" ? "waiting" : "none"}`
    : `<small>entry</small> <b class="num">${px(r.entry)}</b> <small>at ${esc(r.entry_time)}</small>`;
  const now = r.state === "open" && r.price != null ? ` <small>· now</small> <b class="num">${px(r.price)}</b>` : "";
  const exit = r.exit == null ? `<small>exit planned at</small> <b>${esc(r.planned_exit)}</b>`
    : `<small>exit</small> <b class="num">${px(r.exit)}</b> <small>at ${esc(r.exit_time)}</small>`;
  return `<div class="sg-trade">${entry}${now}<span class="sg-sep"></span>${exit}</div>`;
}

function resultHtml(r) {
  const res = r.result;
  if (!res) return "";
  const live = res.live ? " so far" : "";
  return `<div class="sg-result"><b class="num ${tone(res.net_bps)}">${bps(res.net_bps)}</b>
    <small>after costs${live} · ${rupee(res.rupees)} on the paper trade · costs ${bps(r.cost_bps).replace("+", "")}
      a round trip</small>
  </div>`;
}

function rowHtml(r) {
  const notes = [];
  if (r.fingerprint && !r.registered) {
    notes.push(`${icon("alert")}<span>Made under changed settings (${esc(r.fingerprint)}): listed apart, never
      counted in the registered test.</span>`);
  }
  if (!r.checked && r.check_note) notes.push(`${icon("alert")}<span>Not counted: ${esc(r.check_note)}</span>`);
  if (!r.early) notes.push(`${icon("clock")}<span>Seen at ${esc(r.seen)}, too late to enter as tested: counted
    apart from the on-time ones.</span>`);
  if (r.note && !(r.how || "").includes(r.note)) notes.push(`${icon("info")}<span>${esc(r.note)}</span>`);  // once
  const side = r.side === "Buy" ? "up" : "down";
  const traded = !NOT_TRADED.has(r.state);
  const conf = traded && r.grade ? `<div class="sg-conf">${gradeChip(r.grade)}${marksHtml(r.grade.marks)}
    <details class="sg-plain"><summary>Today's setup against what was tested</summary>${marksHtml(r.fit)}</details>
    </div>` : "";
  return `<article class="sg-row s-${esc(r.state)}">
    <div class="sg-head">
      <b class="sg-sym">${esc(r.symbol)}</b>
      <span class="sg-side ${side}">${icon(side === "up" ? "up" : "down")}${esc(r.side)}</span>
      <span class="sg-state">${esc(r.state_word)}</span>
      <small class="sg-seen">seen ${esc(r.seen)}</small>
    </div>
    ${r.how ? `<div class="sg-how">${esc(r.how)}</div>` : ""}
    ${conf}
    <div class="sg-why"><small>Why:</small> ${esc(r.why)}</div>
    <div class="sg-gap num"><small>${esc(r.base_word || "15:29 price")} the session before</small> ${px(r.prev_close)}
      <small>→ ${esc(r.seen)}</small> ${px(r.ref)}${r.market_pct == null ? ""
        : ` <small>· market ${pct(r.market_pct)}</small>`}</div>
    ${filingsHtml(r)}
    ${tradeHtml(r)}
    ${resultHtml(r)}
    ${notes.length ? `<div class="sg-notes">${notes.map((n) => `<div class="notice warn">${n}</div>`).join("")}</div>` : ""}
  </article>`;
}

function ruleHtml(rule, rows) {
  const body = rows.length ? rows.map(rowHtml).join("") : '<div class="empty small">No idea today.</div>';
  return `<section class="sg-rule">
    <div class="sg-rh"><h3>${esc(rule.name)}</h3><span class="sg-label">${esc(rule.label)}</span>
      ${gradeChip(rule.grade)}</div>
    ${rule.how ? `<div class="sg-how">${esc(rule.how)}</div>` : ""}
    ${evidenceHtml(rule.evidence, rule.forward, rule.grade)}
    <details class="sg-plain"><summary>The rule, in plain words</summary><p>${esc(rule.plain)}</p>
      <p><small>Research before this app: ${esc(rule.claim)}</small></p>
      <p><small>Registered settings fingerprint: ${esc(rule.fingerprint)}</small></p></details>
    ${body}
  </section>`;
}

function apartHtml(t) {
  const parts = [];
  if (t.changed?.n) parts.push(`${t.changed.n} under changed settings (${bps(t.changed.mean_bps)})`);
  if (t.before?.n) parts.push(`${t.before.n} from before the test (${bps(t.before.mean_bps)})`);
  return parts.length ? `<small>Apart, never counted: ${parts.join(" · ")}</small>` : "";
}

function tallyHtml(t) {
  if (!t.n && !t.uncounted && !t.missed) {
    return `<div class="sg-tally"><div class="sg-th"><b>${esc(t.name)}</b><small>no counted paper trade yet</small></div>
      <small>Research before this app: ${esc(t.claim)}</small>${apartHtml(t)}</div>`;
  }
  const mean = t.mean_bps == null ? "no result yet" : `${bps(t.mean_bps)}${t.se_bps == null ? "" : ` ± ${t.se_bps.toFixed(1)}`}`;
  const early = t.early.n ? `${t.early.n} entered in time: ${bps(t.early.mean_bps)}` : "none entered in time yet";
  const apart = [t.uncounted ? `${t.uncounted} not counted` : "", t.missed ? `${t.missed} missed` : ""]
    .filter(Boolean).join(" · ");
  return `<div class="sg-tally">
    <div class="sg-th"><b>${esc(t.name)}</b><small>${t.n} counted · ${t.wins} won</small></div>
    <div class="num"><small>mean a trade, after costs</small> <b class="${tone(t.mean_bps)}">${mean}</b></div>
    <small>${early}${apart ? ` · ${apart}` : ""} · total ${bps(t.total_bps)}</small>
    ${apartHtml(t)}
  </div>`;
}

function shadowOpenHtml(o) {
  const state = { entering: "just filled", open: "open", exiting: "just closed" }[o.state] || o.state;
  const gaps = o.gaps ? ` · the feed sent no NIFTY price in ${o.gaps} minute${o.gaps === 1 ? "" : "s"}` : "";
  return `<div class="sg-shadow-pos"><small>Paper position ${esc(state)}, since ${esc(o.since)}${gaps}</small>
    <span>${esc(o.text)}</span></div>`;
}

// t+60s, about the next minute's close, is where the research's backtest fills: its result is the one to set against
// the backtest. t+0, the quote at the decision itself, is a faster fill.
function shadowTradeHtml(r) {
  const money = r.status === "closed"
    ? `<b class="${tone(r.net_last_t60)}">${rupee(r.net_last_t60)}</b> <small>at the backtest-equivalent fill (t+60s), ${
      rupee(r.net_quotes_t60)} at the bid and ask · ${rupee(r.net_last)} at the faster fill (t+0), ${
      rupee(r.net_quotes)} at the bid and ask · after costs</small>`
    : `<small>${esc(r.status)}</small>`;
  const what = [r.what, r.exit, r.note].filter(Boolean).map((t) => `<small>${esc(t)}</small>`).join("");
  return `<li><small>${esc(r.day)}</small> ${money}${what}</li>`;
}

function lookHtml(t) {
  const quotes = t.mean_net_quotes == null ? "" : `, ${rupee(t.mean_net_quotes)} at the bid and ask`;
  return `<small>At ${esc(t.label)}: ${t.n} paper trade${t.n === 1 ? "" : "s"}, ${t.wins} won · mean <b class="${
    tone(t.mean_net)}">${rupee(t.mean_net)}</b> after costs at last prices${quotes} · total ${rupee(t.total_net)}</small>`;
}

function shadowTally(e) {
  if (e.pending) return `<small>${esc(e.note)}</small>`;
  if (!e.n) return "<small>No paper trades yet.</small>";
  return [e.t60, e].filter((t) => t?.n).map(lookHtml).join("");  // the backtest-equivalent fill first, then t+0
}

function shadowHtml(s) {
  if (!s?.experiments?.length) return "";
  const cards = s.experiments.map((e) => {
    const apart = [e.skipped ? `${e.skipped} skipped` : "", e.missed ? `${e.missed} missed` : "",
      e.older_rules ? `${e.older_rules} under older rules, apart` : ""].filter(Boolean).join(" · ");
    const c = e.last_check;
    const check = c ? `<small>Last check ${esc(c.when)}${c.bar ? ` (the ${esc(c.bar)} bar)` : ""}: ${esc(c.action)}${
      c.detail ? `, ${esc(c.detail)}` : ""}</small>` : "";
    const recent = e.recent?.length ? `<details class="sg-plain"><summary>Latest days</summary>
      <ul class="sg-shadow-list">${e.recent.map(shadowTradeHtml).join("")}</ul></details>` : "";
    const rules = e.rules?.length ? `<details class="sg-plain"><summary>The exact rules</summary>
      <ol class="sg-shadow-list">${e.rules.map((r) => `<li>${esc(r)}</li>`).join("")}</ol>
      <small>Rules print ${esc(e.fingerprint)}: a change to any rule or number changes it.</small></details>` : "";
    return `<div class="sg-tally sg-shadow">
      <div class="sg-th"><b>${esc(e.name)}</b>${gradeChip(e.grade)}</div>
      <small>${esc(e.instrument)} · paper only</small>
      ${e.how ? `<div class="sg-how">${esc(e.how)}</div>` : `<small>${esc(e.plain)}</small>`}
      ${marksHtml(e.fit)}
      ${evidenceHtml(e.evidence, e.forward, e.grade)}
      <div><small>next window</small> <b>${esc(e.window)}</b> <small>for the ${esc(e.expiry)} expiry${e.live
        ? " · open now" : ""}</small></div>
      ${(e.open || []).map(shadowOpenHtml).join("")}
      ${check}
      ${shadowTally(e)}
      ${apart ? `<small>Days without a trade: ${esc(apart)}</small>` : ""}
      ${recent}${rules}
    </div>`;
  }).join("");
  return `<div class="sg-tallies">${cards}</div><small class="note">${esc(s.note)}</small>`;
}

const size = (bytes) => (bytes >= 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1e3))} KB`);

/** Where the recorder's option prices come from: the option stream while it is live, else one request a snapshot. */
function streamHtml(s) {
  if (!s) return "";
  const counted = s.streamed + s.requested
    ? ` Today: ${s.streamed} prices streamed, ${s.requested} asked for.` : "";
  return `<small class="sg-stream" data-stream="${esc(s.state)}">${esc(s.line + counted)}</small>`;
}

function chainHtml(c) {
  if (!c) return "";
  const warn = c.status === "error" || c.status === "off";
  const files = (c.files || []).map((f) => `<li class="sg-chain-file"><span><small>${esc(f.day)}</small>
    <span class="num">${size(f.size)}</span></span><button type="button" data-chain-share="${esc(f.name)}">${
    isNative ? "Share" : "Download"}</button></li>`).join("");
  return `<div class="sg-tally sg-chain">
    <div class="notice ${warn ? "warn" : "info"}">${icon(warn ? "alert" : "clock")}<span>${esc(c.line)}</span></div>
    ${streamHtml(c.stream)}
    <small>${esc(c.what)}</small>
    ${files ? `<ul class="sg-shadow-list">${files}</ul>` : '<div class="empty small">No day recorded yet.</div>'}
    <small class="msg" data-k="chainmsg"></small>
    <small class="note">The phone keeps the last ${c.keep} days, about 34 MB each: share a day's file (Drive, mail)
      to keep it. Columns: ${esc((c.columns || []).join(", "))}. Quantities are in units; times are IST; the epochs are
      seconds.</small>
  </div>`;
}

function historyHtml(h) {
  const net = h.net_bps == null ? `<span class="muted">${esc(h.state)}</span>`
    : `<b class="num ${tone(h.net_bps)}">${bps(h.net_bps)}</b>`;
  const counted = h.standing === "counted" ? "" : ` <small class="muted">${esc(h.standing_word)}</small>`;
  return `<li><small>${esc(h.day)}</small> <span>${esc(h.name)}</span> <b>${esc(h.side)} ${esc(h.symbol)}</b>
    ${net}${counted}</li>`;
}

export class SignalsView {
  constructor(host, dot) {
    this.host = host;
    this.dot = dot;
    this.visible = false;
    this.timer = null;
    this.data = null;
    host.innerHTML = SHELL;
    this.parts = {};
    host.querySelectorAll("[data-k]").forEach((el) => { this.parts[el.dataset.k] = el; });
    host.addEventListener("click", (e) => {
      const name = e.target.closest("[data-chain-share]")?.dataset.chainShare;
      if (!name) return;
      const how = shareChainFile(name);
      const msg = host.querySelector('[data-k="chainmsg"]');
      if (msg) msg.textContent = how === "native" ? `Sharing ${name}…` : `Downloading ${name}…`;
    });
  }

  set(key, html) {
    const el = this.parts[key];
    if (el && el.innerHTML !== html) el.innerHTML = html;
  }

  setVisible(on) {
    if (on === this.visible) return;
    this.visible = on;
    clearInterval(this.timer);
    this.timer = null;
    if (!on) return;
    if (this.dot) this.dot.hidden = true;
    this.refresh();
    this.timer = setInterval(() => this.refresh(), POLL_MS);
  }

  async refresh() {
    const res = await api("GET", "/api/strategies");
    if (!res.ok) {
      this.set("sub", esc(errorText(res)));
      return;
    }
    this.paint(res.body);
  }

  /** A push from the app: repaint if shown, else mark the tab when a new idea came in. */
  onPush(msg) {
    this.data = msg;
    if (this.visible) this.paint(msg);
    else if (this.dot && (msg.alerts_sent || []).some((a) => a.event === "new")) this.dot.hidden = false;
  }

  paint(d) {
    this.data = d;
    if (d.enabled === false) {
      this.set("sub", "Off");
      this.set("status", '<div class="notice">Trading ideas is off in Settings. Turn it on to see the two paper strategies.</div>');
      ["graderule", "rules", "exit", "registered", "tally", "history", "shadow"].forEach((k) => this.set(k, ""));
      this.set("chain", chainHtml(d.chain));  // the recorder runs with the ideas off too
      return;
    }
    this.set("sub", `${esc(d.day)} · ${esc(d.phase)}`);
    this.set("status", this.statusHtml(d));
    this.set("graderule", d.grade_rule?.length ? `<details class="sg-plain sg-gr"><summary>How the confidence grade
      works</summary><ul class="sg-marks">${d.grade_rule.map((line) => `<li><span>${esc(line)}</span></li>`).join("")}
      </ul></details>` : "");
    const rows = d.rows || [];
    this.set("rules", d.rules.map((rule) => ruleHtml(rule, rows.filter((r) => r.rule === rule.key))).join(""));
    this.set("exit", d.exit_note ? `<div class="notice">${icon("clock")}<span>${esc(d.exit_note)}</span></div>` : "");
    const prints = d.rules.map((rule) => `${rule.name} ${rule.fingerprint}`).join(", ");
    this.set("registered", esc(`${d.registered?.note || ""} Registered settings fingerprints: ${prints}.`));
    this.set("tally", d.tally.map(tallyHtml).join(""));
    this.set("shadow", shadowHtml(d.shadow));
    this.set("chain", chainHtml(d.chain));
    this.set("history", d.history?.length ? `<ul class="sg-hist">${d.history.map(historyHtml).join("")}</ul>`
      : '<div class="empty small">No finished paper trade yet.</div>');
  }

  statusHtml(d) {
    const out = [];
    if (d.sample) {
      out.push(`<div class="notice warn">${icon("alert")}<span>Practice feed: the rows below are made up
        (EXAMPLE-A, B and C) to show how the tab works. Log in to Upstox or Kite for real ideas.</span></div>`);
    }
    if (d.feed?.name === "kite") out.push(`<div class="notice warn">${icon("alert")}<span>${esc(d.feed.note)}</span></div>`);
    if (d.news && d.news.state !== "ok" && !d.sample) out.push(`<div class="notice warn">${icon("alert")}<span>${esc(d.news.note)}</span></div>`);
    if (!d.alerts) out.push(`<div class="notice">${icon("bell")}<span>Alerts for these ideas are off in Settings, Trading ideas:
      the tab still fills in.</span></div>`);
    if (d.refs && !d.refs.ok && !d.sample) out.push(`<div class="notice warn">${icon("alert")}<span>${esc(d.refs.note)}</span></div>`);
    const gap = (g) => (g?.gap_pct == null ? "not known yet" : pct(g.gap_pct));
    const m = d.market || {};
    const n = d.nifty || {};
    const c = d.costs || {};
    const what = c.instrument === "futures" ? "stock future" : "intraday cash";
    out.push(`<div class="sg-facts">
      <div><small>Market gap</small><b class="num ${tone(m.gap_pct)}">${gap(m)}</b><small>${esc(m.note || "")}</small></div>
      <div><small>NIFTY's gap</small><b class="num ${tone(n.gap_pct)}">${gap(n)}</b><small>${esc(n.note || "")}</small></div>
      <div><small>15:29 prices</small><b>${d.sample ? "made up (practice)" : d.refs?.ok ? `kept for ${esc(d.refs.stocks)}`
        : "not recorded"}</b><small>the gaps' base, the session before</small></div>
      <div><small>NSE filings</small><b>${d.sample ? "none (practice)" : d.news?.state === "ok" ? "read all night"
        : "incomplete"}</b><small>${esc(d.universe)} stocks priced</small></div>
      <div class="wide"><small>Costs taken off</small><b class="num">${bps(c.round_trip_bps).replace("+", "")} a round
        trip</b><small>${what}, ${rupee(c.trade_value).replace("+", "")} a trade (the research's size): ${esc(c.note || "")}</small></div>
    </div>`);
    if (d.news?.state === "ok") out.push(`<small class="note">${esc(d.news.note)}</small>`);
    return out.join("");
  }
}

const SHELL = `
  <div class="flow-head"><h2>Trading ideas</h2><small data-k="sub"></small></div>
  <div class="bd-banner notice info"><svg class="ico"><use href="#i-info"/></svg><span>Paper trades only: the app places
    no order. Two strategies from earlier research, now tested forward here, after costs; the line above judges the
    zone alerts, and these keep their own tally below. Each idea says what to buy or sell, when to get in and out, and
    how confident the evidence lets the app be. Not financial advice.</span></div>
  <div class="sg-status" data-k="status"></div>
  <div data-k="graderule"></div>
  <div class="sg-rules" data-k="rules"></div>
  <div class="sg-status" data-k="exit"></div>
  <div class="block">
    <div class="block-head"><h2>Registered forward test</h2><small>paper trades in this app, after costs</small></div>
    <small class="note" data-k="registered"></small>
    <div class="sg-tallies" data-k="tally"></div>
    <small class="note">Counted: made under the registered settings, the night's NSE filings were read without a gap,
      and the gap was read from the 15:29 price the session before, as in the research. Entered in time: the idea came
      by 09:07, while the auction still took orders. 1 bps is 0.01% of the trade value: +50 bps on ₹2,00,000 is
      ₹1,000. A few trades say little: one trade can swing by more than the whole edge, so judge each strategy only
      once it has dozens.</small>
  </div>
  <div class="block">
    <div class="block-head"><h2>Shadow bucket</h2><small>NIFTY options paper experiments, never counted above</small></div>
    <div data-k="shadow"></div>
  </div>
  <div class="block">
    <div class="block-head"><h2>Option-chain recorder</h2><small>NIFTY options, read-only, one CSV a day</small></div>
    <div data-k="chain"></div>
  </div>
  <div class="block">
    <div class="block-head"><h2>Finished paper trades</h2><small>latest first</small></div>
    <div data-k="history"></div>
  </div>`;
