const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const base = process.argv[2];
const errors = [];
const api = "**/api/annotations";

async function login(page, name, url = base) {
  page.setDefaultTimeout(9000);
  page.on("pageerror", (error) => { console.error(error); errors.push(error.message); });
  await page.goto(url);
  await page.waitForSelector("#initialQuotaInput:visible");
  await page.fill("#labelerNameInput", name);
  await page.fill("#labelerPasswordInput", "1234");
  await page.click("#entrySubmitBtn");
  await page.waitForSelector("#tab-stage0:visible");
  assert(!page.url().includes("session="));
}

async function gate(page, code = "PG_INDOOR") {
  await page.click(`label[for="stage0_usability_${code}"]`);
}

async function submit(page) {
  await page.click("#saveStayBtn");
  await page.waitForSelector("#savedBadge.badge-ok");
}

async function readState(page) {
  return page.evaluate(async () => {
    const { fetchJson } = await import("./static/theme.js");
    const id = sessionStorage.getItem("rl_active_session_id");
    return fetchJson(`/api/sessions/${id}/workspace`);
  });
}

async function verifyDraft(page) {
  await gate(page);
  await submit(page);
  await gate(page, "PG_PORTRAIT_SELFIE");
  await page.waitForSelector("#savedBadge.badge-accent");
  await page.reload();
  await page.waitForSelector("#savedBadge.badge-accent");
  const { annotations, drafts } = await readState(page);
  const id = Object.keys(annotations)[0];
  assert.equal(annotations[id].stage0_usability, "PG_INDOOR");
  assert.equal(drafts[id].stage0_usability, "PG_PORTRAIT_SELFIE");
  await submit(page);
  const after = await readState(page);
  assert.equal(after.annotations[id].stage0_usability, "PG_PORTRAIT_SELFIE");
  assert.equal(after.annotations[id].elapsed_ms, annotations[id].elapsed_ms);
  assert.deepEqual(after.drafts, {});
}

async function retryTest(page, droppedReply, truncated = false) {
  const sent = [];
  await page.route(api, async (route) => {
    sent.push(route.request().postDataJSON());
    if (sent.length !== 1) return route.continue();
    if (droppedReply) await route.fetch();
    if (truncated) return route.fulfill({ status: 200, contentType: "application/json", body: "{" });
    return route.abort();
  });
  await gate(page);
  await page.waitForSelector("#recoveryPanel:visible");
  if (droppedReply) {
    await submit(page);
    assert.deepEqual(sent.map((s) => s.status), ["draft", "draft", "submitted"]);
    assert.notEqual(sent[2].client_request_id, sent[0].client_request_id);
    assert.equal(sent[2].base_revision, 1);
  } else {
    await page.click(".toast-action-btn");
    await page.waitForSelector("#savedBadge.badge-accent");
    assert.deepEqual((await readState(page)).annotations, {});
  }
  assert.deepEqual(sent[0], sent[1]);
}

async function verifyTie(page) {
  await gate(page, "PG_OUTDOOR_SCENE");
  for (const selector of ['label[for="stage0_viewpoint_VP_GROUND"]', "#tab-0",
    'label[for="ax0_LC02"]', 'label[for="ax0_LC03"]', "#tab-summary"]) {
    await page.click(selector);
  }
  const response = page.waitForResponse((res) =>
    res.url().endsWith("/api/annotations") && res.request().postDataJSON().dominant_tie);
  await page.click('label[for="dominant_none"]');
  assert.equal((await response).status(), 200);
  await page.reload();
  await page.waitForSelector("#tab-summary");
  assert(await page.isChecked("#dominant_none"));
}

async function verifyConflict(page) {
  const other = await page.context().newPage();
  await login(other, "Concurrent");
  await gate(page);
  await submit(page);
  await gate(other, "PG_PORTRAIT_SELFIE");
  await other.waitForSelector("#recoveryPanel:visible");
  assert(await other.isDisabled("#saveStayBtn"));
  const state = await readState(other);
  assert.deepEqual(state.drafts, {});
  assert.equal(Object.values(state.annotations)[0].stage0_usability, "PG_INDOOR");
  const download = other.waitForEvent("download");
  await other.click("#downloadEdits");
  assert.match((await download).suggestedFilename(), /edits-.*json/);
}

async function delayFirstRequest(page) {
  let release;
  const paused = new Promise((resolve) => { release = resolve; });
  await page.route(api, async (route) => {
    await paused;
    await route.continue();
  }, { times: 1 });
  return release;
}

