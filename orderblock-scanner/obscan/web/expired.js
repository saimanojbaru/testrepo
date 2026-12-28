// Settings, Tools: Fetch expired option history. The engine (obscan/expireddesk.py) does the work with the app's own
// Upstox login, read-only and only outside 09:00-15:31 on trading days; this screen shows where it is and sends Test,
// Start or Resume, Stop and Clear. It asks the engine every 3 seconds while it is open, never in the background.
import { api, errorText, isNative, shareSaved } from "./transport.js";
import { esc } from "./market.js";

const $ = (id) => document.getElementById(id);
const POLL_MS = 3000;
const SHARE_MAX = 50;  // MainActivity's share sheet takes at most this many
const CLEAR_ARM_MS = 5000;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
let timer = 0;
let current = null;
let setsDrawn = false;
let clearArmed = 0;

const count = (x) => Number(x || 0).toLocaleString("en-IN");
const mb = (bytes) => `${(Number(bytes || 0) / 1e6).toFixed(bytes < 1e7 ? 1 : 0)} MB`;

/** "2026-07-01T09:15:00+05:30" (already IST) as "1 Jul 2026, 09:15". */
function when(text) {
  const [day, time] = String(text || "").split("T");
  const [y, m, d] = day.split("-");
  return y && time ? `${Number(d)} ${MONTHS[Number(m) - 1]} ${y}, ${time.slice(0, 5)}` : "";
}

function hours(minutes) {
  const h = Math.floor(minutes / 60);
  const m = Math.round(minutes % 60);
  return h ? `about ${h} h ${m} min` : `about ${Math.max(1, m)} min`;
}

function say(text, ok = true) {
  $("exMsg").textContent = text;
  $("exMsg").className = `msg ${ok ? "ok" : "bad"}`;
}

function shareButton(uri) {
  return isNative && uri ? ` <button type="button" class="link" data-share="${esc(uri)}">Share</button>` : "";
}

function testHtml(t) {
  if (!t) return "";
  if (t.status === "running") return `<p class="ex-note">Testing one contract…</p>`;
  if (t.status === "failed") {
    return `<p class="ex-note" data-tone="warn">Test failed: ${esc(t.detail || "no reason given")}</p>`;
  }
  const file = t.file || {};
  return `<p class="ex-note" data-tone="ok">Test passed: ${esc(t.contract)} (${esc(t.target)}): `
    + `${count(t.rows)} one-minute rows from ${esc(when(t.first))} to ${esc(when(t.last))}; `
    + `${count(t.contracts)} contracts in that expiry. Saved as <span class="num">${esc(file.name || "")}</span> `
    + `in ${esc(String(file.where || "").replace(/\/[^/]*$/, ""))}.${shareButton(file.uri)}</p>`;
}

function filesHtml(v) {
  if (!v.files_total) return "";
  const rows = [...v.files].reverse().map((f) => `<li><span class="num">${esc(f.name)}</span> `
    + `<small>${mb(f.bytes)}</small>${shareButton(f.uri)}</li>`).join("");
  const more = v.files_total > v.files.length
    ? `<small>The last ${v.files.length} of ${count(v.files_total)} are listed here; Files shows them all.</small>` : "";
  const all = isNative && v.files.some((f) => f.uri)
    ? `<button type="button" id="exShareAll">Share the last ${Math.min(v.files.length, SHARE_MAX)}</button>` : "";
  const files = `${count(v.files_total)} file${v.files_total === 1 ? "" : "s"}`;
  const latest = v.files[v.files.length - 1];  // Android 9 and older keep them in the app's own folder
  const folder = String(latest?.where || "").replace(/\/[^/]*$/, "") || v.folder;
  return `<h4>Saved: ${files}, ${mb(v.files_bytes)}, in ${esc(folder)}</h4>${more}`
    + `<ul class="ex-files">${rows}</ul>${all}`;
}

function drawSets(v) {
  $("exSets").innerHTML = v.choices.map((c) => {
    const a = c.id === "A";
    return `<label class="check"><input type="checkbox" data-set="${esc(c.id)}"${a || v.sets.includes(c.id) ? " checked" : ""}`
      + `${a ? " disabled" : ""}> ${a ? "Set A" : "Set B"}: ${esc(c.label)}</label>`;
  }).join("");
  setsDrawn = true;
}

function chosenSets() {
  return ["A", ...[...document.querySelectorAll("#exSets input[data-set]:checked")]
    .map((el) => el.dataset.set).filter((id) => id !== "A")];
}

