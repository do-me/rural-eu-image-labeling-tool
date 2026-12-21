const assert = require("node:assert/strict");
const api = "**/api/annotations";

async function stored(page) {
  return page.evaluate(() => Object.keys(localStorage)
    .filter((key) => key.startsWith("rl_draft:")).map((key) => JSON.parse(localStorage[key])));
}

async function replay(page, gate, readState, fault) {
  await gate(page);
  await page.waitForSelector("#savedBadge.badge-accent");
  const requests = [];
  await page.route(api, async (route) => {
    requests.push(route.request().postDataJSON());
    if (requests.length > 1) return route.continue();
    if (fault === "before") return route.abort();
    const response = await route.fetch();
    const data = await response.json();
    data.saved.client_request_id = "wrong-operation";
    return route.fulfill({ json: data });
  });
  await page.click("#saveStayBtn");
  await page.waitForSelector("#recoveryPanel:visible");
  const [copy] = await stored(page);
  assert.deepEqual(copy.pending[0].payload, requests[0]);
  assert.equal(copy.status, "submitted");
  await page.reload();
  await page.waitForSelector("#savedBadge.badge-ok");
  assert.deepEqual(requests[0], requests[1]);
  assert.deepEqual(await stored(page), []);
  const state = await readState(page);
  assert.equal(state.annotations[copy.image_id].revision, 2);
  assert.deepEqual(state.drafts, {});
}

async function blurAndFlag(page, gate, readState, delayFirstRequest) {
  await gate(page);
  await page.waitForSelector("#savedBadge.badge-accent");
  const release = await delayFirstRequest(page);
  const started = page.waitForRequest(api);
  await page.click("#tab-summary");
  await page.fill("#notesInput", "last field");
  await page.click("#flagUncertain");
  await started;
  const [copy] = await stored(page);
  assert.equal(copy.notes, "last field");
  assert.equal(copy.flagged_uncertain, true);
  const saved = page.waitForResponse((response) =>
    response.url().endsWith("/api/annotations") && response.request().postDataJSON().flagged_uncertain);
  release();
  await saved;
  const state = await readState(page);
  assert.equal(state.drafts[copy.image_id].flagged_uncertain, true);
}

async function stale(page, gate, submit, readState) {
  await gate(page);
  await submit(page);
  const data = await readState(page);
  const result = await page.evaluate(async (state) => {
    const image = Object.keys(state.annotations)[0];
    const response = await fetch("/api/annotations", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.session.session_id, image_id: image,
        base_revision: state.annotations[image].revision, client_request_id: "other-tab",
        stage0_usability: "PG_PORTRAIT_SELFIE" }),
    });
    return response.status;
  }, data);
  assert.equal(result, 200);
  const receipt = page.waitForResponse(api);
  await page.click("#saveNextBtn");
  assert.equal((await receipt).status(), 409);
  await page.waitForSelector("#recoveryPanel:visible");
  await page.click("#tab-summary");
  await page.fill("#notesInput", "after conflict");
  assert.equal((await stored(page))[0].notes, "after conflict");
  await page.reload();
  await page.waitForSelector("#recoveryPanel:visible");
  assert.equal(await page.inputValue("#notesInput"), "after conflict");
}

async function transition(page, endpoint, selector) {
  let release;
  const paused = new Promise((resolve) => { release = resolve; });
  await page.route(endpoint, async (route) => {
    await paused;
    await route.continue();
  });
  const started = page.waitForRequest(endpoint);
  await page.click(selector);
  await started;
  assert.equal(await page.locator("#workspaceView").evaluate((el) => el.inert), true);
  release();
  await page.waitForFunction(() => !document.querySelector("#workspaceView").inert);
}

