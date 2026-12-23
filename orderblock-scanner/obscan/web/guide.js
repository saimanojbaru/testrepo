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

function wordsList(g) {
  const q = query.trim().toLowerCase();
  const rows = g.words.filter((w) => !q || w.term.toLowerCase().includes(q) || w.text.toLowerCase().includes(q));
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
  body.innerHTML = tab === "screens" ? screensHtml(guide) : tab === "words" ? wordsHtml(guide) : startHtml(guide);
  body.scrollTop = 0;
  const here = focus && document.getElementById(`g-${focus}`);
  if (here) { here.classList.add("g-here"); here.scrollIntoView({ block: "start" }); }
}

/** Open the guide on a section; on Screens, ``focus`` scrolls to one screen (a view key such as "flow"). */
export async function openGuide(section = "start", focus = null) {
  tab = section;
  if (!$("guide").open) $("guide").showModal();
  render();
  await load();
  render(focus);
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
  wireHints();
  let seen = false;
  try { seen = localStorage.getItem(SEEN_KEY) === "1"; } catch { /* private mode */ }
  if (!seen) openGuide("start");
}
