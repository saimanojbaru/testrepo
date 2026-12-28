// The tabs (0.22.0). A phone has four at the bottom: Signals, the home screen; Events; Market, which holds the Market
// and Flow screens; and Zones, which holds the zone scanner's Board, Chart, Alerts and Research. Under Market and
// Zones a strip of sub-tabs picks the screen, and each of the two opens on the screen you last had in it. Settings,
// Screens can hide Zones on this device: for the screen only, zone alerts and the zone forward test carry on.
// A computer keeps its three columns; the left column's switch drops Board and Research when Zones is hidden.
const $ = (id) => document.getElementById(id);
const ZONES_KEY = "obscan.zones";

export const HOME = "signals";

/** The bottom-bar tab each screen sits under. */
export const GROUP = Object.freeze({
  signals: "signals", news: "news", market: "market", flow: "market",
  board: "zones", chart: "zones", side: "zones", research: "zones",
});
const ZONE_LEFTS = new Set(["board", "research"]);  // the computer's left column has no Chart or Alerts: they stay
const lastIn = { market: "market", zones: "board" };

function setOn(button, on) {
  button.classList.toggle("on", on);
  if (on) button.setAttribute("aria-current", "page"); else button.removeAttribute("aria-current");
}

function zonesStored() {
  try {
    return localStorage.getItem(ZONES_KEY) !== "off";
  } catch {
    return true;  // private mode: shown
  }
}

/** Before anything loads: hide Zones at once if it was switched off, so the tab never flashes up. */
export function initTabs() {
  document.body.dataset.zones = zonesStored() ? "on" : "off";
}

/** Marks a phone screen as the one showing: its bottom-bar tab and, under Market or Zones, its sub-tab. */
export function markView(view) {
  const group = GROUP[view] || HOME;
  document.body.dataset.view = view;
  document.body.dataset.group = group;
  if (group in lastIn) lastIn[group] = view;
  for (const b of $("tabs").querySelectorAll("button")) {
    setOn(b, b.dataset.view ? b.dataset.view === view : b.dataset.group === group);
  }
  for (const b of $("subtabs").querySelectorAll("button")) setOn(b, b.dataset.view === view);
}

/** Marks the computer's left column. */
export function markLeft(left) {
  document.body.dataset.left = left;
  for (const b of $("leftSeg").querySelectorAll("button")) setOn(b, b.dataset.left === left);
}

function applyZones(shown, showView, showLeft) {
  document.body.dataset.zones = shown ? "on" : "off";
  try {
    localStorage.setItem(ZONES_KEY, shown ? "on" : "off");
  } catch { /* private mode: for this visit only */ }
  if (shown) return;
  if (GROUP[document.body.dataset.view] === "zones") showView(HOME);
  if (ZONE_LEFTS.has(document.body.dataset.left)) showLeft(HOME);
}

/**
 * The bars' taps, and the Zones switch in Settings, Screens.
 * @param {(view: string) => void} showView
 * @param {(left: string) => void} showLeft
 */
export function wireTabs(showView, showLeft) {
  $("tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b) showView(b.dataset.view || lastIn[b.dataset.group]);
  });
  $("subtabs").addEventListener("click", (e) => {
    const view = e.target.closest("button")?.dataset.view;
    if (view) showView(view);
  });
  $("leftSeg").addEventListener("click", (e) => {
    const left = e.target.closest("[data-left]")?.dataset.left;
    if (left) showLeft(left);
  });
  const box = $("showZones");
  box.checked = document.body.dataset.zones !== "off";
  box.addEventListener("change", () => applyZones(box.checked, showView, showLeft));
}
