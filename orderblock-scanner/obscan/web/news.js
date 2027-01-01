// The Events tab: news from every source as it arrives, day and night (NSE filings; market, economy and company
// news; the RBI; the US Fed, BBC Business and crude). Each row says when it came (before the open, market hours...)
// and shows three times to the second, Indian time: the source's own, when this app recorded it, and the gap. Under
// the headline, May move lists the sectors and F&O stocks the item touches and why (obscan/newsimpact.py: textbook
// links, not tested), with each priced stock's live move. Display only: nothing here feeds an alert, a grade, a plan
// or the forward test (tests/test_news.py), and no row offers a trade. Every text a feed sends is escaped before it
// is drawn, and a link is kept only if it is http(s). With live news a row also shows the price of the stock or
// index it names, 2 minutes before the app recorded it and 30 minutes after: did the news come before the move?
// Every row has a live tracker (obscan/newstrack.py): a clock that ticks from the news time, and for the stocks it
// names or may move, the move since the news, in the 15 minutes before it and today, with the path from 15 minutes
// before to an hour after. The clocks tick here each second; the prices are fetched every few seconds.
import { esc } from "./market.js";
import { api, errorText, isNative, shareNewsFiles } from "./transport.js";

const SHOWN = 150;            // rows kept, as many as the server sends
const HOLD_MS = 4000;         // rows never move under a finger
const REFRESH_MS = 60000;     // every read is pushed; a full read each minute covers a dropped connection
const TRACK_MS = 5000;        // the trackers' prices
const TRACK_ROWS = 40;        // rows one refresh asks for: those on screen and a screen's height around them
const SCROLL_POLL_MS = 400;   // a refresh this long after scrolling stops, for the rows that came into view
const TICK_MS = 1000;         // the trackers' clocks
const FLAT_BPS = 20;          // under 0.2% is no clear move (obscan/newstrack.py)
const IST_SEC = 19800;
const DAY_SEC = 86400;
const FILTERS = [["all", "All"], ["linked", "Stocks"], ["mine", "Watchlist"], ["filing", "Filings"]];
const PICK = {
  all: () => true,
  linked: (r) => (r.impact?.links || []).length > 0,
  mine: (r) => r.mine || (r.linked_mine || []).length > 0,
  filing: (r) => r.kind === "filing",
};
const LINKS_SHOWN = 3;        // the strongest links on the row; the rest behind "more"
const SYMS_SHOWN = 4;         // stocks named on one link line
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

/** The same story from several sources (an outlet's markets and economy feeds, or a wire story many outlets carry)
 * is one row: the first to arrive, with when the others listed it. Filings stay one row each. */
