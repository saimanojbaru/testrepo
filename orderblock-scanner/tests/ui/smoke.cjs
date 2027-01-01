// UI smoke test: start the desktop server on the simulator, load the page at desktop and phone
// sizes, and check the parts a trader relies on render without a console error: the fitness
// statement, indices, tiles, a decision card with its after-cost table, the News tab (three times on every
// row, practice items labelled made-up), the Flow tab, the Board and Research tabs (the research banner, word
// for word, on every screen), an index's card (levels, never a plan), and the evidence, health and settings
// dialogs. Run from the project folder:  node tests/ui/smoke.cjs
// Needs Playwright with Chromium (in CI: npm ci --prefix tests/ui && npx --prefix tests/ui playwright install chromium).
const { spawn } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { chromium, devices } = require("playwright");

const PORT = Number(process.env.SMOKE_PORT || 8799);
const BASE = `http://127.0.0.1:${PORT}`;
const PYTHON = process.env.PYTHON || "python";
const START_TIMEOUT_MS = 60_000;
const WARM_TIMEOUT_MS = 45_000;
const CHAIN_DAY = "nifty-chain-2026-12-29.csv";  // a recorded day placed in the server's folder, to share
const CHAIN_TEXT = "time,epoch,spot\n09:05:00,1767000000,26012.35\n";
// Two saved live news items (0.26.0), placed in the server's news folder for the Events tab's export: one headline
// whose text a spreadsheet would run as a formula, one NSE filing. The screen shows practice items, never these.
const NEWS_HEADER = "arrived_ist,arrived_epoch,source_time_ist,source_time_epoch,gap_sec,backlog,source,source_time_is,"
  + "kind,title,detail,stocks,link,nse_file_time_ist,item_id";
// The headline's price record (0.26.1), placed in the server's newsprice folder: one stock priced, one the app's
// price feed does not carry. The export writes it as a second file, joined to the first by item_id.
const PRICE_HEADER = "item_id,arrived_ist,arrived_epoch,source,title,symbol,status,price_before_2m,price_arrival_min,"
  + "price_after_2m,price_after_5m,price_after_10m,price_after_30m,move_before_bps,move_after_bps,left_after_2m_bps,"
  + "move_total_bps,cost_bps,moved,news_first,beat_cost";
const SMOKE_ID = `n${crypto.createHash("sha256").update("smoke-1").digest("hex").slice(0, 12)}`;
function seedNews(home) {
  const now = Math.floor(Date.now() / 1000);
  const day = new Date((now + 19_800) * 1000).toISOString().slice(0, 10);  // today, Indian time
  const items = [
    { key: "smoke-1", source: "et", kind: "headline", title: "=1+1 Smoke headline, with a comma", text: "",
      link: "https://example.in/smoke-1", published: now - 75, filed: null, symbols: ["INFY", "TCS"],
      recorded: now - 60, backlog: false },
    { key: "smoke-2", source: "nse", kind: "filing", title: "Smoke Test Limited", text: "Outcome of Board Meeting",
      link: "https://example.in/smoke-2.pdf", published: now - 40, filed: now - 50, symbols: [], recorded: now - 30,
      backlog: false },
  ];
  fs.mkdirSync(path.join(home, "news"), { recursive: true });
  fs.writeFileSync(path.join(home, "news", `${day}.jsonl`), items.map((i) => JSON.stringify(i)).join("\n") + "\n");
  const checks = [
    { key: "smoke-1", source: "et", symbol: "INFY", t0: now - 60, status: "ok",
      prices: [1500, 1501.5, 1503, 1504, 1506, 1510], cost_bps: 11.2 },
    { key: "smoke-1", source: "et", symbol: "TCS", t0: now - 60, status: "off feed", prices: [], cost_bps: 0 },
  ];
  fs.mkdirSync(path.join(home, "newsprice"), { recursive: true });
  const lines = checks.map((c) => JSON.stringify(c)).join("\n") + "\n";
  fs.writeFileSync(path.join(home, "newsprice", `${day}.jsonl`), lines);
}

