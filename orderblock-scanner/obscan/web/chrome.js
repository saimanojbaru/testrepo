// The phone's top bar and the two lines under it (0.13.0). The bar names the tab you are on and says in one line
// what the tab is for. The data line starts with the exchange clock. Breadth, the market's count of stocks up and
// down, heads the Market tab. The paper-only line keeps its verdict on screen and opens its reason with Why.
// A computer keeps its own bar: three columns, each under its own heading.
const $ = (id) => document.getElementById(id);
const PHONE = window.matchMedia("(max-width: 900px)");

/** The screen's name and its one-line purpose, both read from the button that opens it: in the bottom bar for
 *  Signals and Events, in the sub-tab strip for the screens under Market and Zones (0.22.0). test_guide keeps the
 *  purposes equal to guide.py's TAB_PURPOSE. */
export function paintHead(view) {
  const tab = document.querySelector(`#tabs button[data-view="${view}"], #subtabs button[data-view="${view}"]`);
  if (!tab) return;
  $("pageTitle").textContent = tab.querySelector("span")?.textContent || view;
  $("pagePurpose").textContent = tab.dataset.purpose || "";
}

/** The exchange time (IST) of the latest price: in the top bar on a computer, at the start of the data line on a
 *  phone. */
export function setClock(text) {
  $("clock").textContent = text;
  $("lineClock").textContent = text;
}

/** Whether prices are arriving: the dot by the clock, and on a phone the data line's clock, which says offline. */
/**
 * Paints the data line: its level (ok, warn or bad) and its words, one span per part. A phone breaks the line between
 * parts, never inside one, so a warning added at the end (a large gap, a stale price) wraps to the next line instead
 * of hiding behind an ellipsis. Read as text it is one line: "Data OK · 0 gaps in 30 min · 0 corporate-action cuts
 * today". The offline mark set by setConnection stays.
 * @param {"ok"|"warn"|"bad"} level
 * @param {string[]} parts
 */
export function setDataLine(level, parts) {
  const line = $("dataLine");
  line.classList.remove("ok", "warn", "bad");
  line.classList.add(level);
  const nodes = parts.flatMap((part, i) => {
    const span = document.createElement("span");
    span.textContent = i < parts.length - 1 ? `${part} ·` : part;
    return i ? [" ", span] : [span];
  });
  $("dataLineText").replaceChildren(...nodes);
}

export function setConnection(up) {
  $("connDot").classList.toggle("ok", up);
  $("dataLine").classList.toggle("offline", !up);
}

// Breadth is market content on a phone and a status on a computer: the same element moves to where it belongs.
function placeBreadth() {
  const breadth = $("breadth");
  if (PHONE.matches) $("breadthSlot").append(breadth);
  else document.querySelector(".appbar .bar-actions").before(breadth);
}

export function wireChrome() {
  placeBreadth();
  PHONE.addEventListener("change", placeBreadth);
  paintHead(document.body.dataset.view);
  $("fitnessWhy").addEventListener("click", () => {
    const open = $("fitness").classList.toggle("open");
    $("fitnessWhy").setAttribute("aria-expanded", String(open));
  });
}