const norm = (t) => String(t || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
function stories(rows) {
  const byTitle = new Map();
  for (const r of rows) {
    const k = r.kind === "filing" ? `f:${r.key}` : norm(r.title);
    if (byTitle.has(k)) byTitle.get(k).push(r); else byTitle.set(k, [r]);
  }
  return [...byTitle.values()].map((g) => {
    if (g.length === 1) return g[0];
    const [first, ...rest] = [...g].sort((a, b) => a.recorded - b.recorded);
    return { ...first, also: rest.map((x) => ({ name: sourceLabel(x), after: x.recorded - first.recorded })) };
  });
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

// ----- the live tracker: a clock since the news, and how its stocks have moved since ------------------------------
let skew = 0;                  // the app's clock minus this screen's, so every clock counts from the app's time
const nowSec = () => Date.now() / 1000 + skew;

/** How long ago, as the tracker's clock writes it: "4:32", "1:04:32", "2 d 3 h" (obscan.newstrack.clock_text). */
function clockText(sec) {
  const t = Math.max(0, Math.floor(sec));
  if (t >= DAY_SEC) return `${Math.floor(t / DAY_SEC)} d ${Math.floor((t % DAY_SEC) / 3600)} h`;
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const two = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${two(m)}:${two(t % 60)}` : `${m}:${two(t % 60)}`;
}

/** Time to the next open: a ticking clock within a day, else the day and time ("Mon 09:15"). */
function untilText(at, now) {
  if (at - now < DAY_SEC) return `in ${clockText(at - now)}`;
  return new Date((at + IST_SEC) * 1000).toLocaleString("en-IN",
    { weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "UTC" });
}

/** A stock's path: a minute a step from 15 minutes before the news to an hour after, the news as a dashed line, the
 * price before it as a faint level; the end dot is now. Numbers sit beside it in words, so the drawing is extra. */
function sparkHtml(p, since) {
  const vals = p?.values || [];
  const nums = vals.filter((v) => v != null);
  if (nums.length < 2) return '<span class="nw-spark none" aria-hidden="true"></span>';
  const W = 150;
  const H = 28;
  const step = W / ((p.slots || 76) - 1);
  const lo = Math.min(-FLAT_BPS, ...nums);
  const hi = Math.max(FLAT_BPS, ...nums);
  const x = (i) => (i * step).toFixed(1);
  const y = (v) => (2 + ((hi - v) / (hi - lo)) * (H - 4)).toFixed(1);
  const pts = vals.map((v, i) => (v == null ? null : `${x(i)},${y(v)}`)).filter(Boolean);
  const end = vals.length - 1 - [...vals].reverse().findIndex((v) => v != null);
  return `<svg class="nw-spark ${tone(since)}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">`
    + `<line class="z" x1="0" x2="${W}" y1="${y(0)}" y2="${y(0)}"/>`
    + `<line class="m" x1="${x(p.mark)}" x2="${x(p.mark)}" y1="0" y2="${H}"/>`
    + `<polyline points="${pts.join(" ")}"/><circle cx="${x(end)}" cy="${y(vals[end])}" r="2.2"/></svg>`;
}

/** Whether the price moved before the news, after it, both or neither, in words; with the link's direction when it
 * has one. Under 0.2% is no clear move. It reads the prices; it does not say the news caused the move. */
function trackWords(s) {
  const plain = { waits: "measured from the next open", "no ref": "no price from before the news",
    "no price": "no live price" };
  if (plain[s.state]) return ["", plain[s.state]];
  const after = s.since != null && Math.abs(s.since) >= FLAT_BPS;
  const before = s.pre != null && Math.abs(s.pre) >= FLAT_BPS;
  if (!after) {
    if (before) return ["", "moved before the news, little since: maybe expected or already out"];
    return ["", `no clear move ${s.pre == null ? "since the news" : "before or since the news"} (under 0.2%)`];
  }
  const up = s.since > 0;
  const link = !s.effect ? "" : s.since * s.effect > 0 ? ", the way the link says" : ", against the link";
  return [up ? "up" : "down", `${up ? "▲ up" : "▼ down"} since the news${link}${before ? "; it moved before it too"
    : ""}`];
}

function trackStockHtml(s) {
  const [cls, words] = trackWords(s);
  const pre = s.pre == null ? "" : `<span class="${Math.abs(s.pre) >= FLAT_BPS ? "nw-pre-big" : ""}">15 min before `
    + `the news <b class="num ${tone(s.pre)}">${pct(s.pre)}</b></span>`;
  const day = s.day == null ? "" : `<span>today <b class="num ${tone(s.day)}">${pct(s.day)}</b></span>`;
  return `<div class="nw-tk"><b class="nw-tk-sym">${esc(s.symbol)}</b>${sparkHtml(s.path, s.since)}`
    + `<span class="nw-tk-v"><b class="num ${tone(s.since)}">${pct(s.since)}</b> <small>since</small></span>`
    + `<small class="nw-tk-w ${cls}">${esc(words)}</small>`
    + `${pre || day ? `<small class="nw-tk-x">${pre}${pre && day ? " · " : ""}${day}</small>` : ""}</div>`;
}

const FEED_TEXT = { stale: "no fresh prices from the feed", none: "no live prices yet" };

/** The tracker under a row's headline. Without a stock the app prices it is the clock alone. */
function trackHtml(r, mode) {
  const t = r.track;
  const t0 = t ? t.t0 : (r.published != null && r.published <= r.recorded ? r.published : r.recorded);
  const now = nowSec();
  const from = t && t.basis === "app" ? "since the app got it" : "since the news";
  const stocks = t?.stocks || [];
  let feed = "";
  if (stocks.length && t.feed === "shut" && t.opens) {
    feed = `<span class="nw-feed shut">market shut · opens <b class="num" data-at="${t.opens}">`
      + `${untilText(t.opens, now)}</b></span>`;
  } else if (stocks.length && t.feed === "live") {
    feed = `<span class="nw-feed live">${mode === "sample" ? "practice prices" : "live"}</span>`;
  } else if ((r.impact?.links || []).length && FEED_TEXT[t?.feed || "none"]) {
    feed = `<span class="nw-feed">${FEED_TEXT[t?.feed || "none"]}</span>`;
  }
  const market = t?.market && t.market.since != null ? `<small class="nw-tk-m">Market (${esc(t.market.symbol)}) `
    + `<b class="num ${tone(t.market.since)}">${pct(t.market.since)}</b> ${from}: a stock that moves the same `
    + "way may just be moving with the market.</small>" : "";
  return `<div class="nw-tk-head">${icon("clock")}<b class="num nw-clock" data-t0="${t0}">${clockText(now - t0)}</b>`
    + `<span>${from}</span>${feed}</div>${stocks.map(trackStockHtml).join("")}${market}`;
}

// ----- May move: the sectors and stocks an item touches, each link with its verdict in words ----------------------

/** A link's verdict as a mark and words, so it never rests on colour alone. */
function verdict(l) {
  if (l.kind === "named") {
    if (l.effect > 0) return ["up", "▲", "good news for it"];
    if (l.effect < 0) return ["down", "▼", "bad news for it"];
    return ["", "●", ""];
  }
  if (l.effect > 0) return ["up", "▲", "likely helped"];
  if (l.effect < 0) return ["down", "▼", "likely hurt"];
  if (l.kind === "theme" && l.when_up) return ["", "↕", `${l.when_up > 0 ? "helped" : "hurt"} when ${l.rises}`];
  return ["", "↕", "either way"];
}

/** A stock on a link line, with its live move: since the news when the row has that, else today. */
function symHtml(sym, r, since) {
  const m = r.moves?.[sym];
  const v = m ? (since ? m.since : m.day) : null;
  const mine = (r.watched || []).includes(sym);
  return `<span class="nw-sym${mine ? " mine" : ""}"${mine ? ' title="on your watchlist"' : ""}>${esc(sym)}`
    + ` <i class="num ${tone(v)}" data-mv="${esc(sym)}">${v != null ? pct(v) : ""}</i></span>`;
}

function linkHtml(l, r, since) {
  const [cls, mark, words] = verdict(l);
  const syms = l.symbols.slice(0, SYMS_SHOWN).map((x) => symHtml(x, r, since)).join("");
  const extra = l.symbols.length > SYMS_SHOWN ? `<small>+${l.symbols.length - SYMS_SHOWN} more</small>` : "";
  const theme = l.kind === "theme" ? `<small class="nw-th">${esc(l.theme)}</small>` : "";
  const basis = l.kind === "theme" ? `${esc(l.theme)}: a textbook link, not tested by the app.`
    : l.kind === "peer" ? "Read-across: a textbook link, not tested by the app."
      : "Read from the item's own words, not tested by the app.";
  return `<details class="nw-link"><summary><span class="nw-mark ${cls}" aria-hidden="true">${mark}</span>`
    + `<span class="nw-lt">${theme}<b>${esc(l.label)}</b>${words ? ` <span class="nw-vw ${cls}">${esc(words)}</span>` : ""}`
    + `</span><span class="nw-syms">${syms}${extra}</span></summary>`
    + `<p>${esc(l.why)}</p><small>${basis}</small></details>`;
}

/** What the % on the May move lines is measured from: the news (or, without its time, the app getting it), or today. */
function liveKey(r, since) {
  if (!since) return "% today";
  return `% since ${r.track?.basis === "app" ? "the app got it" : "the news"}, ${hms(r.track?.t0 ?? r.recorded)}`;
}

function impactHtml(r) {
  const links = r.impact?.links || [];
  if (!links.length) return "";
  const moves = Object.values(r.moves || {});
  const since = moves.some((m) => m.since != null);
  const key = !moves.length ? "" : `<small class="nw-live">${liveKey(r, since)}</small>`;
  const chips = (r.impact.sectors || []).map((x) => `<span class="nw-sec">${esc(x.label)}</span>`).join("");
  const rest = links.slice(LINKS_SHOWN);
  const more = rest.length ? `<details class="nw-more"><summary>${rest.length} more link${rest.length > 1 ? "s" : ""}`
    + `</summary>${rest.map((l) => linkHtml(l, r, since)).join("")}</details>` : "";
  const reach = (r.linked_mine || []).length
    ? `<p class="nw-reach">Reaches your watchlist: <b>${r.linked_mine.map(esc).join(", ")}</b></p>` : "";
  return `<div class="nw-impact"><div class="nw-ih"><b>May move</b>${key}</div>`
    + `${chips ? `<div class="nw-secs">${chips}</div>` : ""}`
    + `${links.slice(0, LINKS_SHOWN).map((l) => linkHtml(l, r, since)).join("")}${more}${reach}</div>`;
}

let rowMode = "live";           // practice or live, for the tracker's words

/** The list's rows carry no price paths (the tracker's refresh brings them, for the rows on screen): a row read
 * again keeps the paths the screen already has. */
function keepPaths(r, old) {
  const had = new Map((old?.track?.stocks || []).filter((s) => s.path).map((s) => [s.symbol, s.path]));
  if (!had.size || !r.track?.stocks) return r;
  const stocks = r.track.stocks.map((s) => (s.path || !had.has(s.symbol) ? s : { ...s, path: had.get(s.symbol) }));
  return { ...r, track: { ...r.track, stocks } };
}

function rowHtml(r) {
  const tags = r.symbols.slice(0, 4).map((s) => `<span class="tag">${esc(s)}</span>`).join("");
  const mine = r.mine ? '<span class="nw-mine">watchlist</span>' : "";
  const when = r.session_label ? `<span class="nw-when w-${esc(r.session)}">${esc(r.session_label)}</span>` : "";
  const reaches = r.mine || (r.linked_mine || []).length;
  const w = r.weights?.length ? `<small class="nw-weight">${esc(r.weights[0].symbol)} weighs ${r.weights
    .map((x) => `${x.pct.toFixed(1)}% of ${esc(x.index)}`).join(" · ")} (est.)</small>` : "";
  const notes = [];
  if (r.filed != null) {
    const by = r.source === "nse" ? "NSE published it" : "its listed time";
    const before = r.published == null ? "" : `, ${gapText(r.published - r.filed)} before ${by}`;
    notes.push(`Filed ${hms(r.filed)} (the time in the file's name)${before}.`);
  }
  if (r.backlog) notes.push("Already out when the app began reading: not counted in the typical gap.");
  if (r.also?.length) {
    notes.push(`Also from ${r.also.map((a) => `${esc(a.name)} (${gapText(a.after)} later)`).join(", ")}.`);
  }
  return `<article class="nw-row${reaches ? " mine" : ""}${r.backlog ? " bk" : ""}" data-key="${esc(r.key)}">
    <div class="nw-top"><span class="nw-src">${esc(sourceLabel(r))}</span>${when}${mine}<span class="nw-tags">${tags}</span></div>
    ${titleHtml(r)}${w}<div class="nw-trk" data-trk>${trackHtml(r, rowMode)}</div>${impactHtml(r)}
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
    this.sector = null;            // a sector key from the strip, or every sector
    this.visible = false;
    this.timer = null;
    this.ticker = null;            // the trackers' clocks, each second
    this.trackTimer = null;        // the trackers' prices, every few seconds
    this.trackSeq = 0;             // a refresh's answer is used only if no later one was asked for
    this.scrollPoll = null;
    this.holdUntil = 0;
    this.unseen = 0;               // fresh rows that arrived while the list was scrolled down
    this.cache = new Map();
    host.innerHTML = SHELL;
    const hold = () => { this.holdUntil = performance.now() + HOLD_MS; };
    host.addEventListener("pointerdown", hold, { passive: true });
    host.addEventListener("scroll", () => {
      hold();
      if (host.scrollTop < 40 && this.unseen) { this.unseen = 0; this.paintPill(); }
      clearTimeout(this.scrollPoll);
      this.scrollPoll = setTimeout(() => this.pollTrack(), SCROLL_POLL_MS);
    }, { passive: true });
    host.addEventListener("click", (e) => this.click(e));
    document.addEventListener("visibilitychange", () => { if (!document.hidden && this.visible) this.refresh(); });
  }

  setVisible(on) {
    if (on === this.visible) return;
    this.visible = on;
    for (const t of [this.timer, this.ticker, this.trackTimer]) clearInterval(t);
    clearTimeout(this.scrollPoll);
    this.timer = this.ticker = this.trackTimer = this.scrollPoll = null;
    if (!on) return;
    if (this.dot) this.dot.hidden = true;
    this.refresh();
    this.timer = setInterval(() => this.refresh(), REFRESH_MS);
    this.ticker = setInterval(() => this.tick(), TICK_MS);
    this.trackTimer = setInterval(() => this.pollTrack(), TRACK_MS);
  }

  /** Each tracker's clock, and the countdown to the open, a second on: text only, nothing is redrawn. */
  tick() {
    if (document.hidden) return;
    const now = nowSec();
    for (const el of this.host.querySelectorAll("[data-t0]")) el.textContent = clockText(now - Number(el.dataset.t0));
    for (const el of this.host.querySelectorAll("[data-at]")) el.textContent = untilText(Number(el.dataset.at), now);
  }

  /** The keys of the rows on screen and of a screen's height of rows above and below it, so a row scrolled into
   * view is already fresh; the list scrolls in its own box on the phone and with the page on a wide screen. */
  onScreen() {
    const box = this.host.getBoundingClientRect();
    const top = Math.max(box.top, 0);
    const bottom = Math.min(box.bottom, window.innerHeight);
    const reach = Math.max(bottom - top, 0);
    const keys = [];
    for (const el of this.host.querySelectorAll(".nw-row[data-key]")) {
      const r = el.getBoundingClientRect();
      if (r.height && r.bottom >= top - reach && r.top <= bottom + reach) keys.push(el.dataset.key);
      if (keys.length >= TRACK_ROWS) break;
    }
    return keys;
  }

  /** The trackers' numbers for the rows on screen: each row's block and its May move figures, changed in place
   * (an open line stays open and the list does not move). */
  async pollTrack() {
    if (document.hidden || !this.visible) return;
    const keys = this.onScreen();
    if (!keys.length) return;
    const seq = ++this.trackSeq;
    const res = await api("GET", `/api/news/track?keys=${encodeURIComponent(keys.join("\n"))}`);
    if (!res.ok || seq !== this.trackSeq) return;
    if (res.body.now) skew = res.body.now - Date.now() / 1000;
    for (const [key, t] of Object.entries(res.body.items || {})) {
      const r = this.rows.get(key);
      if (!r) continue;
      const { moves, ...track } = t;
      const row = { ...r, track, moves };
      this.rows.set(key, row);
      this.paintTrack(row);
    }
  }

  paintTrack(r) {
    const el = this.host.querySelector(`.nw-row[data-key="${CSS.escape(r.key)}"]`);
    if (!el) return;
    const box = el.querySelector("[data-trk]");
    if (box) box.innerHTML = trackHtml(r, rowMode);
    const since = Object.values(r.moves || {}).some((m) => m.since != null);
    for (const i of el.querySelectorAll("[data-mv]")) {
      const m = r.moves?.[i.dataset.mv];
      const v = m ? (since ? m.since : m.day) : null;
      i.textContent = v != null ? pct(v) : "";
      i.className = `num ${tone(v)}`;
    }
    const key = el.querySelector(".nw-live");
    if (key) key.textContent = liveKey(r, since);
  }

  async refresh() {
    if (document.hidden) return;
    const res = await api("GET", "/api/news");
    if (res.ok) { this.take(res.body); this.error = null; } else { this.error = errorText(res); }
    this.paint(true);
    this.pollTrack();  // the price paths of the rows on screen
  }

  /** A read's push: its new rows join the list, and every source's state is replaced. A price check's push
   * (``refresh``) updates rows already on the list in place: it adds none and marks nothing as new. */
  onPush(msg) {
    if (msg.refresh) {
      for (const r of msg.items || []) {
        if (this.rows.has(r.key)) this.rows.set(r.key, keepPaths(r, this.rows.get(r.key)));
      }
      const { items: _items, refresh: _refresh, ...meta } = msg;
      if (this.meta) this.meta = { ...this.meta, sources: meta.sources, now: meta.now };
      if (this.visible) this.paint();
      return;
    }
    const fresh = this.take(msg).filter((r) => !r.backlog);
    if (!fresh.length && !this.visible) return;
    if (!this.visible && this.dot && fresh.some(PICK.mine)) this.dot.hidden = false;
    if (this.visible && fresh.length && this.host.scrollTop >= 40) { this.unseen += fresh.length; }
    if (this.visible) this.paint();
  }

  /** Merges a message into the list and returns the rows it added. */
  take(msg) {
    const before = this.rows;
    if (!msg.partial) this.rows = new Map();
    const added = (msg.items || []).filter((r) => !this.rows.has(r.key));
    for (const r of msg.items || []) this.rows.set(r.key, keepPaths(r, before.get(r.key)));
    if (this.rows.size > SHOWN) {
      const keep = [...this.rows.values()].sort((a, b) => sortTime(b) - sortTime(a)).slice(0, SHOWN);
      this.rows = new Map(keep.map((r) => [r.key, r]));
    }
    const { items: _items, ...meta } = msg;
    this.meta = meta;
    rowMode = meta.mode === "sample" ? "sample" : "live";
    if (meta.now) skew = meta.now - Date.now() / 1000;
    return added;
  }

  click(e) {
    const filter = e.target.closest("[data-nfilter]")?.dataset.nfilter;
    if (filter) { this.filter = filter; this.paint(true); return; }
    const sector = e.target.closest("[data-nsector]");
    if (sector) { this.sector = sector.dataset.nsector || null; this.paint(true); return; }
    if (e.target.closest("[data-nshare]")) { this.share(); return; }
    if (e.target.closest("[data-k=pill]")) {
      this.unseen = 0;
      this.paintPill();
      this.host.scrollTo({ top: 0, behavior: "smooth" });
    }
  }

  /** Share (Download on a computer): the last 7 days of saved items, as one CSV the engine writes first. */
  async share() {
    const button = this.host.querySelector("[data-nshare]");
    const msg = this.host.querySelector('[data-k="sharemsg"]');
    button.disabled = true;
    msg.textContent = "Preparing the last 7 days…";
    const res = await api("POST", "/api/news/export", {});
    button.disabled = false;
    const x = res.ok ? res.body : null;
    if (!x || x.error) { msg.textContent = x ? x.error : errorText(res); return; }
    if (!x.name) {
      msg.textContent = "Nothing saved in the last 7 days yet. The app saves the live news it reads, not practice items.";
      return;
    }
    const prices = x.prices?.name ? x.prices : null;  // the price record: only when those days hold a check
    const how = shareNewsFiles(prices ? [x.name, prices.name] : [x.name]);
    const count = (n, what) => `${n.toLocaleString("en-IN")} ${what}${n === 1 ? "" : "s"}`;
    msg.textContent = `${how === "native" ? "Sharing" : "Downloading"} ${count(x.rows, "saved item")}${
      prices ? ` and ${count(prices.rows, "price check")}` : ""}, ${x.from} to ${x.to}…${
      prices ? "" : " No price check was made in these days, so there is no price file."}`;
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
    this.set("banner", `${practice}<div class="notice info">${icon("info")}<span>Shown as it arrives, day and night.
      May move links are textbook, not tested: check the live % before acting. It changes no alert, grade or plan.
      </span></div>`);
    const sources = m.sources || [];
    const reading = sources.filter((s) => s.state === "ok").length;
    const all = stories([...this.rows.values()]).sort((a, b) => sortTime(b) - sortTime(a));
    this.set("sub", m.mode === "off" ? "off" : `${reading} of ${sources.length} source${sources.length === 1 ? "" : "s"} reading`
      + `${all.length ? ` · newest ${hms(Math.max(...all.map((r) => r.recorded)))}` : ""}`);
    this.set("filter", FILTERS.map(([k, label]) => `<button type="button" data-nfilter="${k}" class="${k === this.filter
      ? "on" : ""}" aria-pressed="${k === this.filter}">${label}<small class="num">${all.filter(PICK[k]).length}</small>`
      + "</button>").join(""));
    const base = all.filter(PICK[this.filter]);
    this.set("sectors", this.sectorStrip(base));
    const rows = this.sector ? base.filter((r) => (r.impact?.sectors || []).some((x) => x.key === this.sector)) : base;
    const today = dayOf(m.now);
    const groups = [];
    for (const r of rows) {
      const day = dayOf(sortTime(r));
      if (!groups.length || groups[groups.length - 1].day !== day) groups.push({ day, rows: [] });
      groups[groups.length - 1].rows.push(r);
    }
    const empty = m.mode === "off" ? esc(m.note || "Events are off.")
      : this.filter === "all" ? "Nothing yet: the first reads are on their way." : "Nothing in this filter yet.";
    const at = this.anchor();
    const open = [...this.host.querySelectorAll(".nw-row details[open]")].map((d) => {
      const row = d.closest(".nw-row");
      return [row.dataset.key, [...row.querySelectorAll("details")].indexOf(d)];
    });
    this.set("rows", groups.map((g) => `<section class="nw-day"><div class="bd-gh"><h3>${dayLabel(g.day, today)}</h3>`
      + `<small>${g.rows.length}</small></div>${g.rows.map(rowHtml).join("")}</section>`).join("")
      || `<div class="empty">${empty}</div>`);
    for (const [key, i] of open) {
      const d = this.host.querySelector(`.nw-row[data-key="${CSS.escape(key)}"]`)?.querySelectorAll("details")[i];
      if (d) d.open = true;
    }
    this.restore(at);
    this.set("sources", sources.length ? sourceGroups(sources) : '<div class="empty small">No source.</div>');
  }

  /** Every sector the listed items touch, most items first; tap one to see only its items. */
  sectorStrip(rows) {
    const counts = new Map();
    for (const r of rows) {
      for (const x of r.impact?.sectors || []) counts.set(x.key, { label: x.label, n: (counts.get(x.key)?.n || 0) + 1 });
    }
    if (this.sector && !counts.has(this.sector)) this.sector = null;
    if (!counts.size) return "";
    const chip = (key, label, n) => `<button type="button" data-nsector="${esc(key)}" class="${(this.sector || "") === key
      ? "on" : ""}" aria-pressed="${(this.sector || "") === key}">${esc(label)}${n == null ? "" : `<small class="num">${n}`
      + "</small>"}</button>`;
    return chip("", "Every sector", null) + [...counts.entries()].sort((a, b) => b[1].n - a[1].n)
      .map(([key, v]) => chip(key, v.label, v.n)).join("");
  }
}