function startServer() {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "obscan-smoke-"));
  const server = spawn(PYTHON, ["-m", "obscan", "serve", "--feed", "sim", "--port", String(PORT), "--speed", "60",
    "--news", "sample"], {  // made-up practice news: the test never reaches a news site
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
const BOARD_CLASSES = ["Actionable (est.)", "Watch", "Context only", "Expired"];
const TRADE_VERBS = /\b(buy|buying|bought|sell|selling|sold)\b/i;          // the Board's rows are research, not calls
const BANNER = "This tab is for research. The forward test is running. Changes to rules that make an alert end the "
  + "test. To act on what you see here, write a new registration and start a new test. "
  + "See docs/forward-test-protocol.md.";                                  // obscan/review.py BANNER

async function checkFlow(page, name) {
  const card = name === "phone" ? "#cardSheet" : "#cardDesk";
  await openTab(page, name, "flow");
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
  }
  await openTab(page, name, "market");
  await page.waitForSelector("#flow", { state: "hidden", timeout: 5_000 });
}

// 0.22.0: a phone's bottom bar has Trading ideas (Signals until 0.23.0), Events, Market and Zones; Market and Zones open a strip of sub-tabs.
const GROUP_OF = { market: "market", flow: "market", board: "zones", chart: "zones", side: "zones", research: "zones" };

async function openTab(page, name, tab) {
  if (name !== "phone") {
    await page.click(`#leftSeg button[data-left="${tab}"]`);
    return;
  }
  const group = GROUP_OF[tab];
  if (!group) {
    await page.click(`#tabs button[data-view="${tab}"]`);
    return;
  }
  await page.click(`#tabs button[data-group="${group}"]`);
  await page.click(`#subtabs button[data-view="${tab}"]`);
  check(await page.$eval(`#tabs button[data-group="${group}"]`, (b) => b.classList.contains("on"))
    && await page.$eval(`#subtabs button[data-view="${tab}"]`, (b) => b.getAttribute("aria-current") === "page"),
  `phone: the ${tab} screen is not marked in the bottom bar and its sub-tabs`);
}

// The home screen is Signals (0.22.0); Settings, Screens hides Zones on this device, and Signals is shown instead.
async function checkHomeAndZones(page, name) {
  const home = await page.evaluate(() => [document.body.dataset.view, document.body.dataset.left]);
  check((name === "phone" ? home[0] : home[1]) === "signals" && await page.isVisible("#signals"),
    `${name}: the app does not open on Signals (${home})`);
  if (name === "phone") {
    const bar = await page.$$eval("#tabs button", (bs) => bs.map((b) => b.querySelector("span").textContent));
    check(bar.join(" ") === "Trading ideas Events Market Zones", `phone: the bottom bar reads ${bar.join(", ")}`);
    const tall = await page.$$eval("#tabs button span", (els) => els.filter((el) => el.getBoundingClientRect().height > 16
      || el.scrollWidth > el.parentElement.clientWidth).map((el) => el.textContent));
    check(tall.length === 0, `phone: a bottom-bar label wraps or is cut: ${tall}`);
    check(await page.isHidden("#subtabs"), "phone: Signals shows a sub-tab strip");
  }
  await openTab(page, name, "board");
  await page.click("#settingsBtn");
  await page.waitForSelector("#settings[open] #showZones", { timeout: 10_000 });
  check(await page.isChecked("#showZones"), `${name}: Zones starts hidden`);
  await page.uncheck("#showZones");
  await page.keyboard.press("Escape");
  await page.waitForSelector("#settings:not([open])", { state: "attached", timeout: 5_000 });
  const hidden = name === "phone" ? '#tabs button[data-group="zones"]' : '#leftSeg button[data-left="board"]';
  check(await page.isHidden(hidden) && await page.isVisible("#signals"),
    `${name}: switching Zones off leaves its tab, or the screen it was on`);
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForSelector("#signals", { state: "visible", timeout: 30_000 });
  check(await page.isHidden(hidden), `${name}: Zones comes back after a reload`);
  await page.click("#settingsBtn");
  await page.waitForSelector("#settings[open] #showZones", { timeout: 10_000 });
  await page.check("#showZones");
  await page.keyboard.press("Escape");
  await page.waitForSelector("#settings:not([open])", { state: "attached", timeout: 5_000 });
  check(await page.isVisible(hidden), `${name}: switching Zones on does not bring its tab back`);
}

const HMS = /^\d\d:\d\d:\d\d$/;
const GAP = /^−?(\d+ s|\d+ m \d\d s|\d+ h \d\d m|\d+ d|no time)$/;

// Events (0.16.0): what an item may move, every link labelled untested, and the sector strip filtering the list.
async function checkMayMove(page, name) {
  const blocks = await page.$$eval("#news .nw-impact", (els) => els.map((el) => ({
    head: el.querySelector(".nw-ih b").textContent,
    bases: [...el.querySelectorAll(".nw-link > small")].map((x) => x.textContent),
  })));
  check(blocks.length > 0, `${name}: no practice event shows what it may move`);
  for (const b of blocks) {
    check(b.head === "May move" && b.bases.length > 0 && b.bases.every((x) => /not tested by the app/.test(x)),
      `${name}: a May move block has a link not labelled untested (${b.bases.join(" | ")})`);
  }
  const sector = await page.$('#news [data-nsector]:not([data-nsector=""])');
  check(sector, `${name}: the Events tab has no sector strip`);
  const label = (await sector.evaluate((el) => el.firstChild.textContent)).trim();
  const n = Number(await sector.evaluate((el) => el.querySelector("small").textContent));
  await sector.evaluate((el) => el.click());
  await page.waitForSelector('#news [data-nsector].on:not([data-nsector=""])', { timeout: 5_000 });
  const listed = await page.$$eval("#news .nw-row", (els) => els.map((el) => [...el.querySelectorAll(".nw-sec")]
    .map((x) => x.textContent)));
  check(listed.length === n && listed.every((secs) => secs.includes(label)),
    `${name}: the ${label} chip says ${n} but lists ${listed.length} rows, not all of them in ${label}`);
  await page.$eval('#news [data-nsector=""]', (el) => el.click());
  await page.waitForSelector('#news [data-nsector=""].on', { timeout: 5_000 });
}

// The live tracker (0.17.0): a clock on every row that ticks, and for practice items with a priced stock the move
// since the news with its path, in words; an open May move line stays open while the numbers refresh.
const CLOCK = /^(\d+:\d\d(:\d\d)?|\d+ d \d+ h)$/;
async function checkTracker(page, name) {
  const clocks = await page.$$eval("#news .nw-row", (els) => els.map((el) => el.querySelector(".nw-trk .nw-clock")
    ?.textContent ?? null));
  check(clocks.length > 0 && clocks.every((c) => c !== null && /^(\d+:\d\d(:\d\d)?|\d+ d \d+ h)$/.test(c)),
    `${name}: a news row has no tracker clock (${clocks.join(", ")})`);
  const key = await page.$eval("#news .nw-row", (el) => el.dataset.key);  // a refresh may redraw the block: read anew
  const clock = () => page.$eval(`#news .nw-row[data-key="${key}"] .nw-clock`, (el) => el.textContent);
  const before = await clock();
  await page.waitForTimeout(2_200);
  const after = await clock();
  check(CLOCK.test(after) && after !== before, `${name}: the tracker clock does not tick ("${before}", "${after}")`);
  await page.waitForSelector("#news .nw-tk svg.nw-spark polyline", { timeout: 30_000 });
  const tk = await page.$eval("#news .nw-tk:has(svg.nw-spark)", (el) => ({
    sym: el.querySelector(".nw-tk-sym").textContent, value: el.querySelector(".nw-tk-v").textContent,
    words: el.querySelector(".nw-tk-w").textContent, row: el.closest(".nw-row").textContent.replace(/\s+/g, " "),
  }));
  check(/^[A-Z&-]+$/.test(tk.sym) && /^([+−]\d+\.\d\d%|0\.00%|--) since$/.test(tk.value.trim()) && tk.words.length > 8,
    `${name}: a tracked stock lacks its move since the news in numbers and words (${JSON.stringify(tk)})`);
  check(/practice prices/.test(tk.row) && /since the app got it/.test(tk.row),
    `${name}: a practice tracker does not say its prices are practice prices`);
  // A practice item may arrive and redraw the list meanwhile: find the line again by its row each time.
  const rowKey = await page.$eval("#news .nw-row:has(.nw-tk) details.nw-link > summary",
    (el) => el.closest(".nw-row").dataset.key).catch(() => null);
  if (rowKey) {
    const line = `#news .nw-row[data-key="${rowKey}"] details.nw-link`;
    await page.click(`${line} > summary`);
    await page.waitForTimeout(5_600);  // one tracker refresh
    const open = `${line}[open] > summary`;
    check(await page.$(open), `${name}: the tracker refresh closed an open May move line`);
    if (await page.$(open)) await page.click(open);
  }
}

async function checkNews(page, name) {
  await openTab(page, name, "news");
  await page.waitForSelector("#news .nw-row", { timeout: 30_000 });
  check(await page.isVisible("#fitness"), `${name}: the fitness banner is hidden on the News tab`);
  const banner = await page.textContent("#news .nw-banner");
  check(/Shown as it arrives, day and night\..*textbook, not tested.*It changes no alert, grade or plan\./
    .test(banner.replace(/\s+/g, " ")), `${name}: the Events tab does not say its links are untested or that it changes no alert`);
  check(/made-up sample items, not real news/.test(banner.replace(/\s+/g, " ")),
    `${name}: practice news is not labelled made-up`);
  const rows = await page.$$eval("#news .nw-row", (els) => els.map((el) => ({
    title: el.querySelector(".nw-title b").textContent,
    labels: [...el.querySelectorAll(".nw-times dt")].map((d) => d.textContent),
    times: [...el.querySelectorAll(".nw-times dd")].map((d) => d.textContent),
    links: [...el.querySelectorAll("a")].map((a) => [a.getAttribute("href"), a.rel, a.target]),
  })));
  for (const r of rows) {  // every row: the source's time, the app's time and the gap, to the second
    check(r.title.startsWith("Practice sample:"), `${name}: a practice news row is not labelled: "${r.title}"`);
    check(r.labels.length === 3 && r.labels[1] === "App recorded" && r.labels[2] === "Gap",
      `${name}: a news row lacks its three times (${r.labels.join(", ")})`);
    check(HMS.test(r.times[0]) && HMS.test(r.times[1]) && GAP.test(r.times[2]),
      `${name}: a news row's times are not to the second (${r.times.join(", ")})`);
    for (const [href, rel, target] of r.links) {
      check(/^https?:\/\//.test(href) && /noopener/.test(rel) && target === "_blank", `${name}: unsafe news link ${href}`);
    }
  }
  await checkMayMove(page, name);
  await checkTracker(page, name);
  for (const k of ["filing", "linked", "mine", "all"]) {  // each chip counts the rows it lists
    await page.click(`#news [data-nfilter="${k}"]`);
    await page.waitForSelector(`#news [data-nfilter="${k}"].on`, { timeout: 5_000 });
    const [chip, listed] = await page.evaluate((f) => [
      Number(document.querySelector(`#news [data-nfilter="${f}"] small`).textContent),
      document.querySelectorAll("#news .nw-row").length], k);
    check(chip === listed, `${name}: the News ${k} chip says ${chip} but ${listed} rows are listed`);
  }
  const buttons = await page.$$eval("#news button", (b) => b.map((x) => x.textContent).join(" "));
  check(!/\b(buy|sell)\b/i.test(buttons), `${name}: the News tab has a buy or sell button`);
  await checkNewsShare(page, name);
  check(/Practice samples[\s\S]*Reading/.test(await page.textContent("#news .nw-sources")),
    `${name}: the News tab does not show its source reading`);
  await openTab(page, name, "market");
  await page.waitForSelector("#news", { state: "hidden", timeout: 5_000 });
}

// The Events tab's Share (0.26.0; Download on a computer): the last 7 days of saved items as one CSV, with each
// item's source time and arrival time, outside text made safe for a spreadsheet, and (0.26.1) their price record as
// a second file, joined to the first by item_id.
async function checkNewsShare(page, name) {
  const button = await page.$("#news [data-nshare]");
  check(button && (await button.textContent()) === "Download 7 days" && (await button.boundingBox()).height >= 44,
    `${name}: the Events tab has no Download 7 days button a thumb can hit`);
  const files = {};
  const reads = [];
  const onDownload = (download) => reads.push(download.path().then((file) => {
    files[download.suggestedFilename()] = fs.readFileSync(file, "utf8");
  }));
  page.on("download", onDownload);
  await button.click();
  for (const end = Date.now() + 15_000; reads.length < 2 && Date.now() < end;) await page.waitForTimeout(100);
  page.off("download", onDownload);
  await Promise.all(reads);
  const names = Object.keys(files);
  const news = names.find((f) => /^obscan-news-\d{4}-\d{2}-\d{2}-to-\d{4}-\d{2}-\d{2}\.csv$/.test(f));
  const record = names.find((f) => /^obscan-news-prices-\d{4}-\d{2}-\d{2}-to-\d{4}-\d{2}-\d{2}\.csv$/.test(f));
  check(names.length === 2 && news && record,
    `${name}: the Events tab's share gave ${names.join(", ") || "no file"}, not the news and its price record`);
  if (!news || !record) return;
  const lines = files[news].trim().split("\n");
  check(lines.length === 3 && lines[0] === NEWS_HEADER && lines[1].includes('"\'=1+1 Smoke headline, with a comma"')
    && lines[1].endsWith(`,${SMOKE_ID}`)
    && lines[2].includes(",NSE filings,NSE published,filing,Smoke Test Limited,Outcome of Board Meeting,"),
    `${name}: the news export ${news} is not the two saved items with their times:\n${files[news]}`);
  const rows = files[record].trim().split("\n");
  check(rows.length === 3 && rows[0] === PRICE_HEADER && rows.slice(1).every((r) => r.startsWith(`${SMOKE_ID},`))
    && rows[1].includes(',ET Markets,"\'=1+1 Smoke headline, with a comma",INFY,ok,')
    && rows[1].endsWith(",1500.00,1501.50,1503.00,1504.00,1506.00,1510.00,10.0,56.6,46.6,66.7,11.2,yes,yes,yes")
    && rows[2].endsWith(`,TCS,off feed${",".repeat(14)}`),  // no price: every number and yes/no left empty
    `${name}: the price record ${record} is not the headline's two checks:\n${files[record]}`);
  const msg = await page.textContent('#news [data-k="sharemsg"]');
  check(/^Downloading 2 saved items and 2 price checks, \d{4}-\d{2}-\d{2} to \d{4}-\d{2}-\d{2}…$/.test(msg),
    `${name}: the Events tab's share message reads "${msg}"`);
}

async function checkBoard(page, name) {
  await openTab(page, name, "board");
  await page.waitForSelector('#board [data-k="filter"] button', { timeout: 20_000 });
  check(await page.isVisible("#fitness"), `${name}: the fitness banner is hidden on the Board tab`);
  const text = await page.textContent("#board");
  check(/Not a tested signal\. Paper only\./.test(text), `${name}: the Board lacks its not-a-tested-signal line`);
  check(!TRADE_VERBS.test(text), `${name}: the Board uses a trade verb: ${text.match(TRADE_VERBS)}`);
  for (const row of await page.$$("#board .bd-row")) {  // every stock row shows its class and after-costs verdict
    check(Boolean(await row.$(".bd-verdict .xp-badge")), `${name}: a Board row hides its after-costs verdict`);
    const label = await row.$eval(".bd-verdict .bd-class", (el) => el.textContent).catch(() => "");
    check(BOARD_CLASSES.includes(label), `${name}: a Board row lacks its class label ("${label}")`);
  }
  for (const k of ["actionable", "watch", "context", "expired", "all"]) {  // each chip counts the rows it lists
    await page.click(`#board [data-bfilter="${k}"]`);
    await page.waitForSelector(`#board [data-bfilter="${k}"].on`, { timeout: 5_000 });
    const [chip, listed] = await page.evaluate((f) => [   // one read, so a repaint cannot fall between the two
      Number(document.querySelector(`#board [data-bfilter="${f}"] small`).textContent),
      document.querySelectorAll("#board .bd-row").length], k);
    check(chip === listed, `${name}: the Board's ${k} chip says ${chip} but ${listed} rows are listed`);
  }
  const indices = await page.textContent('#board [data-k="idx"]');
  check(!/\b(CE|PE)\b/.test(indices), `${name}: an index on the Board shows an option side`);
  check(/not support\/resistance/.test(await page.textContent('#board [data-k="idx-note"]')),
    `${name}: the Board's index levels are not labelled as positioning`);
}

async function checkResearch(page, name) {
  await openTab(page, name, "research");
  await page.waitForSelector('#research [data-k="sub"]:not(:empty), #research .rv-body .empty', { timeout: 20_000 });
  check(await page.isVisible("#research .rv-banner"), `${name}: the research banner is hidden`);
  const banner = (await page.textContent('#research [data-k="banner"]')).trim();
  check(banner === BANNER, `${name}: the research banner is not the registered text: "${banner}"`);
  await page.waitForSelector("#research .rv-gate", { timeout: 20_000 });  // the forward test: the gate on acting
  check(/Forward test/.test(await page.textContent("#research .rv-gate")), `${name}: the Research tab hides the forward test`);
  check(Boolean(await page.$('#research [data-rexport="trades"]')) && Boolean(await page.$('#research [data-rexport="slices"]')),
    `${name}: the Research tab has no CSV export`);
  await page.evaluate(() => document.querySelector("#research").scrollTo(0, 10_000));
  check(await page.isVisible("#research .rv-banner"), `${name}: the research banner scrolls away`);
  await openTab(page, name, "market");
  await page.waitForSelector("#research", { state: "hidden", timeout: 5_000 });
}

// Signals (0.19.0): the practice feed shows made-up rows, labelled as such, for the two strategies, the registered
// forward test's tally, and the shadow bucket apart from it; no button on it can place anything.
async function checkSignals(page, name) {
  await openTab(page, name, "signals");
  await page.waitForSelector("#signals .sg-row", { timeout: 20_000 });
  const rows = await page.$$eval("#signals .sg-row .sg-sym", (els) => els.map((el) => el.textContent));
  check(rows.length === 3 && rows.every((s) => s.startsWith("EXAMPLE-")), `${name}: Signals' practice rows ${rows}`);
  check(/made up/.test(await page.textContent('#signals [data-k="status"]')),
    `${name}: the Signals tab does not say its practice rows are made up`);
  check(/Not financial advice/.test(await page.textContent("#signals .bd-banner")),
    `${name}: the Signals banner lost its disclaimer`);
  const rules = await page.$$eval("#signals .sg-rule h3", (els) => els.map((el) => el.textContent));
  check(rules.join("|") === "Results-day short|Gap-down rebound buy", `${name}: Signals rules ${rules}`);
  // 0.23.0: each idea says its trade in plain words and its confidence grade, with the evidence behind it
  const chips = await page.$$eval("#signals .sg-rule .sg-rh .sg-grade", (els) => els.map((el) => el.textContent));
  // 0.24.2: the approved rule; the results short is Medium until today's setup is known, the gap-down buy
  // Experimental with four failed checks
  check(chips.join("|") === "Medium confidence|Experimental confidence", `${name}: the rules' grades ${chips}`);
  const hows = await page.$$eval("#signals .sg-row .sg-how", (els) => els.map((el) => el.textContent));
  check(hows.length === 3 && hows.some((t) => t.startsWith("Bought EXAMPLE-A at ₹483.00 at 09:08. Sell it at"))
    && hows.some((t) => t.startsWith("Not traded: ")), `${name}: the rows do not say their trade in plain words`);
  check((await page.$$("#signals .sg-row .sg-conf .sg-grade")).length === 2,
    `${name}: the traded rows do not carry their grade`);
  check((await page.$$('#signals [data-k="graderule"] details li')).length === 4,
    `${name}: the tab does not say how the confidence grade works`);
  // 0.24.1: each period with its dates, the checks passed in the panel's summary, the notes and what was tested
  const evs = await page.$$eval("#signals .sg-rule .sg-ev", (els) => els.map((el) => el.textContent));
  const spans = await page.$$eval("#signals .sg-rule .sg-evt tbody th small", (els) => els.map((el) => el.textContent));
  check((await page.$$("#signals .sg-rule .sg-evt tbody tr")).length === 4 && evs.length === 2
    && evs[0].includes("5 of 5 checks passed, 1 does not apply")
    && evs[1].includes("1 of 5 checks passed, 1 does not apply")
    && evs.every((t) => t.includes("What was tested") && t.includes("Rules picked") && t.includes("Untouched"))
    && evs[0].includes("does not apply (the research marked it n/a)") && evs[0].includes("○")
    && spans.join("|").startsWith("Feb–Dec 2024|9 Jan 2025 – 16 Nov 2026")
    && (await page.$$("#signals .sg-rule .sg-ev .sg-notes li")).length >= 10,
  `${name}: the evidence panel lacks its periods and dates, its checks passed, its notes or what was tested`);
  const labels = await page.$$eval("#signals .sg-rule .sg-label", (els) => els.map((el) => el.textContent));
  check(labels.join("|") === "works (backtest)|paper-trade", `${name}: Signals rule labels ${labels}`);
  check((await page.$$('#signals [data-k="tally"] .sg-tally')).length === 2,
    `${name}: the registered tally is not one per strategy`);
  check(/8531f2d9a3bd/.test(await page.textContent('#signals [data-k="registered"]')),
    `${name}: the registered settings fingerprints are not shown`);
  const shadow = await page.textContent('#signals [data-k="shadow"]');
  const grades = await page.$$eval('#signals [data-k="shadow"] .sg-grade', (els) => els.map((el) => el.textContent));
  check((await page.$$('#signals [data-k="shadow"] .sg-shadow')).length === 2 && !/Rules pending/.test(shadow)
    && shadow.includes("Research code: SHADOW_EVE_CONDOR") && shadow.includes("Research code: SHADOW_WING_RATIO")
    && shadow.includes("No paper trades yet") && shadow.includes("Expiry-eve range trade (condor)")
    && shadow.includes("Expiry-day option skew buy")
    && (await page.$$('#signals [data-k="shadow"] .sg-how')).length === 2
    && grades.join("|") === "Experimental confidence|Experimental confidence"
    && (await page.$$('#signals [data-k="shadow"] details')).length === 4,
    `${name}: the shadow bucket does not show its two experiments with their trade, grade, rules and evidence`);
  check(/15:15 to 15:26/.test(await page.textContent('#signals [data-k="exit"]')),
    `${name}: the Signals tab lost its MIS square-off note`);
  // The option-chain recorder (0.21.0): off on the practice feed, saying why; the recorded day is listed with its
  // Download button (Share in the phone app), the only kind of button on the tab: none can place anything.
  const chain = await page.textContent('#signals [data-k="chain"]');
  check(/Not recording on the practice feed/.test(chain) && /last 10 days/.test(chain)
    && /bid_qty/.test(chain) && /Market data only/.test(chain),
    `${name}: the recorder card does not say what it records and why it is off: ${chain}`);
  const buttons = await page.$$eval("#signals button", (els) => els.map((el) => [el.dataset.chainShare, el.textContent]));
  check(buttons.length === 1 && buttons[0][0] === CHAIN_DAY && buttons[0][1] === "Download",
    `${name}: the Signals tab's buttons ${JSON.stringify(buttons)}`);
  const [download] = await Promise.all([page.waitForEvent("download", { timeout: 10_000 }),
    page.click(`#signals [data-chain-share="${CHAIN_DAY}"]`)]);
  check(download.suggestedFilename() === CHAIN_DAY && fs.readFileSync(await download.path(), "utf8") === CHAIN_TEXT,
    `${name}: the recorded day did not download whole`);
  const overflow = await page.evaluate(() => document.querySelector("#signals").scrollWidth
    - document.querySelector("#signals").clientWidth);
  check(overflow <= 1, `${name}: the Signals tab scrolls sideways by ${overflow}px`);
  await openTab(page, name, "market");
  await page.waitForSelector("#signals", { state: "hidden", timeout: 5_000 });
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

// The guide (0.12.0): it opens by itself the first time, leads with the verdict in plain words, and has every screen
// and the words. Closed once, it stays closed.
async function checkFirstRunGuide(page, name) {
  await page.waitForSelector("#guide[open] .g-start li", { timeout: 15_000 });
  const lead = await page.textContent("#guide .g-start li");
  check(/^Not a tip service/.test(lead), `${name}: the guide does not lead with the verdict ("${lead}")`);
  await page.click('#guideTabs [data-gtab="screens"]');
  for (const screen of ["Trading ideas", "Events", "Market", "Flow", "Board", "Chart", "Alerts", "Research",
    "Settings"]) {
    check(await page.isVisible(`#guideBody dt:text-is("${screen}")`), `${name}: the guide has no "${screen}" screen`);
  }
  await page.click('#guideTabs [data-gtab="grades"]');  // 0.16.0: the grades in plain words and rupees
  await page.waitForSelector("#guideBody .g-grade", { timeout: 5_000 });
  const sheet = await page.textContent("#guideBody");
  const letters = await page.$$eval("#guideBody .g-grade > .grade", (els) => els.map((el) => el.textContent).join(""));
  check(letters === "ABC" && /not a buy signal/.test(sheet) && /for every ₹1,000 risked/.test(sheet)
    && /After costs/.test(sheet), `${name}: the Grades sheet does not explain the grades in rupees`);
  const hours = await page.$$eval("#guideBody .g-hours li:not(.g-hh)", (els) => els.map((el) => el.textContent));
  const heads = await page.$$eval("#guideBody .g-hours li.g-hh", (els) => els.map((el) => el.textContent));
  check(/Why 13:00\?/.test(sheet) && hours.length === 7 && hours.every((h) => /₹/.test(h))  // 0.17.0: why the afternoon
    && heads.join(" | ") === "Before 13:00: grade A not possible | From 13:00: grade A possible"
    && /a lean, not a law/.test(sheet), `${name}: the Grades sheet does not show why A needs 13:00 (${hours.join(", ")})`);
  await page.click('#guideTabs [data-gtab="words"]');
  await page.fill("#guideFind", "vwap");
  const words = await page.textContent("#guideWords");
  check(/^VWAP/.test(words.trim()) && /average traded price/.test(words), `${name}: the guide cannot find VWAP`);
  await page.click("#guideClose");
  await page.waitForSelector("#guide:not([open])", { state: "attached", timeout: 5_000 });
}

// The card's grade (0.16.0) says its place in words and opens the Grades sheet at this setup: its checks and why.
async function checkGradeChip(page, name, card) {
  const chip = await page.$(`${card} .grade-chip`);
  check(chip, `${name}: the card's grade is not a button that explains it`);
  const words = (await chip.textContent()).replace(/\s+/g, " ");
  const grade = (/Grade ([ABC]) · (top|middle|lowest) of 3/.exec(words) || [])[1];
  check(grade, `${name}: the card's grade does not say its place ("${words}")`);
  await chip.evaluate((el) => el.click());
  await page.waitForSelector("#guide[open] .g-mine", { timeout: 5_000 });
  const mine = (await page.textContent("#guide .g-mine")).replace(/\s+/g, " ");
  check(mine.includes(`This setup: grade ${grade}`) && mine.includes(`so grade ${grade}.`)
    && (mine.match(/passes|fails|not known yet/g) || []).length === 5, `${name}: the Grades sheet does not explain this setup ("${mine}")`);
  await page.click("#guideClose");
  await page.waitForSelector("#guide:not([open])", { state: "attached", timeout: 5_000 });
}

// On a phone a hover hint never shows: pressing and holding anything with one shows it instead.
async function checkHoldHint(page) {
  const box = await page.locator("#breadth").boundingBox();
  const cdp = await page.context().newCDPSession(page);
  const at = [{ x: box.x + box.width / 2, y: box.y + box.height / 2 }];
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: at });
  await page.waitForTimeout(700);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  check(await page.isVisible("#hint") && /advancing vs declining/.test(await page.textContent("#hint")),
    "phone: pressing and holding the breadth shows no hint");
}

// Settings marks the tested rules and says what changing one does to the forward test, before saving.
async function checkRuleWarning(page, name) {
  check(await page.isHidden("#ruleWarn") && (await page.textContent("#setSave")).trim() === "Save",
    `${name}: Settings warns before anything changed`);
  const before = await page.inputValue("#setTimeframes");
  await page.fill("#setTimeframes", "5");
  const warn = await page.textContent("#ruleWarn");
  check(await page.isVisible("#ruleWarn") && /tested rule: timeframes/.test(warn) && /13 Dec 2026/.test(warn),
    `${name}: changing the timeframes gives no warning ("${warn}")`);
  check(/change tested rules/.test(await page.textContent("#setSave")), `${name}: Save does not say it changes rules`);
  await page.fill("#setTimeframes", before);
  check(await page.isHidden("#ruleWarn"), `${name}: the warning stays after the change was undone`);
}

// Choosing a risk profile in Settings shows its own measured record, how often it lost first, before saving.
async function checkProfileChoice(page, name) {
  await page.click("#settingsBtn");
  await page.waitForSelector("#settings[open] #ntProfile", { timeout: 10_000 });
  check(await page.isHidden("#appUpdates") && await page.isHidden("#autoRun"),
    `${name}: Settings offers app updates or Auto-run outside the Android app`);
  check(await page.$eval("#sgStream", (el) => el.checked),  // 0.24.0: the option stream's switch, on by default
    `${name}: Settings has no "Stream NIFTY option prices" switch, on by default`);
  await page.selectOption("#ntProfile", "careful");
  const record = await page.textContent("#ntProfileRecord");
  check(record.startsWith("Careful: ") && record.includes("of its trades lost money after costs"),
    `${name}: Settings shows "${record}" for Careful`);
  await checkRuleWarning(page, name);
  await page.keyboard.press("Escape");
  await page.waitForSelector("#settings:not([open])", { state: "attached", timeout: 5_000 });
}

// Settings, Tools (0.25.0): the expired option history tool opens from Settings with Test (1 contract) first, a
// progress line, Set A always on and two Set B choices; without an Upstox login nothing can start.
async function checkExpiredTool(page, name) {
  await page.click("#settingsBtn");
  await page.waitForSelector("#settings[open] #exOpen", { timeout: 10_000 });
  await page.click("#exOpen");
  await page.waitForSelector("#expired[open] #exSets input[data-set]", { timeout: 10_000 });
  check(!(await page.$("#settings[open]")), `${name}: Settings stays open under the expired-history tool`);
  check((await page.textContent("#exTest")).trim() === "Test (1 contract)", `${name}: no "Test (1 contract)" button`);
  const line = await page.$eval("#exLine", (el) => [el.getAttribute("role"), el.textContent]);
  check(line[0] === "status" && /^Run Test \(1 contract\) first/.test(line[1]),
    `${name}: the progress line is missing or says "${line[1]}"`);
  const sets = await page.$$eval("#exSets input[data-set]", (els) => els.map((el) => [el.dataset.set, el.checked,
    el.disabled]));
  check(JSON.stringify(sets) === JSON.stringify([["A", true, true], ["futures", false, false],
    ["bnweekly", false, false]]), `${name}: the sets are ${JSON.stringify(sets)}`);
  check(/not logged in/.test(await page.textContent("#exLogin")) && await page.isDisabled("#exTest")
    && await page.isDisabled("#exStart") && await page.isDisabled("#exStop"),
  `${name}: the tool can start without an Upstox login`);
  check(/Download\/upstox_expired/.test(await page.textContent("#expired .hint")),
    `${name}: the tool does not say where the files go`);
  await page.keyboard.press("Escape");
  await page.waitForSelector("#expired:not([open])", { state: "attached", timeout: 5_000 });
}

// Risk profiles (0.11.0): a grade-A plan alert opens every factor behind it in place, and stays open while new
// alerts arrive. The practice session reaches 13:00, when grade A becomes possible, about four minutes in.
const PLAN_TIMEOUT_MS = 7 * 60_000;
async function checkPlanAlert(browser) {
  const context = await browser.newContext({ viewport: { width: 1366, height: 860 } });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("#guide[open]", { timeout: 15_000 });  // first run: the guide comes first
  await page.click("#guideClose");
  await page.click('#alertSeg button[data-filter="all"]');
  await page.waitForSelector("#alerts .a-check", { state: "attached", timeout: PLAN_TIMEOUT_MS });
  const plain = (await page.textContent("#alerts .a-plain")).trim();
  check(/^(Buy|Sell) idea: get in near ₹[\d,.]+, get out at ₹[\d,.]+ if wrong/.test(plain) && /Paper only/.test(plain),
    `a plan alert's plain line reads "${plain}"`);
  const opened = await page.evaluate(() => {
    const box = document.querySelector("#alerts .a-check");
    box.open = true;
    return { key: box.dataset.check, text: box.textContent, groups: box.querySelectorAll("h4").length };
  });
  check(opened.groups === 3 && /Decides the grade/.test(opened.text) && /Not measured by the app/.test(opened.text)
    && /F&O ban list/.test(opened.text), "the factor checklist of a grade-A plan is incomplete");
  const line = await page.$("#alerts .a-prof");  // the default profile (Tested) adds a line only with a risk set
  if (line) {
    const text = (await line.textContent()).trim();
    check(/^(Careful|Tested|Bold)(: | skips it: )/.test(text), `the profile line reads "${text}"`);
  }
  await page.evaluate(() => { document.getElementById("alerts")._h = ""; });  // force the next re-draw
  await page.waitForTimeout(3_000);
  const stillOpen = await page.evaluate((key) => !!document.querySelector(`.a-check[open][data-check="${key}"]`),
    opened.key);
  check(stillOpen, "the factor checklist closed when the alert list was re-drawn");
  check(errors.length === 0, `plan alert: page errors:\n  ${errors.join("\n  ")}`);
  await context.close();
  console.log("ok - plan alert checklist");
}

// App updates (0.18.0): inside the Android app (here a stand-in for its window.ObscanUpdater) Settings shows the
// version, checks on a tap, offers a newer release with its notes and size, marks the settings button, and installs
// only on a tap. On a computer, with no Android app around it, the card stays hidden (run() checks that).
async function checkUpdates(browser) {
  const context = await browser.newContext({ ...devices["Pixel 7"] });
  await context.addInitScript(() => {
    const base = { installed: { name: "0.18.0", code: 21 }, auto: true, checked_at: null, phase: "idle",
      message: "", progress: 0, permission: false, latest: null };
    window.__upCalls = [];
    window.ObscanUpdater = {
      state: () => JSON.stringify(base),
      check: () => {
        window.__upCalls.push("check");
        setTimeout(() => window.__obscanUpdate(JSON.stringify({ ...base, phase: "available", checked_at: Date.now(),
          message: "0.18.1 is ready to install.", latest: { name: "0.18.1", code: 22, size: 31457280,
            notes: "Same as 0.18.0.", published: "2026-12-24" } })), 50);
      },
      install: () => window.__upCalls.push("install"),
      setAuto: (on) => window.__upCalls.push(`auto:${on}`),
      openInstallSettings: () => window.__upCalls.push("allow"),
    };
    // Auto-run (0.22.0): a stand-in for the Android app's window.ObscanAuto, battery still optimised.
    let auto = { on: true, keep: true, next: Date.UTC(2026, 11, 29, 3, 0), exact: true, battery: false, notify: true };
    window.__arCalls = [];
    window.ObscanAuto = {
      state: () => JSON.stringify(auto),
      set: (on, keep) => { window.__arCalls.push(`set:${on}:${keep}`); auto = { ...auto, on, keep }; },
      openBattery: () => window.__arCalls.push("battery"),
      openAlarms: () => window.__arCalls.push("alarms"),
    };
  });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("#guide[open]", { timeout: 15_000 });
  await page.click("#guideClose");
  await page.click("#settingsBtn");
  await page.waitForSelector("#settings[open] #appUpdates", { state: "visible", timeout: 10_000 });
  check((await page.textContent("#upNow")) === "This app: 0.18.0" && await page.isHidden("#upOffer")
    && /Not checked yet/.test(await page.textContent("#upStatus")), "updates: the card does not show this version");
  await page.click("#upCheck");
  await page.waitForSelector("#upOffer", { state: "visible", timeout: 5_000 });
  const offer = (await page.textContent("#upOffer")).replace(/\s+/g, " ");
  check(/What is new in 0\.18\.1, published 2026-12-24/.test(offer) && /Same as 0\.18\.0\./.test(offer)
    && /Download and install 0\.18\.1 \(30\.0 MB\)/.test(offer) && /before 09:00 or after 15:31/.test(offer),
  `updates: the offer reads "${offer}"`);
  check(await page.$eval("#settingsBtn", (el) => el.classList.contains("has-update")),
    "updates: the settings button is not marked when an update is ready");
  await page.click("#upInstall");
  await page.uncheck("#upAuto");
  const calls = await page.evaluate(() => window.__upCalls.join(","));
  check(calls === "check,install,auto:false", `updates: the card called ${calls}`);
  // Auto-run: the next start in India time, the battery fix offered, and the two switches (0.22.0).
  check(await page.isVisible("#autoRun") && await page.isChecked("#arOn") && !(await page.isChecked("#arStop")),
    "auto-run: the card does not show its switches as set");
  const status = await page.textContent("#arStatus");
  check(/^Next start: Tue,? 29 Dec,? 08:30 \(India time\)\./.test(status) && /Unrestricted/.test(status),
    `auto-run: the status reads "${status}"`);
  check(await page.isVisible("#arBattery") && await page.isHidden("#arAlarms"), "auto-run: the wrong fix is offered");
  await page.click("#arBattery");
  await page.check("#arStop");
  await page.uncheck("#arOn");
  check(await page.isDisabled("#arStop") && /^Off/.test(await page.textContent("#arStatus")),
    "auto-run: switching it off does not show");
  const arCalls = await page.evaluate(() => window.__arCalls.join(","));
  check(arCalls === "battery,set:true:false,set:false:false", `auto-run: the card called ${arCalls}`);
  check(errors.length === 0, `updates: page errors:\n  ${errors.join("\n  ")}`);
  await context.close();
  console.log("ok - app updates and auto-run cards");
}

async function run(browser, name, options) {
  const context = await browser.newContext(options);
  const page = await context.newPage();
  const errors = [];
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await checkFirstRunGuide(page, name);
  await page.waitForSelector("#signals", { state: "visible", timeout: 30_000 });
  await checkHomeAndZones(page, name);

  await openTab(page, name, "market");
  await page.waitForSelector(".tile", { timeout: WARM_TIMEOUT_MS });
  await page.waitForFunction(() => /^Not a tip service/.test(document.querySelector("#fitnessText")?.textContent.trim()),
    null, { timeout: 10_000 });
  const fitness = await page.textContent("#fitnessText");
  check(/paper until the forward test decides/.test(fitness), `${name}: the plain verdict is missing (${fitness})`);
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
  if (name === "phone") await checkHoldHint(page);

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
  await checkGradeChip(page, name, card);
  if (name === "phone") {
    await page.evaluate(() => document.querySelector("#sheet.open [data-close]")?.click());
    await page.waitForSelector("#sheet:not(.open)", { state: "attached", timeout: 5_000 });
    for (const view of ["chart", "side", "news", "signals", "flow", "board", "research", "market"]) {  // they stay
      await openTab(page, name, view);
      check(await page.isVisible("#fitness") && await page.isVisible("#dataLine"),
        `phone: the fitness banner or the data line is hidden on the ${view} screen`);
      const [title, purpose, label, line] = await page.evaluate((v) => {  // the bar names the tab and its purpose
        const tab = document.querySelector(`#tabs button[data-view="${v}"], #subtabs button[data-view="${v}"]`);
        return [document.querySelector("#pageTitle").textContent, document.querySelector("#pagePurpose").textContent,
          tab.querySelector("span").textContent, tab.dataset.purpose];
      }, view);
      check(title === label && purpose === line && line && await page.isVisible("#pagePurpose"),
        `phone: the ${view} tab does not say its name and what it is for ("${title}", "${purpose}")`);
    }
    check(/^\d\d:\d\d:\d\d$/.test((await page.textContent("#lineClock")).trim()),
      "phone: the data line does not start with the exchange clock");
  }

  await checkNews(page, name);
  await checkSignals(page, name);
  await checkFlow(page, name);
  await checkBoard(page, name);
  await checkResearch(page, name);
  await checkIndexCard(page, name);

  if (name === "phone") {  // the verdict stays on one line; Why opens the reason and the Evidence link under it
    check(await page.isHidden("#fitnessText"), "phone: the paper-only line opens already expanded");
    await page.click("#fitnessWhy");
    check(await page.isVisible("#fitnessText") && await page.isVisible("#fitnessMore"), "phone: Why does not open the reason");
  }
  await openDialog(page, name === "phone" ? "#fitnessMore" : "#evidenceBtn", "#evidence", ".ev-table",
    ["negative option expectancy", "Every other alert, tested", "Index options: what buyers paid",
      "Option levels against what followed",
      "Risk profiles: three ways to trade the same plans", "Every factor tested", "None is told apart"]);
  await openDialog(page, name === "phone" ? "#dataLine" : "#healthBtn", "#health", "dl.hl");  // phone: no pulse button
  await checkProfileChoice(page, name);
  await checkExpiredTool(page, name);

  check(errors.length === 0, `${name}: console errors:\n  ${errors.join("\n  ")}`);
  await context.close();
  console.log(`ok - ${name}`);
}

(async () => {
  const { server, home, log } = startServer();
  let failed = false;
  try {
    await waitForServer();
    fs.mkdirSync(path.join(home, "chain"), { recursive: true });
    fs.writeFileSync(path.join(home, "chain", CHAIN_DAY), CHAIN_TEXT);
    seedNews(home);
    const browser = await chromium.launch();
    try {
      await run(browser, "desktop", { viewport: { width: 1366, height: 860 } });
      await run(browser, "phone", { ...devices["Pixel 7"] });
      await checkUpdates(browser);
      await checkPlanAlert(browser);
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