function paint(v) {
  current = v;
  if (!setsDrawn) drawSets(v);
  for (const box of document.querySelectorAll("#exSets input[data-set]")) {
    box.disabled = box.dataset.set === "A" || v.running;
  }
  $("exLogin").textContent = v.login ? "Upstox: logged in." : "Upstox: not logged in. Log in under Settings, Data "
    + "feed (the login ends every night at 03:30); a waiting job then carries on by itself.";
  $("exLogin").dataset.tone = v.login ? "" : "warn";
  const resumable = ["stopped", "paused"].includes(v.status);
  $("exTest").disabled = v.running || !v.login;
  $("exStart").textContent = resumable ? "Resume" : "Start";
  $("exStart").disabled = v.running || !v.login || v.test?.status !== "passed";
  $("exStop").disabled = !v.running || v.stopping;
  $("exClear").disabled = v.running || (v.status === "idle" && !v.expiries);
  const line = [v.line, v.requests ? `${count(v.requests)} requests, ${mb(v.bytes)} of answers (unpacked)` : ""]
    .filter(Boolean).join(" · ");
  $("exLine").textContent = line || (v.test?.status === "passed" ? "Ready: choose the sets and tap Start."
    : "Run Test (1 contract) first: it checks the login, Upstox Plus, the dates and the saving.");
  const reason = v.reason || (v.status === "done" ? "Done: every chosen expiry is saved." : "");
  $("exReason").textContent = reason;
  $("exReason").dataset.tone = v.status === "paused" ? "warn" : "";
  const left = [];
  if (v.requests_left > 0) {
    left.push(`${count(v.requests_left)} requests left: ${hours(v.minutes_left)} at Upstox's pace, plus the waits `
      + "for market hours and the next login");
  }
  if (v.unknown_expiries > 0) left.push(`${count(v.unknown_expiries)} expiries not counted yet`);
  $("exLeft").textContent = left.join("; ");
  const last = v.errors?.[v.errors.length - 1];
  $("exSkips").textContent = v.skipped && last
    ? `${count(v.skipped)} requests refused by Upstox and skipped (the last: ${last.what}: ${last.detail}).` : "";
  $("exTestResult").innerHTML = testHtml(v.test);
  $("exFiles").innerHTML = filesHtml(v);
}

async function refresh() {
  const res = await api("GET", "/api/expired");
  if (res.ok) paint(res.body);
  else say(errorText(res), false);
}

function poll() {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    await refresh();
    if ($("expired").open) poll();
  }, POLL_MS);
}

async function act(path, body) {
  say("");
  const res = await api("POST", path, body || {});
  if (!res.ok) {
    say(errorText(res), false);
    return;
  }
  paint(res.body);
  poll();
}

/** Clear forgets the job's place and its unsaved rows, so it takes a second tap within 5 seconds. */
function clearTapped() {
  const button = $("exClear");
  if (Date.now() - clearArmed > CLEAR_ARM_MS) {
    clearArmed = Date.now();
    button.textContent = "Tap again to clear";
    say("Clear forgets where the job is and the rows not yet saved. Saved files and the test stay.", false);
    setTimeout(() => { button.textContent = "Clear"; }, CLEAR_ARM_MS);
    return;
  }
  clearArmed = 0;
  button.textContent = "Clear";
  setsDrawn = false;
  act("/api/expired/clear");
}

function share(uris) {
  if (!shareSaved(uris)) say("Sharing works in the Android app; here the files are in the folder above.", false);
}

export async function openExpired() {
  $("settings")?.close();
  setsDrawn = false;
  say("");
  $("expired").showModal();
  await refresh();
  poll();
}

export function wireExpired() {
  const dialog = $("expired");
  if (!dialog) return;
  $("exOpen").addEventListener("click", openExpired);
  $("exClose").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => clearTimeout(timer));
  $("exTest").addEventListener("click", () => act("/api/expired/test"));
  $("exStart").addEventListener("click", () => act("/api/expired/start", { sets: chosenSets() }));
  $("exStop").addEventListener("click", () => act("/api/expired/stop"));
  $("exClear").addEventListener("click", clearTapped);
  dialog.addEventListener("click", (e) => {
    const one = e.target.closest("[data-share]");
    if (one) share([one.dataset.share]);
    if (e.target.id === "exShareAll" && current) {
      share(current.files.map((f) => f.uri).filter(Boolean).slice(-SHARE_MAX));
    }
  });
}
