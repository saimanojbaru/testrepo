// Settings, Auto-run (the Android app only): the scanner starts by itself at 08:30 on NSE trading days, again after
// the phone restarts or the app updates, and keeps running overnight so the night's NSE filings are read; a
// notification asks for the broker login before 09:00, which no app can make for you. The Android shell keeps the
// choices beside its alarm (AutoRun.kt, reached as window.ObscanAuto); on a computer the card stays hidden. Nothing
// here reaches the engine's settings, a rule, a fingerprint or an alert.
const $ = (id) => document.getElementById(id);
const WHEN = new Intl.DateTimeFormat("en-IN", { weekday: "short", day: "numeric", month: "short", hour: "2-digit",
  minute: "2-digit", hourCycle: "h23", timeZone: "Asia/Kolkata" });

function parse(text) {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

/** What the card says under the two switches: the next start, then what Android still has to allow. */
export function autoRunStatus(s) {
  if (!s.on) return "Off: the scanner runs only while you start it from the app.";
  const lines = [s.next ? `Next start: ${WHEN.format(new Date(s.next))} (India time).` : "Next start: being set."];
  if (!s.battery) lines.push("Battery use is optimised, so Android may refuse the start or pause the scanner at night:"
    + " set it to Unrestricted.");
  if (!s.exact) lines.push("Alarms and reminders are off for this app, so the start may come late.");
  if (!s.notify) lines.push("Notifications are off, so the login reminder cannot show.");
  return lines.join(" ");
}

function paint(s) {
  if (!s) return;
  $("arOn").checked = s.on;
  $("arStop").checked = !s.keep;
  $("arStop").disabled = !s.on;
  $("arStatus").textContent = autoRunStatus(s);
  $("arStatus").dataset.tone = s.on && !(s.battery && s.exact && s.notify) ? "warn" : "";
  $("arBattery").hidden = !s.on || s.battery;
  $("arAlarms").hidden = !s.on || s.exact;
}

/** Shows the card inside the Android app and keeps it current: a permission may change while the app is away. */
export function wireAutoRun() {
  const bridge = window.ObscanAuto;
  const box = $("autoRun");
  if (!bridge || !box) return;
  box.hidden = false;
  const refresh = () => paint(parse(bridge.state()));
  const save = () => {
    bridge.set($("arOn").checked, !$("arStop").checked);
    refresh();
  };
  $("arOn").addEventListener("change", save);
  $("arStop").addEventListener("change", save);
  $("arBattery").addEventListener("click", () => bridge.openBattery());
  $("arAlarms").addEventListener("click", () => bridge.openAlarms());
  $("settingsBtn").addEventListener("click", refresh);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  refresh();
}