/** The sources under their group's heading: filings, markets, economy and policy, companies, world. */
function sourceGroups(sources) {
  const groups = new Map();
  for (const s of sources) {
    const key = s.group || "markets";
    if (!groups.has(key)) groups.set(key, { name: s.group_name || key, list: [] });
    groups.get(key).list.push(s);
  }
  return [...groups.values()].map((g) => `<h3 class="nw-sg">${esc(g.name)}</h3><div class="nw-sources">`
    + `${g.list.map(sourceHtml).join("")}</div>`).join("");
}

const SHELL = `
  <div class="flow-head nw-head"><h2>Events</h2><small data-k="sub"></small>
    <button type="button" class="nw-share" data-nshare>${isNative ? "Share" : "Download"} 7 days</button>
    <small class="nw-share-msg" data-k="sharemsg" role="status"></small></div>
  <div class="nw-banner" data-k="banner"></div>
  <div class="seg nw-filter" data-k="filter" aria-label="show"></div>
  <div class="nw-strip" data-k="sectors" role="group" aria-label="sector"></div>
  <button type="button" class="nw-pill" data-k="pill" hidden></button>
  <div class="nw-rows" data-k="rows"></div>
  <div class="block">
    <div class="block-head"><h2>Sources</h2><small>each read on its own clock</small></div>
    <div class="nw-sgroups" data-k="sources"></div>
  </div>
  <small class="note nw-how"><b>May move</b>: the sectors and F&amp;O stocks an item touches, and why. <i>Named</i>:
    the item names the stock; when the wording is clear company news (an order won, profit up or down, a penalty, an
    FDA warning) it says good or bad news for it. <i>Theme</i> (small grey word above the group): the item is about
    something a group of stocks depends on, such as crude for fuel retailers, paint makers and airlines, the rupee for
    IT and pharma exporters, or rates for lenders and real estate. ▲ likely helped and ▼ likely hurt when the
    headline says which way the theme moved; ↕ when it does not, with which way the group usually goes. <i>Same
    sector</i>: results at one company often move its peers the same way, less strongly. Tap a line for why. These
    are textbook links, not tested by the app, and public news is usually priced within minutes: the % beside each
    stock is its live move (since the news when the app has a price from before it, else today), so you can see
    whether the market agrees before you act. Only stocks on the app's price feed have one (your watchlist, the
    indices and their members). <b>Live tracker</b> (the clock under each headline): how long the news has been out,
    counted from the source's own time (from when the app got it when the source gives none). For the stocks the
    item names or may move: the move since the news, from the last price in the minute before it; the 15 minutes
    before the news (a clear move there means it may have leaked or been expected); today's move; and a line from 15
    minutes before the news (the dashed line) to an hour after, the dot being now. News that came while the market
    was shut is measured from the close before it and starts at the next open, with a countdown. The market line
    (NIFTY since the news) shows whether a stock only moved with the market. With the link's direction it says
    whether the move went the way the link says or against it; it never says whether to trade. <b>When</b>: before the open, market hours (09:15 to 15:30), after the close,
    overnight (23:00 to 07:00) or weekend, by Indian time; exchange holidays are not known to the app.
    How to read the times (Indian time, to the second). <b>NSE published</b>: when NSE put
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