async function malformedCheckpoint(page, gate) {
  await page.route(api, (route) => route.abort());
  await gate(page);
  await page.waitForSelector("#recoveryPanel:visible");
  const raw = await page.evaluate(() => {
    const key = Object.keys(localStorage).find((k) => k.startsWith("rl_draft:"));
    const value = JSON.stringify({ ...JSON.parse(localStorage.getItem(key)), pending: [{}] });
    localStorage.setItem(key, value);
    return value;
  });
  await page.reload();
  await page.waitForSelector('a[download="recovered-edits.json"]');
  assert.equal(JSON.stringify((await stored(page))[0]), raw);
}

async function corrupt(page) {
  const raw = await page.evaluate(() => {
    const key = "rl_demo_store_v1";
    const text = localStorage.getItem(key).slice(0, -2);
    localStorage.setItem(key, text);
    return text;
  });
  await page.reload();
  await page.waitForSelector("#recoverDemo:visible");
  assert.equal(await page.evaluate(() => localStorage.getItem("rl_demo_store_v1")), raw);
  const download = page.waitForEvent("download");
  await page.click("#recoverDemo a");
  assert.equal((await download).suggestedFilename(), "preview-recovery.json");
}

async function twoDecisions(page, gate, readState) {
  await gate(page);
  await page.waitForSelector("#savedBadge.badge-accent");
  await page.route(api, (route) => route.abort());
  await page.click("#saveStayBtn");
  await page.waitForSelector("#recoveryPanel:visible");
  await gate(page, "PG_PORTRAIT_SELFIE");
  await page.click("#saveStayBtn");
  await page.waitForFunction(() => document.querySelector("#saveStayBtn").disabled === false);
  const [copy] = await stored(page);
  assert.deepEqual(copy.pending.map((op) => op.payload.base_revision), [1, 2]);
  assert(copy.pending.every((op) => op.payload.status === "submitted"));
  await page.unroute(api);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await page.waitForSelector("#savedBadge.badge-ok");
  const answer = (await readState(page)).annotations[copy.image_id];
  assert.equal(answer.revision, 3);
  assert.equal(answer.stage0_usability, "PG_PORTRAIT_SELFIE");
}

async function closeDuringDelivery(page, gate, readState) {
  await gate(page);
  await page.waitForSelector("#savedBadge.badge-accent");
  const sid = (await readState(page)).session.session_id;
  const url = page.url();
  const context = page.context();
  const started = page.waitForRequest(api);
  await page.route(api, () => {});
  await page.click("#saveStayBtn");
  const payload = (await started).postDataJSON();
  await page.close({ runBeforeUnload: false });
  const restored = await context.newPage();
  restored.setDefaultTimeout(9000);
  await restored.addInitScript((id) => sessionStorage.setItem("rl_active_session_id", id), sid);
  const replay = restored.waitForRequest(api);
  await restored.goto(url);
  assert.deepEqual((await replay).postDataJSON(), payload);
  await restored.waitForSelector("#savedBadge.badge-ok");
}

module.exports = async function durability({ entry, base, gate, submit, readState, delayFirstRequest }) {
  await twoDecisions(await entry("TwoDecisions"), gate, readState);
  await closeDuringDelivery(await entry("CloseTab"), gate, readState);
  await replay(await entry("LostBefore"), gate, readState, "before");
  await replay(await entry("WrongReceipt"), gate, readState, "after");
  await blurAndFlag(await entry("BlurFlag"), gate, readState, delayFirstRequest);
  await stale(await entry("Stale"), gate, submit, readState);
  await transition(await entry("Tutorial"), "**/api/tutorial", "#tutorialToggleBtn");
  await transition(await entry("Logout"), "**/api/sessions/logout", "#switchUserBtn");
  const queue = await entry("Release");
  await queue.click("#openSettingsBtn");
  queue.on("dialog", (dialog) => dialog.accept());
  await transition(queue, "**/release-unfinished", "#releaseUnfinishedBtn");
  await malformedCheckpoint(await entry("Malformed"), gate);
  await corrupt(await entry("Corrupt", base + "/preview/"));
};
