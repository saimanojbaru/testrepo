// The News tab: NSE filings and market headlines as they arrive. Each row shows three times to the second, Indian
// time: the source's own (when NSE or the outlet published it, or when GDELT saw it), when this app recorded it,
// and the gap between them. Display only: nothing here feeds an alert, a grade, a plan or the forward test
// (tests/test_news.py), and no row offers a trade. Every text a feed sends is escaped before it is drawn, and a
// link is kept only if it is http(s). With live news a row also shows the price of the stock or index it names,
// 2 minutes before the app recorded it and 30 minutes after: did the news come before the move?
import { esc } from "./market.js";
import { api, errorText } from "./transport.js";

const SHOWN = 150;            // rows kept, as many as the server sends
const HOLD_MS = 4000;         // rows never move under a finger
const REFRESH_MS = 60000;     // every read is pushed; a full read each minute covers a dropped connection
const IST_SEC = 19800;
const DAY_SEC = 86400;
const FILTERS = [["all", "All"], ["filing", "Filings"], ["headline", "Headlines"], ["mine", "Watchlist"]];
const STATE_TEXT = { ok: "Reading", error: "Not reachable", waiting: "Starting" };

const icon = (name) => `<svg class="ico"><use href="#i-${name}"/></svg>`;
const hms = (ts) => (ts == null ? "--:--:--" : new Date((ts + IST_SEC) * 1000).toISOString().slice(11, 19));
const dayOf = (ts) => Math.floor((ts + IST_SEC) / DAY_SEC);
const sortTime = (r) => (r.backlog && r.published != null ? r.published : r.recorded);
const safeHref = (url) => (/^https?:\/\/[^\s]+$/i.test(url || "") ? url : "");
const every = (sec) => (sec < 60 ? `${sec} s` : `${+(sec / 60).toFixed(1)} min`);
const pct = (bps) => (bps == null ? "--" : `${bps > 0 ? "+" : bps < 0 ? "−" : ""}${Math.abs(bps / 100).toFixed(2)}%`);
const tone = (bps) => (bps == null || Math.abs(bps) < 1 ? "" : bps > 0 ? "up" : "down");
const PRICE_WAIT = {
  waiting: (p) => `price check at ${hms(p.due)}`,
  "off feed": () => "not on the app's price feed (your watchlist and the members of the indices on it)",
  "no price": () => "no fresh price then (a gap in the feed)",
  missed: () => "not checked: the app was not running through the 30 minutes",
};

/** The gap as the server and Telegram write it: "14 s", "4 m 31 s", "2 h 05 m", "3 d". */
function gapText(gap) {
  if (gap == null) return "no time";
  const sign = gap < 0 ? "−" : "";
  const g = Math.abs(gap);
  const two = (n) => String(n).padStart(2, "0");
  if (g < 60) return `${sign}${g} s`;
  if (g < 3600) return `${sign}${Math.floor(g / 60)} m ${two(g % 60)} s`;
  if (g < 2 * DAY_SEC) return `${sign}${Math.floor(g / 3600)} h ${two(Math.floor((g % 3600) / 60))} m`;
  return `${sign}${Math.floor(g / DAY_SEC)} d`;
}

