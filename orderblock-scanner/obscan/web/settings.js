// Settings dialog: app updates (Android app), data feed, watchlist, broker logins, how you trade, notification priority,
// calendar, Telegram and Tools (expired option history, expired.js).
import { api, errorText, isNative, onLoginRedirect, startLogin } from "./transport.js";
import { wireAutoRun } from "./autorun.js";
import { wireExpired } from "./expired.js";
import { wireUpdates } from "./updates.js";

const $ = (id) => document.getElementById(id);
const BROKERS = ["upstox", "kite"];
const LEVELS = [["critical", "Critical only"], ["high", "High and up"], ["medium", "Medium and up"], ["low", "Everything"]];
let current = null;
let profileChoices = [];  // each risk profile's measured record, for the instrument saved in Settings
// The settings the forward test's rules depend on (controller.config_hash). The test counts every real grade-A trade
// since its registration and does not separate trades made under different rules, so changing one of these mixes two
// sets of rules into one verdict: the screen says so before saving. tests/test_guide.py keeps this list in step.
const RULE_FIELDS = ["setTimeframes", "setAlertScore", "ntInstrument", "ntTradeValue", "ntSpread"];
const RULE_NAMES = { setTimeframes: "timeframes", setAlertScore: "strong-zone score", ntInstrument: "instrument",
  ntTradeValue: "position size", ntSpread: "thin-option spread" };
let savedRules = [];