async function confirmDuringAutosave(page) {
  const release = await delayFirstRequest(page);
  const started = page.waitForRequest(api);
  await gate(page);
  await started;
  await page.click("#saveStayBtn");
  await gate(page, "PG_PORTRAIT_SELFIE");
  const latest = page.waitForResponse((response) =>
    response.url().endsWith("/api/annotations") && response.request().postDataJSON().stage0_usability === "PG_PORTRAIT_SELFIE");
  release();
  assert.equal((await latest).request().postDataJSON().status, "draft");
  const result = await readState(page);
  assert.equal(Object.values(result.annotations)[0].stage0_usability, "PG_INDOOR");
  assert.equal(Object.values(result.drafts)[0].stage0_usability, "PG_PORTRAIT_SELFIE");
}

async function navigateDuringSave(page) {
  await page.selectOption("#statusFilter", "todo");
  await gate(page);
  await page.waitForSelector("#savedBadge.badge-accent");
  const release = await delayFirstRequest(page);
  const started = page.waitForRequest(api);
  await page.click("#saveStayBtn");
  await started;
  await page.click("#nextBtn");
  release();
  await page.waitForFunction(() => document.querySelector("#positionLabel").textContent.includes("#1 / 2"));
  await page.waitForSelector("#saveStayBtn:enabled");
  assert.equal(Object.keys((await readState(page)).annotations).length, 1);
}

async function verifyPreview(page) {
  await gate(page);
  await page.waitForSelector("#savedBadge.badge-accent");
  const rows = await page.evaluate(async () => {
    const { buildDemoExportFile } = await import("./static/demo_admin.js");
    const results = [];
    for (const suffix of ["", "?include_drafts=true"]) {
      const file = await buildDemoExportFile("/api/admin/export/json" + suffix);
      results.push(JSON.parse(file.content).annotations.map((a) => a.status));
    }
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = () => { throw new DOMException("Quota", "QuotaExceededError"); };
    window.restoreStorage = () => { Storage.prototype.setItem = original; };
    return results;
  });
  assert.equal(rows[0].includes("draft"), false);
  assert.equal(rows[1].length, rows[0].length + 1);
  await page.click("#saveStayBtn");
  await page.waitForSelector("#recoveryPanel:visible");
  assert.deepEqual((await readState(page)).annotations, {});
  await page.evaluate(() => window.restoreStorage());
  await page.click(".toast-action-btn");
  await page.waitForSelector("#savedBadge.badge-ok");
}

async function run() {
  const browser = await chromium.launch({ headless: true });
  async function entry(name, url, init) {
    console.log("Checking", name, url || "API");
    const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
    const page = await context.newPage();
    if (init) await init(page);
    await login(page, name, url);
    return page;
  }
  try {
    await require("./durability.cjs")({ entry, base, gate, submit, readState, delayFirstRequest });
    await verifyDraft(await entry("Draft"));
    await verifyDraft(await entry("Preview", base + "/preview/"));
    await retryTest(await entry("Blocked"), false);
    await retryTest(await entry("Dropped"), true);
    await retryTest(await entry("Truncated"), true, true);
    await confirmDuringAutosave(await entry("LateEdit"));
    await navigateDuringSave(await entry("Navigation"));
    await verifyPreview(await entry("ReviewPreview", base + "/preview/"));
    await verifyConflict(await entry("Concurrent"));
    await verifyTie(await entry("Tie"));
    const offline = await entry("Offline");
    await offline.evaluate(() => {
      Storage.prototype.setItem = () => { throw new DOMException("Quota", "QuotaExceededError"); };
    });
    await offline.route(api, (route) => route.abort());
    await gate(offline);
    await offline.waitForSelector("#recoveryPanel:visible");
    assert.match(
      await offline.textContent("#recoveryMessage"),
      /Storage unavailable|Download your latest changes/i
    );
    const broken = await entry("Missing", base, (page) =>
      page.route("**/api/campaigns/*/images/*", (route) => route.fulfill({ status: 404 })));
    await broken.waitForSelector("#retryPhoto:visible");
    await gate(broken);
    assert(await broken.isDisabled("#saveNextBtn"));
    await broken.keyboard.press("Control+Enter");
    assert.deepEqual((await readState(broken)).annotations, {});
    await broken.unroute("**/api/campaigns/*/images/*");
    await broken.click("#retryPhoto");
    await submit(broken);
    const queue = await entry("Filter");
    await queue.selectOption("#statusFilter", "todo");
    for (const remaining of [2, 1, 0]) {
      await gate(queue);
      await queue.click("#saveStayBtn");
      await queue.waitForFunction((n) => document.querySelector("#positionLabel").textContent.includes(
        n ? `/ ${n}` : "0 in filter"), remaining);
    }
    assert(await queue.isDisabled("#saveStayBtn"));
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