function dayLabel(day, today) {
  if (day === today) return "Today";
  if (day === today - 1) return "Yesterday";
  return new Date(day * DAY_SEC * 1000).toLocaleDateString("en-IN",
    { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
}

function sourceLabel(r) {
  if (r.source === "nse") return "NSE filing";
  if (r.source === "gdelt" && r.text) return `GDELT · ${r.text}`;  // the outlet GDELT found it at
  return r.source_name;
}

function titleHtml(r) {
  const head = r.kind === "filing"
    ? `<b>${esc(r.title)}</b>${r.text ? `<span>${esc(r.text)}</span>` : ""}` : `<b>${esc(r.title)}</b>`;
  const href = safeHref(r.link);
  return href ? `<a class="nw-title" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${head}</a>`
    : `<div class="nw-title">${head}</div>`;
}

/** One tag's price check: the move in the 2 minutes before the app got the item, and in the 30 minutes after. */
function priceHtml(p) {
  if (p.status === "ok") {
    const [cls, verdict] = !p.moved ? ["flat", "no real move"] : p.first ? ["first", "news came first"]
      : ["late", "price moved first"];
    return `<div class="nw-p"><b class="nw-p-sym">${esc(p.symbol)}</b>`
      + `<span>2 min before <b class="num ${tone(p.before)}">${pct(p.before)}</b></span>`
      + `<span>30 min after <b class="num ${tone(p.after)}">${pct(p.after)}</b></span>`
      + `<span>from minute 2 <b class="num ${tone(p.left)}">${pct(p.left)}</b>, costs ${(p.cost / 100).toFixed(2)}%</span>`
      + `<span class="nw-p-v ${cls}">${verdict}</span></div>`;
  }
  const text = PRICE_WAIT[p.status];
  return text ? `<div class="nw-p quiet"><b class="nw-p-sym">${esc(p.symbol)}</b><span>${text(p)}</span></div>` : "";
}

function rowHtml(r) {
  const tags = r.symbols.slice(0, 4).map((s) => `<span class="tag">${esc(s)}</span>`).join("");
  const mine = r.mine ? '<span class="nw-mine">watchlist</span>' : "";
  const w = r.weights?.length ? `<small class="nw-weight">${esc(r.weights[0].symbol)} weighs ${r.weights
    .map((x) => `${x.pct.toFixed(1)}% of ${esc(x.index)}`).join(" · ")} (est.)</small>` : "";
  const notes = [];
  if (r.filed != null) {
    const by = r.source === "nse" ? "NSE published it" : "its listed time";
    const before = r.published == null ? "" : `, ${gapText(r.published - r.filed)} before ${by}`;
    notes.push(`Filed ${hms(r.filed)} (the time in the file's name)${before}.`);
  }
  if (r.backlog) notes.push("Already out when the app began reading: not counted in the typical gap.");
  return `<article class="nw-row${r.mine ? " mine" : ""}${r.backlog ? " bk" : ""}" data-key="${esc(r.key)}">
    <div class="nw-top"><span class="nw-src">${esc(sourceLabel(r))}</span>${mine}<span class="nw-tags">${tags}</span></div>
    ${titleHtml(r)}${w}
    <dl class="nw-times num">
      <div><dt>${esc(r.time_label)}</dt><dd>${hms(r.published)}</dd></div>
      <div><dt>App recorded</dt><dd>${hms(r.recorded)}</dd></div>
      <div class="nw-gap"><dt>Gap</dt><dd>${gapText(r.gap)}</dd></div>
    </dl>${(r.price || []).map(priceHtml).join("")}${notes.length ? `<small class="nw-note">${notes.join(" ")}</small>`
      : ""}
  </article>`;
}

function sourceHtml(s) {
  const when = s.state === "error" ? `${esc(s.error)} · next try ${hms(s.next_at)}`
    : s.last_ok ? `checked ${hms(s.last_ok)}` : "first read starting";
  const since = s.reading_since ? ` · reading since ${hms(s.reading_since)}` : "";
  const typical = s.gap_n ? `Typical gap today ${gapText(s.median_gap)}, over ${s.gap_n} item${s.gap_n > 1 ? "s" : ""}`
    : "No gap measured yet today";
  const p = s.price;
  const price = p === undefined ? "" : !p || !p.checked ? '<small class="num">No price checked yet: it needs a stock or'
    + " index named in market hours, with the feed running.</small>"
    : `<small class="num nw-s-price">Price, last ${p.days} day${p.days > 1 ? "s" : ""}: ${p.checked} checked ·`
      + ` ${p.moved} moved 0.2%+ · news first in ${p.first} · ${p.beat} left enough after costs</small>`;
  return `<div class="nw-s s-${esc(s.state)}"><div class="nw-s-head"><b>${esc(s.name)}</b>`
    + `<span class="nw-state">${icon(s.state === "error" ? "alert" : s.state === "ok" ? "check" : "clock")}`
    + `${STATE_TEXT[s.state] || esc(s.state)}</span></div>`
    + `<small class="num">${when} · every ${every(s.every_sec)}${since}</small><small class="num">${typical}</small>`
    + `${price}</div>`;
}

export class NewsView {
  /** @param {HTMLElement} host @param {HTMLElement | null} dot the tab's mark for fresh news on the watchlist */
  constructor(host, dot) {
    this.host = host;
    this.dot = dot;
    this.rows = new Map();
    this.meta = null;
    this.error = null;
    this.filter = "all";
    this.visible = false;
    this.timer = null;
    this.holdUntil = 0;
    this.unseen = 0;               // fresh rows that arrived while the list was scrolled down
    this.cache = new Map();
    host.innerHTML = SHELL;
    const hold = () => { this.holdUntil = performance.now() + HOLD_MS; };
    host.addEventListener("pointerdown", hold, { passive: true });
    host.addEventListener("scroll", () => {
      hold();
      if (host.scrollTop < 40 && this.unseen) { this.unseen = 0; this.paintPill(); }
    }, { passive: true });
    host.addEventListener("click", (e) => this.click(e));
    document.addEventListener("visibilitychange", () => { if (!document.hidden && this.visible) this.refresh(); });
  }

  setVisible(on) {
    if (on === this.visible) return;
    this.visible = on;
    clearInterval(this.timer);
    this.timer = null;
    if (!on) return;
    if (this.dot) this.dot.hidden = true;
    this.refresh();
    this.timer = setInterval(() => this.refresh(), REFRESH_MS);
  }

  async refresh() {
    if (document.hidden) return;
    const res = await api("GET", "/api/news");
    if (res.ok) { this.take(res.body); this.error = null; } else { this.error = errorText(res); }
    this.paint(true);
  }

  /** A read's push: its new rows join the list, and every source's state is replaced. A price check's push
   * (``refresh``) updates rows already on the list in place: it adds none and marks nothing as new. */
  onPush(msg) {
    if (msg.refresh) {
      for (const r of msg.items || []) if (this.rows.has(r.key)) this.rows.set(r.key, r);
      const { items: _items, refresh: _refresh, ...meta } = msg;
      if (this.meta) this.meta = { ...this.meta, sources: meta.sources, now: meta.now };
      if (this.visible) this.paint();
      return;
    }
    const fresh = this.take(msg).filter((r) => !r.backlog);
    if (!fresh.length && !this.visible) return;
    if (!this.visible && this.dot && fresh.some((r) => r.mine)) this.dot.hidden = false;
    if (this.visible && fresh.length && this.host.scrollTop >= 40) { this.unseen += fresh.length; }
    if (this.visible) this.paint();
  }

  /** Merges a message into the list and returns the rows it added. */
  take(msg) {
    if (!msg.partial) this.rows = new Map();
    const added = (msg.items || []).filter((r) => !this.rows.has(r.key));
    for (const r of msg.items || []) this.rows.set(r.key, r);
    if (this.rows.size > SHOWN) {
      const keep = [...this.rows.values()].sort((a, b) => sortTime(b) - sortTime(a)).slice(0, SHOWN);
      this.rows = new Map(keep.map((r) => [r.key, r]));
    }
    const { items: _items, ...meta } = msg;
    this.meta = meta;
    return added;
  }

  click(e) {
    const filter = e.target.closest("[data-nfilter]")?.dataset.nfilter;
    if (filter) { this.filter = filter; this.paint(true); return; }
    if (e.target.closest("[data-k=pill]")) {
      this.unseen = 0;
      this.paintPill();
      this.host.scrollTo({ top: 0, behavior: "smooth" });
    }
  }

  set(key, html) {
    if (this.cache.get(key) === html) return;
    const el = this.host.querySelector(`[data-k="${key}"]`);
    if (!el) return;
    el.innerHTML = html;
    this.cache.set(key, html);
  }

  paintPill() {
    const pill = this.host.querySelector("[data-k=pill]");
    pill.hidden = !this.unseen;
    pill.textContent = `${this.unseen} new above`;
  }

  /** The first row on screen and where it sits, so new rows above it do not push it away. */
  anchor() {
    if (this.host.scrollTop < 40) return null;
    const top = this.host.getBoundingClientRect().top;
    const el = [...this.host.querySelectorAll(".nw-row")].find((x) => x.getBoundingClientRect().bottom > top);
    return el ? { key: el.dataset.key, offset: el.getBoundingClientRect().top - top } : null;
  }

  restore(a) {
    if (!a) return;
    const el = [...this.host.querySelectorAll(".nw-row")].find((x) => x.dataset.key === a.key);
    if (el) this.host.scrollTop += el.getBoundingClientRect().top - this.host.getBoundingClientRect().top - a.offset;
  }

  paint(force = false) {
    if (!force && performance.now() < this.holdUntil) {
      clearTimeout(this.retry);
      this.retry = setTimeout(() => this.paint(), HOLD_MS);
      return;
    }
    const m = this.meta;
    this.paintPill();
    if (!m) {
      this.set("rows", `<div class="empty">${this.error ? esc(this.error) : "Reading the sources…"}</div>`);
      return;
    }
    const practice = m.mode === "sample" ? `<div class="notice warn">${icon("alert")}<span>Practice: made-up sample
      items, not real news.</span></div>` : "";
    this.set("banner", `${practice}<div class="notice info">${icon("info")}<span>Shown as it arrives. It changes no
      alert, grade or plan.</span></div>`);
    const sources = m.sources || [];
    const reading = sources.filter((s) => s.state === "ok").length;
    const all = [...this.rows.values()].sort((a, b) => sortTime(b) - sortTime(a));
    this.set("sub", m.mode === "off" ? "off" : `${reading} of ${sources.length} source${sources.length === 1 ? "" : "s"} reading`
      + `${all.length ? ` · newest ${hms(Math.max(...all.map((r) => r.recorded)))}` : ""}`);
    const pick = { all: () => true, filing: (r) => r.kind === "filing", headline: (r) => r.kind === "headline",
      mine: (r) => r.mine };
    this.set("filter", FILTERS.map(([k, label]) => `<button type="button" data-nfilter="${k}" class="${k === this.filter
      ? "on" : ""}" aria-pressed="${k === this.filter}">${label}<small class="num">${all.filter(pick[k]).length}</small>`
      + "</button>").join(""));
    const rows = all.filter(pick[this.filter]);
    const today = dayOf(m.now);
    const groups = [];
    for (const r of rows) {
      const day = dayOf(sortTime(r));
      if (!groups.length || groups[groups.length - 1].day !== day) groups.push({ day, rows: [] });
      groups[groups.length - 1].rows.push(r);
    }
    const empty = m.mode === "off" ? esc(m.note || "News is off.")
      : this.filter === "all" ? "Nothing yet: the first reads are on their way." : "Nothing in this filter yet.";
    const at = this.anchor();
    this.set("rows", groups.map((g) => `<section class="nw-day"><div class="bd-gh"><h3>${dayLabel(g.day, today)}</h3>`
      + `<small>${g.rows.length}</small></div>${g.rows.map(rowHtml).join("")}</section>`).join("")
      || `<div class="empty">${empty}</div>`);
    this.restore(at);
    this.set("sources", sources.length ? sources.map(sourceHtml).join("") : '<div class="empty small">No source.</div>');
  }
}

const SHELL = `
  <div class="flow-head"><h2>News</h2><small data-k="sub"></small></div>
  <div class="nw-banner" data-k="banner"></div>
  <div class="seg nw-filter" data-k="filter" aria-label="show"></div>
  <button type="button" class="nw-pill" data-k="pill" hidden></button>
  <div class="nw-rows" data-k="rows"></div>
  <div class="block">
    <div class="block-head"><h2>Sources</h2><small>each read on its own clock</small></div>
    <div class="nw-sources" data-k="sources"></div>
  </div>
  <small class="note nw-how">How to read the times (Indian time, to the second). <b>NSE published</b>: when NSE put
    the filing out, from NSE's own feed. <b>Published</b>: the outlet's own time on its feed. <b>GDELT saw</b>: when the
    GDELT project's crawler first saw the story, in 15-minute batches, not the outlet's time. <b>App recorded</b>: when
    the reply reached this app, by this device's clock. <b>Gap</b>: recorded minus the source's time, which is the
    source's delay in listing the item plus up to one read of this app; a device clock that runs fast or slow shifts
    every gap the same way. Items already out when the app began reading (when it started, when a source was switched
    on, or after a break such as no network) are marked: their gap is time the app was not reading, so the typical gap
    leaves them out. <b>Price</b> (live news, market hours): the stock or index a row names, 2 minutes before the app
    recorded it and 30 minutes after, from the prices the app's feed already sends (the watchlist, the indices and
    their members). <i>News came first</i>: it moved at least 0.2% and at least half of that came after the app got
    the item. <i>From minute 2</i>: what was left to a fast trade, against a round trip's costs at your trade value;
    it says nothing about which way to trade. Rows from when the market was shut have no price line. By the time
    news reaches any app the market has often moved: it is context, not a signal.</small>`;
