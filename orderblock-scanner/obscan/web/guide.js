// The guide, in plain words: what the app is for, what each screen does and what each word means. Its text comes
// from the engine (/api/guide, obscan/guide.py), so the phone, the desktop and the Telegram bot say the same thing.
//
// On a touch screen the hover hints (the title of a button, a label or a number) never show, so pressing and
// holding anything that has one shows it in a hint at the bottom of the screen.
import { api } from "./transport.js";

const $ = (id) => document.getElementById(id);
const SEEN_KEY = "obscan.guideSeen";  // set once the first-run guide has been closed
const HOLD_MS = 450;                   // press and hold this long to see a hint
const MOVE_PX = 10;                    // a finger that moves this far is scrolling, not holding
const HINT_MS = 6000;                  // a hint stays up this long, or until the next touch
const CLICK_GUARD_MS = 400;            // the tap that ends a hold must not also press the button
const HINTED = "[title], [data-hint]";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

let guide = null;
let tab = "start";
let query = "";
let picked = null;  // the setup the grade sheet was opened from: { grade, checks: [{ key, label, ok }] }

async function load() {
  if (guide) return guide;
  const res = await api("GET", "/api/guide");
  if (res.ok) guide = res.body;
  return guide;
}

function startHtml(g) {
  const lines = g.start.map((line, i) => `<li${i === 0 ? ' class="g-verdict"' : ""}>${esc(line)}</li>`).join("");
  const bar = g.top_bar.map((b) => `<dt>${esc(b.label)}</dt><dd>${esc(b.text)}</dd>`).join("");
  return `<ol class="g-start">${lines}</ol><h3 class="g-h">The top bar</h3><dl class="g-dl">${bar}</dl>`;
}

function screensHtml(g) {
  return `<dl class="g-dl g-screens">${g.screens.map((s) =>
    `<dt id="g-${esc(s.key)}">${esc(s.title)}</dt><dd>${esc(s.text)}</dd>`).join("")}</dl>`;
}

/** Why grade A needs the afternoon: what a touch made by the hour it came, the hours before 13:00 apart from those
 * after it (in words as well as shade), each bar with its rupees written out. */
function whyTimeHtml(w) {
  if (!w?.hours?.length) return "";
  const top = Math.max(...w.hours.map((h) => Math.abs(h.r)), 0.01);
  const bar = (h) => `<li><span class="num">${esc(h.from)}–${esc(h.to)}</span><span class="g-bar" aria-hidden="true">`
    + `<i class="${h.r < 0 ? "neg" : ""}" style="width:${(Math.abs(h.r) / top * 100).toFixed(1)}%"></i></span>`
    + `<b class="num">${esc(h.rupees)}</b></li>`;
  const part = (rows, label, cls) => (rows.length ? `<li class="g-hh ${cls}">${esc(label)}</li>${rows.map(bar).join("")}`
    : "");
  const am = w.hours.filter((h) => !h.afternoon);
  const pm = w.hours.filter((h) => h.afternoon);
  return `<h3 class="g-h" id="g-why-time">${esc(w.title)}</h3><p class="g-p">${esc(w.text)}</p>
    <small class="g-axis">${esc(w.axis)}</small>
    <ol class="g-hours">${part(am, "Before 13:00: grade A not possible", "am")}${part(pm, "From 13:00: grade A possible",
  "pm")}</ol><p class="g-p">${esc(w.note)}</p>`;
}

function gradesHtml(g) {
  const sh = g.grades;
  if (!sh) return '<p class="empty">Not available.</p>';
  const names = Object.fromEntries(sh.checks.map((c) => [c.key, c.name]));
  const why = picked?.grade_why ? `<p>${esc(picked.grade_why)}</p>` : "";
  const mine = picked?.checks?.length ? `<div class="g-mine"><b>This setup: grade ${esc(picked.grade)}</b>${why}<ul>${picked
    .checks.map((c) => `<li class="${c.ok == null ? "na" : c.ok ? "ok" : "no"}"><i>${c.ok == null ? "?" : c.ok ? "✓"
      : "✗"}</i>${esc(names[c.key] || c.label)}<small>${c.ok == null ? "not known yet" : c.ok ? "passes" : "fails"}`
      + "</small></li>").join("")}</ul></div>` : "";
  const cards = sh.grades.map((x) => `<div class="g-grade"><span class="grade g${esc(x.grade)}">${esc(x.grade)}</span>
    <div><b>${esc(x.word)}</b><p>${esc(x.rule)}</p><p class="g-num">${esc(x.before)}</p><p>${esc(x.use)}</p></div></div>`)
    .join("");
  const checks = sh.checks.map((c) => `<dt>${esc(c.name)}</dt><dd>${esc(c.text)}</dd>`).join("");
  const tiers = sh.tiers.map((t) => `<dt>${esc(t.tier)}</dt><dd>${esc(t.text)}</dd>`).join("");
  return `<p class="g-lead">${esc(sh.lead)}</p>${mine}<div class="g-grades">${cards}</div>
    <p class="g-cost">${esc(sh.after_costs)}</p>
    <h3 class="g-h">The five checks</h3><dl class="g-dl">${checks}</dl>
    ${whyTimeHtml(sh.why_time)}
    <h3 class="g-h">R, in rupees</h3><p class="g-p">${esc(sh.r)}</p>
    <h3 class="g-h">No grade</h3><p class="g-p">${esc(sh.none)}</p>
    <h3 class="g-h">How loud an alert is: tiers</h3><dl class="g-dl">${tiers}</dl>
    <p class="g-do">${esc(sh.doing)}</p>`;
}

