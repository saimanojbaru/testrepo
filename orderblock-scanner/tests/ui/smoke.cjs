// UI smoke test: start the desktop server on the simulator, load the page at desktop and phone
// sizes, and check the parts a trader relies on render without a console error: the fitness
// statement, indices, tiles, a decision card with its after-cost table, the Flow tab, an index's
// card (levels, never a plan), and the evidence, health and settings dialogs. Run from the project
// folder:  node tests/ui/smoke.cjs
// Needs Playwright with Chromium (in CI: npm ci --prefix tests/ui && npx --prefix tests/ui playwright install chromium).
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { chromium, devices } = require("playwright");

const PORT = Number(process.env.SMOKE_PORT || 8799);
const BASE = `http://127.0.0.1:${PORT}`;
const PYTHON = process.env.PYTHON || "python";
const START_TIMEOUT_MS = 60_000;
const WARM_TIMEOUT_MS = 45_000;

function startServer() {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "obscan-smoke-"));
  const server = spawn(PYTHON, ["-m", "obscan", "serve", "--feed", "sim", "--port", String(PORT), "--speed", "60"], {
    cwd: path.resolve(__dirname, "..", ".."),
    env: { ...process.env, OBSCAN_HOME: home },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let log = "";
  server.stdout.on("data", (d) => { log += d; });
  server.stderr.on("data", (d) => { log += d; });
  return { server, home, log: () => log };
}

async function waitForServer() {
  const deadline = Date.now() + START_TIMEOUT_MS;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${BASE}/api/meta`);
      if (res.ok) return;
    } catch {
      // not listening yet
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`server did not answer on ${BASE} within ${START_TIMEOUT_MS / 1000}s`);
}

function check(ok, message) {
  if (!ok) throw new Error(message);
}

const PLAN_WORDS = /\b(entry|entries|stop|stops|target|targets)\b/i;  // F-76: none on an index or an option level

async function checkFlow(page, name) {
  const card = name === "phone" ? "#cardSheet" : "#cardDesk";
  await page.click(name === "phone" ? '#tabs button[data-view="flow"]' : '#leftSeg button[data-left="flow"]');
  await page.waitForSelector("#flow .fs-row[data-fsym]", { timeout: 20_000 });
  check(await page.isVisible("#fitness"), `${name}: the fitness banner is hidden on the Flow tab`);
  const flow = await page.textContent("#flow");
  check(/not a tested signal/i.test(flow) && /est\., all else unchanged/.test(flow),
    `${name}: the Flow tab does not say its numbers are estimates and not a tested signal`);
  check(/live/.test(await page.textContent('#flow [data-k="src"]')), `${name}: the Flow numbers carry no source label`);
  check((await page.$$("#flow button.risk")).length >= 5, `${name}: the risk strip is incomplete`);
  const buttons = await page.$$eval("#flow button", (b) => b.map((x) => x.textContent).join(" "));
  check(!/\b(buy|sell)\b/i.test(buttons), `${name}: the Flow tab has a buy or sell button`);
  await page.waitForSelector('#flow [data-k="chain"] .oc', { timeout: 20_000 });
  const levels = await page.textContent('#flow [data-k="chain"]');
  check(!PLAN_WORDS.test(levels), `${name}: the option levels use plan words: ${levels.match(PLAN_WORDS)}`);
  await page.click("#flow .fs-row[data-fsym]");
  await page.waitForSelector(`${card} .card`, { timeout: 10_000 });
  if (name === "phone") {
    await page.evaluate(() => document.querySelector("#sheet.open [data-close]")?.click());
    await page.waitForSelector("#sheet:not(.open)", { state: "attached", timeout: 5_000 });
    await page.click('#tabs button[data-view="market"]');
  } else {
    await page.click('#leftSeg button[data-left="market"]');
  }
  await page.waitForSelector("#flow", { state: "hidden", timeout: 5_000 });
}

async function checkIndexCard(page, name) {
  const card = name === "phone" ? "#cardSheet" : "#cardDesk";
  await page.click("#indices .idx");
  await page.waitForSelector(`${card} .card [data-lv]`, { timeout: 10_000 });
  await page.click(`${card} .card [data-lv]`);
  await page.waitForSelector(`${card} .card .oc`, { timeout: 20_000 });
  const text = await page.textContent(`${card} .card`);
  check(/not a tested signal on indices/i.test(text), `${name}: the index card lacks its not-a-tested-signal label`);
  check(!PLAN_WORDS.test(text), `${name}: the index card uses plan words: ${text.match(PLAN_WORDS)}`);
  if (name === "phone") {
    await page.evaluate(() => document.querySelector("#sheet.open [data-close]")?.click());
    await page.waitForSelector("#sheet:not(.open)", { state: "attached", timeout: 5_000 });
  }
}

async function openDialog(page, button, dialog, ready, texts = []) {
  await page.click(button);
  await page.waitForSelector(`${dialog}[open] ${ready}`, { timeout: 10_000 });
  const shown = await page.textContent(dialog);
  for (const text of texts) check(shown.includes(text), `${dialog} does not say "${text}"`);
  await page.keyboard.press("Escape");
  await page.waitForSelector(`${dialog}:not([open])`, { state: "attached", timeout: 5_000 });
}

async function run(browser, name, options) {
  const context = await browser.newContext(options);
  const page = await context.newPage();
  const errors = [];
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(BASE, { waitUntil: "domcontentloaded" });

  await page.waitForSelector(".tile", { timeout: WARM_TIMEOUT_MS });
  const fitness = await page.textContent("#fitnessText");
  check(/negative option expectancy/i.test(fitness), `${name}: the fitness statement is missing (${fitness})`);
  check(await page.isVisible("#fitness"), `${name}: the fitness banner is hidden`);
  check(!(await page.$("#fitness [data-close], #fitness .close")), `${name}: the fitness banner can be dismissed`);
  if (name === "phone") {
    await page.waitForFunction(() => /gap/.test(document.querySelector("#dataLineText")?.textContent || ""),
      null, { timeout: 10_000 });
    check(/corporate-action cut/.test(await page.textContent("#dataLineText")), "phone: the data line is incomplete");
  } else {
    check(!(await page.isVisible("#dataLine")), "desktop: the phone's data line is showing");
  }
  check((await page.$$("#indices .idx")).length >= 1, `${name}: no index tiles`);
  check(/PRACTICE/.test(await page.textContent("#feedBadge")), `${name}: simulated data is not labelled practice`);

  await page.click(".tile");
  const card = name === "phone" ? "#cardSheet" : "#cardDesk";
  await page.waitForSelector(`${card} .card .xp-table`, { timeout: 10_000 });
  const xp = await page.textContent(`${card} .xp`);
  check(/after costs/i.test(xp) && /Futures/.test(xp) && /Cash/.test(xp), `${name}: the after-cost table is incomplete`);
  const plan = await page.textContent(`${card} .card`);
  check(!/Target 1|T1 /.test(plan), `${name}: the card still shows a structural target as the exit`);
  if (await page.$(`${card} [data-k="tgt"]`)) {
    check(/2R, as tested/.test(plan), `${name}: the card's target is not labelled as the tested 2R`);
  }
  if (name === "phone") {
    await page.evaluate(() => document.querySelector("#sheet.open [data-close]")?.click());
    await page.waitForSelector("#sheet:not(.open)", { state: "attached", timeout: 5_000 });
    for (const view of ["chart", "side", "flow", "market"]) {  // the statement and the data line stay on every screen
      await page.click(`#tabs button[data-view="${view}"]`);
      check(await page.isVisible("#fitness") && await page.isVisible("#dataLine"),
        `phone: the fitness banner or the data line is hidden on the ${view} screen`);
    }
  }

  await checkFlow(page, name);
  await checkIndexCard(page, name);

  await openDialog(page, "#evidenceBtn", "#evidence", ".ev-table",
    ["Every other alert, tested", "Index options: what buyers paid", "Option levels against what followed"]);
  await openDialog(page, "#healthBtn", "#health", "dl.hl");
  await openDialog(page, "#settingsBtn", "#settings", "#ntInstrument");

  check(errors.length === 0, `${name}: console errors:\n  ${errors.join("\n  ")}`);
  await context.close();
  console.log(`ok - ${name}`);
}

(async () => {
  const { server, log } = startServer();
  let failed = false;
  try {
    await waitForServer();
    const browser = await chromium.launch();
    try {
      await run(browser, "desktop", { viewport: { width: 1366, height: 860 } });
      await run(browser, "phone", { ...devices["Pixel 7"] });
    } finally {
      await browser.close();
    }
  } catch (err) {
    failed = true;
    console.error(`not ok - ${err.message}`);
    console.error(log().split("\n").slice(-30).join("\n"));
  } finally {
    server.kill("SIGTERM");
  }
  process.exit(failed ? 1 : 0);
})();
