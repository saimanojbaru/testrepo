// A new user's first session on a phone, measured: run `node scripts/ux_capture.cjs <out-dir>` from the project
// (PYTHON names the interpreter with obscan installed), then `python scripts/ux_score.py <out-dir>/screens.json`.
// Practice data on a Pixel 7. For every screen: a screenshot of what fits on the phone, the words on it, their font
// sizes, and the size of everything tappable. The README's "Can a newcomer use it?" numbers come from these two.
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { chromium, devices } = require("playwright");

const PORT = Number(process.env.UX_PORT || 8813);
const BASE = `http://127.0.0.1:${PORT}`;
const OUT = path.resolve(process.argv[2] || "ux-shots");
fs.mkdirSync(OUT, { recursive: true });
const home = fs.mkdtempSync(path.join(os.tmpdir(), "obscan-ux-"));
const server = spawn(process.env.PYTHON || "python", ["-m", "obscan", "serve", "--feed", "sim", "--port", String(PORT),
  "--speed", "600"], { cwd: path.resolve(__dirname, ".."), env: { ...process.env, OBSCAN_HOME: home }, stdio: "ignore" });
const screens = [];

// The words a person can see now, inside root (a dialog or the sheet when one is open), with their font sizes.
function seen(root) {
  const host = document.querySelector(root) || document.body;
  const out = [];
  const walk = document.createTreeWalker(host, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const t = n.textContent.replace(/\s+/g, " ").trim();
    if (!t) continue;
    const el = n.parentElement;
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.display === "none" || Number(cs.opacity) === 0) continue;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.bottom <= 0 || r.top >= innerHeight || r.right <= 0 || r.left >= innerWidth) continue;
    out.push({ t, fs: parseFloat(cs.fontSize) });
  }
  return out;
}

// Everything tappable on screen inside root, with its size in CSS px (1 px = 1 dp in an Android WebView).
function targets(root) {
  const host = document.querySelector(root) || document.body;
  const sel = "button, a[href], input, select, textarea, summary, [role=button], [data-symbol], [data-left], [data-view], [data-filter], [data-seen], [data-snooze]";
  return [...host.querySelectorAll(sel)].map((e) => {
    const r = e.getBoundingClientRect();
    const cs = getComputedStyle(e);
    if (!r.width || !r.height || cs.visibility === "hidden" || r.bottom <= 0 || r.top >= innerHeight) return null;
    const label = (e.innerText || e.value || e.getAttribute("aria-label") || e.title || "").replace(/\s+/g, " ").trim();
    return { tag: e.tagName.toLowerCase(), label: label.slice(0, 40), w: Math.round(r.width), h: Math.round(r.height) };
  }).filter(Boolean);
}

// All the words of the screen, scrolled or not: what reading it through would take.
function whole(sel) {
  const el = document.querySelector(sel);
  return el ? el.innerText : "";
}

async function grab(page, name, root, scope) {
  await page.waitForTimeout(700);
  await page.screenshot({ path: path.join(OUT, `${name}.png`) });
  const visible = await page.evaluate(seen, root);
  const tap = await page.evaluate(targets, root);
  const text = scope ? await page.evaluate(whole, scope) : visible.map((v) => v.t).join("\n");
  screens.push({ name, visible, targets: tap, text });
  console.log("captured", name, visible.length, "texts", tap.length, "targets");
}

async function closeSheet(page) {
  await page.locator("#cardSheet .c-close").first().click({ timeout: 5000 }).catch(() => page.keyboard.press("Escape"));
  await page.waitForSelector("#sheet:not(.open)", { timeout: 5000 }).catch(() => {});
  await page.waitForTimeout(400);
}

async function tab(page, view) {
  await page.click(`#tabs button[data-view="${view}"]`);
  await page.waitForTimeout(900);
}