const minus = (text) => text.replace(/(^|[\s(])-(?=\d)/g, "$1\u2212");  // typographic minus before numbers
const inr = (n) => `${n < 0 ? "\u2212" : ""}\u20b9${Math.abs(n).toLocaleString("en-IN")}`;

function say(id, text, ok = true) {
  const el = $(id);
  el.textContent = text;
  el.className = `msg ${ok ? "ok" : "bad"}`;
}

function brokerStatus(name, info) {
  if (info.logged_in) {
    const when = new Date(info.token_time * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    return `Logged in at ${when} today`;
  }
  if (!info.api_key) return "Add your API key and secret, then log in.";
  return "Not logged in today (tokens reset overnight).";
}

function fill(view) {
  current = view;
  document.querySelector(`input[name=feed][value=${view.feed}]`).checked = true;
  $("setSymbols").value = view.symbols.join(", ");
  $("setTimeframes").value = view.timeframes.join(",");
  $("setAlertScore").value = view.alert_score;
  $("setIndexMembers").checked = view.index_members;
  for (const b of BROKERS) {
    const info = view[b];
    $(`${b}Key`).value = info.api_key;
    $(`${b}Secret`).value = "";
    $(`${b}Secret`).placeholder = info.has_secret ? "saved - leave blank to keep" : "API secret";
    $(`${b}Status`).textContent = brokerStatus(b, info);
    $(`${b}Status`).className = `msg ${info.logged_in ? "ok" : ""}`;
  }
  $("upstoxRedirect").value = view.upstox.redirect_uri;
  $("kiteRedirect").textContent = view.kite.redirect_uri;
  const tg = view.telegram;
  $("tgToken").value = "";
  $("tgToken").placeholder = tg.has_token ? "saved - leave blank to keep" : "123456789:AA... from @BotFather";
  $("tgChat").value = tg.chat_id;
  $("tgEnabled").checked = tg.enabled;
  const nt = view.notify;
  $("ntLevel").value = nt.level;
  $("ntTgLevel").value = nt.telegram_level;
  $("ntCore").value = nt.core.join(", ");
  $("ntMuted").value = nt.muted.join(", ");
  $("ntCooldown").value = nt.cooldown_min;
  $("ntCap").value = nt.max_per_hour;
  $("ntRisk").value = nt.risk_per_trade;
  $("ntCritCap").value = nt.critical_per_hour;
  $("ntDigest").value = String(nt.digest_min);
  $("ntWindows").value = nt.windows.join("\n");
  $("ntInstrument").value = nt.instrument;
  $("ntTradeValue").value = nt.trade_value;
  $("ntSpread").value = nt.max_spread_pct;
  $("ntProfile").value = nt.profile || "tested";
  profileChoices = view.profile_choices || [];
  showProfileRecord();
  $("setEvents").value = view.events.join("\n");
  const news = view.news || { enabled: false, sources: [] };
  $("newsEnabled").checked = news.enabled;
  $("newsSources").querySelectorAll("input").forEach((box) => { box.checked = news.sources.includes(box.value); });
  const sg = view.strategies || { enabled: true, alerts: true, fno: true, stream: true };
  $("sgEnabled").checked = sg.enabled;
  $("sgAlerts").checked = sg.alerts;
  $("sgFno").checked = sg.fno;
  $("sgStream").checked = sg.stream !== false;
  savedRules = RULE_FIELDS.map(ruleValue);
  showRuleWarning();
}

/** A tested rule's value as the engine reads it, so "5, 15" and "5,15" are the same rule. */
function ruleValue(id) {
  const raw = $(id).value.trim();
  if (id === "setTimeframes") return raw.split(/[\s,]+/).filter(Boolean).map(Number).join(",");
  return $(id).type === "number" ? String(Number(raw)) : raw;
}

const dayText = (iso) => (iso ? new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB",
  { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "its start");

/** Before saving: say which tested rule changed and what that does to the forward test. */
function showRuleWarning() {
  const changed = RULE_FIELDS.filter((id, i) => savedRules.length && ruleValue(id) !== savedRules[i]);
  const warn = $("ruleWarn");
  warn.hidden = !changed.length;
  warn.textContent = changed.length ? `You changed a tested rule: ${changed.map((id) => RULE_NAMES[id]).join(", ")}. `
    + `The forward test that started on ${dayText(current?.registered)} judges the alerts made under its rules and `
    + "does not separate trades made after a change, so saving mixes two sets of rules into one verdict and the test "
    + "would have to start again." : "";
  $("setSave").textContent = changed.length ? "Save and change tested rules" : "Save";
}

/** Under the profile choice: how that profile did on the two held-out years, how often it lost first, and what its
 * worst day and run would have been at the saved risk per trade. Shown before anything is saved. */
function showProfileRecord() {
  const el = $("ntProfileRecord");
  const p = profileChoices.find((c) => c.key === $("ntProfile").value);
  if (!p) {
    el.replaceChildren();
    return;
  }
  const label = document.createElement("b");
  label.textContent = `${p.label}: `;
  const r = p.rupees;
  const money = r ? ` At your saved risk per trade: worst day ${inr(r.worst_day)}, worst run ${inr(r.worst_run)}`
    + `${r.day_limit === null ? "" : `, and it stops for the day at ${inr(r.day_limit)}`}.` : "";
  el.replaceChildren(label, minus(p.record) + money);
}

function collect() {
  const update = {
    feed: document.querySelector("input[name=feed]:checked").value,
    symbols: $("setSymbols").value,
    timeframes: $("setTimeframes").value.split(",").map((x) => Number(x.trim())).filter(Boolean),
    alert_score: Number($("setAlertScore").value),
    index_members: $("setIndexMembers").checked,
    upstox: { api_key: $("upstoxKey").value.trim(), api_secret: $("upstoxSecret").value.trim(),
      redirect_uri: $("upstoxRedirect").value.trim() },
    kite: { api_key: $("kiteKey").value.trim(), api_secret: $("kiteSecret").value.trim() },
    telegram: { bot_token: $("tgToken").value.trim(), chat_id: $("tgChat").value.trim(),
      enabled: $("tgEnabled").checked },
    notify: { level: $("ntLevel").value, telegram_level: $("ntTgLevel").value, core: $("ntCore").value,
      muted: $("ntMuted").value, cooldown_min: Number($("ntCooldown").value), max_per_hour: Number($("ntCap").value),
      risk_per_trade: Number($("ntRisk").value) || 0, critical_per_hour: Number($("ntCritCap").value),
      digest_min: Number($("ntDigest").value), windows: $("ntWindows").value, instrument: $("ntInstrument").value,
      trade_value: Number($("ntTradeValue").value), max_spread_pct: Number($("ntSpread").value),
      profile: $("ntProfile").value },
    events: $("setEvents").value,
    news: { enabled: $("newsEnabled").checked,
      sources: [...$("newsSources").querySelectorAll("input:checked")].map((box) => box.value) },
    strategies: { enabled: $("sgEnabled").checked, alerts: $("sgAlerts").checked, fno: $("sgFno").checked,
      stream: $("sgStream").checked },
  };
  return update;
}

async function save(message = "Saved. The scanner restarted with the new settings.") {
  const res = await api("POST", "/api/settings", collect());
  if (!res.ok) {
    say("setMsg", errorText(res), false);
    return false;
  }
  fill(res.body);
  say("setMsg", message);
  return true;
}

async function login(broker) {
  if (!(await save("Saved; opening the login page…"))) return;
  const res = await api("POST", "/api/login/url", { broker });
  if (!res.ok) {
    say(`${broker}Status`, errorText(res), false);
    return;
  }
  if (startLogin(broker, res.body.url) === "manual") {
    $(`${broker}Paste`).hidden = false;
    say(`${broker}Status`, "Log in in the new tab, then paste the address it ends on below.");
  } else {
    say(`${broker}Status`, "Finish the login in the window that opened…");
  }
}

async function completeLogin(broker, redirect) {
  say(`${broker}Status`, "Checking the login with the broker…");
  const res = await api("POST", "/api/login/complete", { broker, redirect });
  if (!res.ok) {
    say(`${broker}Status`, errorText(res), false);
    return;
  }
  $(`${broker}Paste`).hidden = true;
  fill(res.body);
  say("setMsg", `Logged in to ${broker}. Live data is starting (warm-up takes a few seconds).`);
}

async function detectChat() {
  if (!(await save("Saved; looking for your chat…"))) return;
  const res = await api("POST", "/api/telegram/detect", {});
  if (!res.ok) {
    say("tgMsg", errorText(res), false);
    return;
  }
  const chats = res.body.chats;
  if (!chats.length) {
    say("tgMsg", "No messages yet: open your bot in Telegram, send /start, then tap Detect again.", false);
    return;
  }
  $("tgChat").value = chats[chats.length - 1].chat_id;
  say("tgMsg", `Found ${chats.map((c) => `${c.name || "chat"} (${c.chat_id})`).join(", ")}. Tap Save.`);
}

async function testTelegram() {
  if (!(await save("Saved; sending a test message…"))) return;
  const res = await api("POST", "/api/telegram/test", {});
  say("tgMsg", res.ok ? "Test message sent - check Telegram." : errorText(res), res.ok);
}

export async function openSettings() {
  const dialog = $("settings");
  say("setMsg", "");
  const res = await api("GET", "/api/settings");
  if (!res.ok) {
    say("setMsg", errorText(res), false);
  } else {
    fill(res.body);
  }
  dialog.showModal();
}

/** Desktop browsers need a click to grant notification permission; the Android app has its own. */
function wireDesktopNotify() {
  if (isNative || !("Notification" in window)) return;
  $("desktopNotify").hidden = false;
  const show = () => {
    const p = Notification.permission;
    say("ntDesktopMsg", p === "granted" ? "Allowed" : p === "denied" ? "Blocked in the browser's site settings" : "",
      p !== "denied");
  };
  $("ntDesktop").addEventListener("click", async () => { await Notification.requestPermission(); show(); });
  show();
}

export function wireSettings() {
  for (const id of ["ntLevel", "ntTgLevel"]) {
    $(id).innerHTML = LEVELS.map(([v, label]) => `<option value="${v}">${label}</option>`).join("");
  }
  wireDesktopNotify();
  wireUpdates();
  wireAutoRun();
  wireExpired();
  $("settingsBtn").addEventListener("click", openSettings);
  // A notification from the Android app opens Settings at one section: the broker login (feedSet) or Auto-run.
  window.__obscanOpenSettings = async (section) => {
    await openSettings();
    $(section)?.scrollIntoView({ block: "start" });
  };
  $("setClose").addEventListener("click", () => $("settings").close());
  $("setSave").addEventListener("click", () => save());
  $("ntProfile").addEventListener("change", showProfileRecord);
  for (const id of RULE_FIELDS) {
    $(id).addEventListener("input", showRuleWarning);
    $(id).addEventListener("change", showRuleWarning);
  }
  for (const b of BROKERS) {
    $(`${b}Login`).addEventListener("click", () => login(b));
    $(`${b}Complete`).addEventListener("click", () => completeLogin(b, $(`${b}PasteInput`).value));
  }
  $("tgDetect").addEventListener("click", detectChat);
  $("tgTest").addEventListener("click", testTelegram);
  onLoginRedirect((broker, url) => completeLogin(broker, url));
  document.body.classList.toggle("native", isNative);
  return () => current;
}
