// How the page talks to the engine.
//  - Desktop: HTTP for requests, a WebSocket for live pushes.
//  - Android app: the WebView exposes window.ObscanBridge (Kotlin). Requests are answered
//    asynchronously through window.__obscanReply, pushes arrive through window.__obscanPush.

const bridge = window.ObscanBridge;
export const isNative = Boolean(bridge);

let seq = 0;
const pending = new Map();
window.__obscanReply = (id, text) => {
  const resolve = pending.get(id);
  if (!resolve) return;
  pending.delete(id);
  let reply;
  try {
    reply = JSON.parse(text);
  } catch (err) {
    reply = { status: 500, body: { detail: "bad reply from the engine" } };
  }
  resolve({ ok: reply.status < 400, status: reply.status, body: reply.body });
};

/**
 * @param {"GET"|"POST"} method
 * @param {string} path  e.g. "/api/meta"
 * @param {object} [body]
 * @returns {Promise<{ok: boolean, status: number, body: any}>}
 */
export async function api(method, path, body) {
  if (bridge) {
    const id = ++seq;
    return new Promise((resolve) => {
      pending.set(id, resolve);
      bridge.request(id, method, path, body ? JSON.stringify(body) : "");
    });
  }
  const init = { method };
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  try {
    const res = await fetch(path, init);
    let data = null;
    try {
      data = await res.json();
    } catch (err) {
      data = { detail: res.statusText };
    }
    return { ok: res.ok, status: res.status, body: data };
  } catch (err) {
    return { ok: false, status: 0, body: { detail: "cannot reach the scanner" } };
  }
}

/** Error text from a failed api() reply. */
export const errorText = (res) => res.body?.detail || `error ${res.status}`;

/**
 * A day of the NIFTY option-chain recorder: the Android share sheet in the app (the app reads the file itself: it is
 * too big to pass as text), a download on the desktop.
 * @param {string} name  e.g. "nifty-chain-2026-12-29.csv"
 * @returns {"native"|"download"}
 */
export function shareChainFile(name) {
  if (bridge?.shareChain) {
    bridge.shareChain(name);
    return "native";
  }
  download(`/api/chain/files/${encodeURIComponent(name)}`, name);
  return "download";
}

/**
 * The Events tab's export, which the engine has just written: the saved news and, when those days hold a price check,
 * their price record. In the app both go to the Android share sheet in one share (the app reads the files itself: a
 * busy week is too big to pass as text); on the desktop each is downloaded.
 * @param {string[]} names  e.g. ["obscan-news-2026-12-26-to-2027-01-01.csv",
 *                                "obscan-news-prices-2026-12-26-to-2027-01-01.csv"]
 * @returns {"native"|"download"}
 */
export function shareNewsFiles(names) {
  if (bridge?.shareNews) {
    bridge.shareNews(names.join("\n"));
    return "native";
  }
  for (const name of names) download(`/api/news/files/${encodeURIComponent(name)}`, name);
  return "download";
}

/** A file the engine serves, downloaded by the browser. */
function download(href, name) {
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
}

/**
 * Settings, Tools: zips of expired option history the app saved to Download/upstox_expired, to the Android share
 * sheet (the app accepts only the links its save handed back). On a computer the files are in a folder instead.
 * @param {string[]} uris  content:// links from /api/expired's files
 * @returns {boolean} whether the share sheet was asked
 */
export function shareSaved(uris) {
  if (!bridge?.shareFiles || !uris.length) return false;
  bridge.shareFiles(JSON.stringify(uris));
  return true;
}

/**
 * Hand a text file to the user: the Android share sheet in the app, a download on the desktop.
 * @param {string} name  e.g. "obscan-research-trades-2026-12-14.csv"
 * @param {string} text
 * @param {string} [mime]
 * @returns {"native"|"download"}
 */
export function saveFile(name, text, mime = "text/csv") {
  if (bridge?.share) {
    bridge.share(name, text);
    return "native";
  }
  const url = URL.createObjectURL(new Blob([text], { type: `${mime};charset=utf-8` }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return "download";
}

/**
 * Deliver every live message to onMessage; report connection state to onConnection.
 * @param {(msg: object) => void} onMessage
 * @param {(up: boolean) => void} onConnection
 */
export function subscribe(onMessage, onConnection) {
  if (bridge) {
    window.__obscanPush = (text) => onMessage(JSON.parse(text));
    onConnection(true);
    api("GET", "/api/hello").then((r) => r.ok && onMessage(r.body));
    api("GET", "/api/pulse?paths=1").then((r) => r.ok && onMessage(r.body));
    bridge.ready();
    return;
  }
  let retry = 500;
  const connect = () => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => { retry = 500; onConnection(true); };
    ws.onmessage = (ev) => onMessage(JSON.parse(ev.data));
    ws.onclose = () => {
      onConnection(false);
      setTimeout(connect, retry);
      retry = Math.min(retry * 2, 10000);
    };
  };
  connect();
}

const loginListeners = new Set();
window.__obscanLoginRedirect = (broker, url) => loginListeners.forEach((fn) => fn(broker, url));

/**
 * Open a broker login page. In the app a login screen opens and hands back the redirect
 * address by itself ("native"); on a desktop the user pastes it ("manual").
 * @returns {"native"|"manual"}
 */
export function startLogin(broker, url) {
  if (bridge) {
    bridge.openLogin(broker, url);
    return "native";
  }
  window.open(url, "_blank", "noopener");
  return "manual";
}

/** @param {(broker: string, url: string) => void} fn */
export function onLoginRedirect(fn) {
  loginListeners.add(fn);
}
