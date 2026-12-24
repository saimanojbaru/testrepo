// Settings, App updates (the Android app only): checks GitHub for a newer version of the app and installs it in
// place, keeping its data. The Android shell does the work (Updater.kt, reached as window.ObscanUpdater) and reports
// each step as a state through window.__obscanUpdate; on a computer the card stays hidden.
const $ = (id) => document.getElementById(id);
const MB = 1024 * 1024;
const BUSY = new Set(["checking", "downloading", "installing", "confirm"]);

function hhmm(ms) {
  const d = new Date(ms);
  const day = d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
  return `${day}, ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function parse(text) {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function statusText(s) {
  if (s.message) return s.message;
  return s.checked_at ? `Last checked ${hhmm(s.checked_at)}.` : "Not checked yet.";
}

function paint(s) {
  if (!s) return;
  const busy = BUSY.has(s.phase);
  const latest = s.latest;
  $("upNow").textContent = `This app: ${s.installed?.name || "?"}`;
  $("upStatus").textContent = statusText(s);
  $("upStatus").dataset.tone = s.phase === "failed" ? "warn" : s.phase === "available" ? "new" : "";
  $("upCheck").disabled = busy;
  $("upOffer").hidden = !latest;
  if (latest) {
    const when = latest.published ? `, published ${latest.published}` : "";
    $("upNotesHead").textContent = `What is new in ${latest.name}${when}`;
    $("upNotes").textContent = latest.notes || "No notes with this release.";
    $("upInstall").textContent = `Download and install ${latest.name} (${(latest.size / MB).toFixed(1)} MB)`;
    $("upInstall").disabled = busy || !["available", "failed"].includes(s.phase);
  }
  const bar = $("upBar");
  bar.hidden = s.phase !== "downloading";
  bar.value = s.progress || 0;
  $("upAllow").hidden = !s.permission;
  $("upAuto").checked = Boolean(s.auto);
  const ready = s.phase === "available";
  $("settingsBtn").classList.toggle("has-update", ready);
  $("settingsBtn").setAttribute("aria-label", ready ? "settings: an app update is ready" : "settings");
}

/** Shows the card when the page runs inside the Android app, and paints the state it is in now. */
export function wireUpdates() {
  const bridge = window.ObscanUpdater;
  const box = $("appUpdates");
  if (!bridge || !box) return;
  box.hidden = false;
  window.__obscanUpdate = (text) => paint(parse(text));
  $("upCheck").addEventListener("click", () => bridge.check());
  $("upInstall").addEventListener("click", () => bridge.install());
  $("upAllow").addEventListener("click", () => bridge.openInstallSettings());
  $("upAuto").addEventListener("change", (e) => bridge.setAuto(e.target.checked));
  paint(parse(bridge.state()));
}