(async () => {
  try {
    for (let i = 0; i < 60; i++) {
      try { if ((await fetch(`${BASE}/api/meta`)).ok) break; } catch { /* starting */ }
      await new Promise((r) => setTimeout(r, 1000));
    }
    const browser = await chromium.launch();
    const context = await browser.newContext({ ...devices["Pixel 7"] });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto(BASE);
    await page.waitForSelector("#guide[open] .g-start li", { timeout: 20000 });
    await grab(page, "00a-first-open-guide", "#guide", "#guide");  // 0.12.0: the guide comes first
    await page.click("#guideClose");
    await page.waitForTimeout(600);
    await grab(page, "00-first-open", "body", null);
    await page.waitForSelector(".tile", { timeout: 60000 });
    await page.waitForTimeout(2500);
    await grab(page, "01-market", "body", "section.panel.market");
    await page.evaluate(() => window.scrollTo(0, 0));

    // A tile tapped: the stock's card in a bottom sheet.
    await page.locator("#tiles .tile").first().click();
    await page.waitForSelector("#sheet.open", { timeout: 10000 });
    await grab(page, "02-stock-sheet", "#sheet", "#cardSheet");
    await closeSheet(page);
    await page.waitForTimeout(600);

    // An index tile: what is moving it.
    const idx = page.locator("#indices .tile, #indices [data-symbol]").first();
    if (await idx.count()) {
      await idx.click();
      await page.waitForSelector("#sheet.open", { timeout: 10000 }).catch(() => {});
      await grab(page, "03-index-sheet", "#sheet", "#cardSheet");
      await closeSheet(page);
      await page.waitForTimeout(600);
    }

    await tab(page, "flow");
    await grab(page, "04-flow", "body", "#flow");
    await tab(page, "board");
    await grab(page, "05-board", "body", "#board");
    await tab(page, "chart");
    await grab(page, "06-chart", "body", "section.panel.chart-panel");
    await tab(page, "research");
    await grab(page, "07-research", "body", "#research");

    // Alerts: wait for the practice session's first grade-A plan (13:00 or later), then freeze the feed.
    await tab(page, "side");
    await page.waitForSelector("#alerts .a-prof", { state: "attached", timeout: 300000 });
    server.kill("SIGSTOP");
    await page.waitForTimeout(1200);
    await grab(page, "08-alerts-priority", "body", "#alerts");
    await page.click('#alertSeg button[data-filter="all"]');
    await grab(page, "09-alerts-all", "body", "#alerts");
    await page.click('#alertSeg button[data-filter="priority"]');
    await page.waitForTimeout(500);
    const plan = page.locator("#alerts .alert", { has: page.locator(".a-check") }).first();
    await plan.scrollIntoViewIfNeeded();
    await plan.locator(".a-check summary").click();
    await grab(page, "10-alert-every-factor", "body", "#alerts");
    await plan.click({ position: { x: 24, y: 14 } });
    await page.waitForSelector("#sheet.open", { timeout: 10000 });
    await grab(page, "11-plan-sheet", "#sheet", "#cardSheet");
    await page.locator("#sheet .sheet-body").evaluate((el) => { el.scrollTop = el.scrollHeight / 3; });
    await grab(page, "12-plan-sheet-scrolled", "#sheet", "#cardSheet");
    await closeSheet(page);
    server.kill("SIGCONT");
    await page.waitForTimeout(800);

    // The three dialogs: Evidence from the paper-only line (0.13.0: Why opens it), health from the data line, and
    // Settings behind the sliders.
    await tab(page, "market");
    await page.click("#fitnessWhy");
    await grab(page, "12a-paper-only-why", "body");
    await page.click("#fitnessMore");
    await page.waitForSelector("#evidence[open] .ev-table", { timeout: 20000 });
    await grab(page, "13-evidence", "#evidence", "#evidence");
    await page.keyboard.press("Escape");
    await page.click("#dataLine");  // 0.12.0: the phone opens health from the data line
    await page.waitForSelector("#health[open]", { timeout: 10000 });
    await grab(page, "14-health", "#health", "#health");
    await page.keyboard.press("Escape");
    await page.click("#settingsBtn");
    await page.waitForSelector("#settings[open] #ntProfile", { timeout: 10000 });
    await grab(page, "15-settings", "#settings", "#settings");
    fs.writeFileSync(path.join(OUT, "screens.json"), JSON.stringify({ errors, viewport: page.viewportSize(), screens }, null, 1));
    console.log("ERRORS", JSON.stringify(errors));
    await browser.close();
  } finally {
    server.kill("SIGCONT");
    server.kill("SIGKILL");
  }
})().catch((e) => { console.error("FAILED", e.message); server.kill("SIGCONT"); server.kill("SIGKILL"); process.exit(1); });