function wordsList(g) {
  const q = query.trim().toLowerCase();
  const named = (w) => w.term.toLowerCase().includes(q);  // words named by the search first, then those that use it
  const rows = !q ? g.words : [...g.words.filter(named), ...g.words.filter((w) => !named(w) && w.text.toLowerCase()
    .includes(q))];
  return rows.length ? `<dl class="g-dl g-words">${rows.map((w) => `<dt>${esc(w.term)}</dt><dd>${esc(w.text)}</dd>`)
    .join("")}</dl>` : `<p class="empty">No word matches "${esc(query)}".</p>`;
}

function wordsHtml(g) {
  return `<input id="guideFind" class="g-find" type="search" placeholder="Find a word: vwap, iv, 2R…"
    value="${esc(query)}" autocomplete="off" spellcheck="false" aria-label="find a word"><div id="guideWords">${wordsList(g)}</div>`;
}

function render(focus) {
  const body = $("guideBody");
  $("guideTabs").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.gtab === tab));
  if (!guide) { body.innerHTML = '<p class="empty">Loading…</p>'; return; }
  body.innerHTML = tab === "screens" ? screensHtml(guide) : tab === "words" ? wordsHtml(guide)
    : tab === "grades" ? gradesHtml(guide) : startHtml(guide);
  body.scrollTop = 0;
  const here = focus && document.getElementById(`g-${focus}`);
  if (here) { here.classList.add("g-here"); here.scrollIntoView({ block: "start" }); }
}

/** Open the guide on a section; on Screens, ``focus`` scrolls to one screen (a view key such as "flow"). */
export async function openGuide(section = "start", focus = null, setup = null) {
  tab = section;
  picked = setup;
  if (!$("guide").open) $("guide").showModal();
  render();
  await load();
  render(focus);
}

/** The Grades sheet once the guide has loaded (null until then), for the words beside a grade on a card. */
export function gradeSheetNow() {
  return guide?.grades || null;
}

/** What A, B and C mean; opened from a card, with that setup's checks at the top. */
export function openGrades(setup = null) {
  return openGuide("grades", null, setup);
}

function closeGuide() {
  $("guide").close();
}

// ----- press and hold: the hint behind a label, on a touch screen ---------------------------------------------
function wireHints() {
  const toast = $("hint");
  let timer = 0;
  let hideTimer = 0;
  let from = null;
  let heldEl = null;  // what the last hold showed a hint for: the click that ends that hold must not also press it
  const cancel = () => { clearTimeout(timer); timer = 0; from = null; };
  const hide = () => { clearTimeout(hideTimer); toast.hidden = true; };
  const show = (text, el) => {
    (el.closest("dialog[open]") || document.body).append(toast);  // an open dialog sits above the page
    toast.textContent = text;
    toast.hidden = false;
    clearTimeout(hideTimer);
    hideTimer = setTimeout(hide, HINT_MS);
  };
  document.addEventListener("touchstart", (e) => {
    hide();
    heldEl = null;
    const el = e.touches.length === 1 ? e.target.closest?.(HINTED) : null;
    const text = el && (el.getAttribute("data-hint") || el.getAttribute("title"));
    if (!text) { cancel(); return; }
    from = { x: e.touches[0].clientX, y: e.touches[0].clientY };
    clearTimeout(timer);
    timer = setTimeout(() => { timer = 0; heldEl = el; show(text, el); }, HOLD_MS);
  }, { passive: true });
  document.addEventListener("touchmove", (e) => {
    if (!from) return;
    const t = e.touches[0];
    if (Math.hypot(t.clientX - from.x, t.clientY - from.y) > MOVE_PX) cancel();
  }, { passive: true });
  document.addEventListener("touchend", (e) => {
    cancel();
    if (!heldEl) return;
    e.preventDefault();  // a hold shows the hint; it does not also press what was held
    const held = heldEl;
    setTimeout(() => { if (heldEl === held) heldEl = null; }, CLICK_GUARD_MS);
  }, { passive: false });
  document.addEventListener("touchcancel", cancel, { passive: true });
  document.addEventListener("click", (e) => {  // only the held element's own click is swallowed, never another tap
    if (heldEl && heldEl.contains(e.target)) { e.preventDefault(); e.stopPropagation(); heldEl = null; }
  }, true);
  document.addEventListener("contextmenu", (e) => {
    if (e.target.closest?.(HINTED)) e.preventDefault();  // no copy menu over a hint
  });
  document.addEventListener("click", () => { if (!heldEl) hide(); });  // any other tap puts the hint away
}

export function wireGuide() {
  // After the first run the ? button explains the screen you are on, unless you were last looking up a word.
  $("guideBtn").addEventListener("click", () => openGuide(tab === "words" ? "words" : "screens",
    document.body.dataset.view));
  $("guideClose").addEventListener("click", closeGuide);
  $("guide").addEventListener("close", () => {
    try { localStorage.setItem(SEEN_KEY, "1"); } catch { /* private mode: it opens again next time */ }
  });
  $("guideTabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-gtab]");
    if (!b) return;
    tab = b.dataset.gtab;
    render();
  });
  $("guideBody").addEventListener("input", (e) => {
    if (e.target.id !== "guideFind" || !guide) return;
    query = e.target.value;
    $("guideWords").innerHTML = wordsList(guide);
  });
  // Any "What A, B and C mean" button opens the Grades sheet; a card's own button adds its setup's checks first.
  document.addEventListener("click", (e) => {
    if (!e.defaultPrevented && e.target.closest?.("[data-grades]")) openGrades();
  });
  wireHints();
  load();  // fetched early so a card can put the grade in words before the guide is ever opened
  let seen = false;
  try { seen = localStorage.getItem(SEEN_KEY) === "1"; } catch { /* private mode */ }
  if (!seen) openGuide("start");
}
