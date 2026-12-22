"use strict";
// Invoked by run_reader.py (optional). Only stdout is used for the command pipe.
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const readline = require("node:readline");
const {pathToFileURL} = require("node:url");
const url = process.argv[2];
const input = readline.createInterface({input:process.stdin});
function step(name) {
  return new Promise(resolve => {
    input.once("line", line => resolve(JSON.parse(line)));
    process.stdout.write(name+"\n");
  });
}

async function main() {
  const browser = await chromium.launch({headless:true,
    executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined});
  const ctx = await browser.newContext({viewport:{width:1327,height:726}, locale:"zh-CN",
    timezoneId:"Asia/Shanghai", serviceWorkers:"block"});
  const errors = [], probes = [], posts = [];
  await ctx.route("**/*", async route => {
    const req = route.request(), dest = new URL(req.url());
    if (dest.origin !== url) {
      errors.push(dest.origin);
      return route.abort();
    }
    if (dest.pathname === "/api/investment/context") probes.push(dest.searchParams.get("report_id"));
    if (dest.pathname === "/api/investment") posts.push(req.postDataJSON().report_id);
    return route.continue();
  });
  const page = await ctx.newPage(), other = await ctx.newPage();
  for (const p of [page,other]) {
    p.on("pageerror", e => errors.push(e.message));
    p.setDefaultTimeout(6500);
  }
  const article = '.feed-open[data-event="fixture-expansion"]';
  const open = () => page.locator(article).click();
  const close = () => page.locator('#detail button[data-action=close]').click();
  const card = page.locator('[data-style="buffett"]');
  const button = page.locator(".reader-sync button");
  const show = s => page.locator(s).first().waitFor({state:"visible"});
  const notice = re => page.locator(".reader-sync").filter({hasText:re}).waitFor({state:"visible"});
  const update = async () => {
    // Simulate a browser becoming visible without overriding page state.
    const response = page.waitForResponse(r => r.url() === url + "/api/current");
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await response;
  };
  const reported = async (id, p=page) => {
    await p.locator('a[href="/api/export?id='+id+'"]').waitFor({state:"attached"});
    await p.locator('.calendar-cell:not(:disabled)').first().waitFor({state:'attached'});
  };
  try {
    await page.goto(url,{waitUntil:"networkidle"});
    await other.goto(url,{waitUntil:"networkidle"});
    await reported("synthetic-current");
    // Leave an automatic job in progress while the user opens this article.
    await step("arm");
    const started = page.waitForResponse(r => r.url() === url+"/api/refresh");
    await update();
    assert.equal((await (await started).json()).status, "running");
    await open();
    await card.waitFor();
    await step("release");
    await notice(/本条内容未变/);
    assert.equal(await card.isEnabled(), true);
    assert.equal(posts.length,0);
    assert.equal(probes.at(-1),"revision-1");
    await card.click();
    await show(".research-result");
    assert.deepEqual(posts,["revision-1"]);
    console.error("PASS automatic completion keeps the article and binds untouched cards to the new cutoff");

    // A second tab refreshes the real SQLite report during a pending decision.
    await page.locator("[data-decision] + button").click();
    await page.getByRole("option",{name:"暂缓判断"}).click();
    await other.locator('[data-action="refresh-data"]').first().click();
    await reported("revision-2", other);
    await update();
    await notice(/保留当前/);
    assert.equal(await page.locator("[data-decision]").inputValue(), "paused");
    assert.ok(await page.locator("[data-renew]").isDisabled());
    assert.ok(await page.locator('[data-style="lynch"]').isDisabled());
    await page.locator("[data-save-review]").click();
    await show("[data-goto-reviews]");
    const saved = await step("inspect");
    assert.equal(saved.saved,1);
    assert.equal(saved.runs,1);
    const review = await (await ctx.request.get(url + "/api/investment/reviews")).json();
    assert.equal(review.items[0].report_id, "revision-1");
    assert.equal(review.items[0].status,"paused");
    await close();
    await reported("revision-2");
    assert.equal(await page.locator("#pending-report").count(),0);
    console.error("PASS cross-tab refresh preserves the decision, saves under the original report and advances on close");

    // Let a stale GET fail before the page is notified. Reopen by event id, not ordinal.
    await page.waitForLoadState("networkidle");
    await step("changed");
    await open();
    await notice(/已对齐/);
    await card.waitFor();
    assert.match(await page.locator("#detail-title").innerText(),/更新建厂计划/);
    assert.equal(probes.at(-1),"revision-3");
    assert.equal(posts.length,1);
    console.error("PASS stale context GET follows the same id without replaying a model request");

    // A known revision locks old buttons until explicitly reopened.
    await step("same");
    await update();
    await button.waitFor();
    assert.ok(await card.isDisabled());
    assert.match(await page.locator("#detail-title").innerText(),/更新建厂计划/);
    await button.click();
    await card.waitFor();
    assert.match(await page.locator("#detail-title").innerText(),/柏林/);
    assert.equal(probes.at(-1),"revision-4");
    assert.equal(posts.length,1);
    console.error("PASS revisions keep the underlying source until the user chooses the updated article");

    // A server-side change between seeing the card and pressing it must not
    // charge or auto-replay. It still allows opening the matching event.
    await step("same");
    await card.click();
    await show(".research-warning");
    await button.waitFor();
    assert.equal(posts.length,2);
    assert.equal((await step("inspect")).runs,1);
    assert.ok(await card.isDisabled());
    await button.click();
    await card.waitFor();
    assert.equal(probes.at(-1),"revision-5");
    assert.equal(posts.length,2);
    console.error("PASS stale POST is rejected before inference and never auto-retried");

    await step("removed");
    await update();
    await notice(/不在最新列表/);
    assert.ok(await card.isDisabled());
    assert.equal(await button.count(),0);
    assert.match(await page.locator("#detail-title").innerText(),/柏林/);
    await close();
    await reported("revision-6");
    assert.equal(await page.locator(article).count(),0);
    console.error("PASS delisted article stays readable and never jumps to a different event");

    await page.waitForLoadState("networkidle");
    let releaseCalendar;
    const waiting = new Promise(resolve=>{releaseCalendar=resolve;});
    await page.route("**/api/calendar?*", async route=>{await waiting; await route.continue();},{times:1});
    const firstLookup=page.waitForRequest(r=>r.url().includes("/api/calendar?"));
    await page.locator('[data-section="calendar"]').click();
    await firstLookup;
    try {
      assert.ok(await page.locator('[data-calendar-day="2026-09-09"]').isDisabled());
      assert.match(await page.locator("#day-events").innerText(), /正在读取/);
    } finally {releaseCalendar();}
    await page.locator('[data-calendar-day="2026-09-09"]').click();
    console.error("PASS delayed calendar loads show a busy state before day selection");
    await step("same");
    await update();
    await reported("revision-7");
    await page.locator('[data-section="feed"]').click();
    assert.equal(await page.locator('[data-calendar-day="2026-09-09"]').getAttribute("aria-pressed"),"true");
    await open();
    await card.waitFor();
    await close();
    await page.locator('.nav[data-view="history"]').click();
    await page.locator('.historyrow [data-report="synthetic-current"]').click();
    await reported("synthetic-current");
    await step("same");
    await page.evaluate(() => window.dispatchEvent(new Event("online")));
    await open();
    assert.equal(await page.locator(".method-grid").count(),0);
    assert.match(await page.locator(".reader-note").innerText(),/当时的资料/);
    await close();
    await page.getByRole("button",{name:"回到最新内容"}).first().click();
    await reported("revision-8");
    await open();
    await card.waitFor();
    assert.deepEqual(posts,["revision-1","revision-4"]);
    console.error("PASS selected day survives, history stays pinned and live cards return on switching back");

    // Reading /state outside initial load can also be the first time this tab
    // learns about a running job. No timer was created by a local Start click.
    await close();
    await page.waitForLoadState("networkidle");
    await page.locator('.nav[data-view="settings"]').click();
    await step("arm");
    const running = other.waitForResponse(r => r.url() === url + "/api/refresh");
    await other.locator('[data-action="refresh-data"]').first().click();
    assert.equal((await (await running).json()).status, "running");
    const settings = page.waitForResponse(r => r.url() === url + "/api/state");
    await page.locator('[data-action="save-settings"]').click();
    assert.equal((await (await settings).json()).job.status, "running");
    await page.locator("#toast").filter({hasText:"设置已保存"}).waitFor();
    await page.locator('.nav[data-view="report"]').click();
    await step("release");
    await reported("revision-9", other);
    await reported("revision-9");
    assert.ok(await page.locator('[data-action="refresh-data"]').isEnabled());
    assert.deepEqual(posts,["revision-1","revision-4"]);
    console.error("PASS a job discovered while saving settings in another tab cannot leave the list stuck");

    // A snapshot is still a snapshot if it happened to be current at click time.
    await page.locator('.nav[data-view="history"]').click();
    await page.locator('.historyrow [data-report="revision-9"]').click();
    await reported("revision-9");
    const live = page.getByRole("button",{name:"回到最新内容"}).first();
    assert.ok(await live.isVisible());
    await step("same");
    await page.evaluate(() => window.dispatchEvent(new Event("online")));
    await page.waitForLoadState("networkidle");
    await reported("revision-9");
    await live.click();
    await reported("revision-10");
    await open();
    await card.waitFor();
    assert.deepEqual(posts,["revision-1","revision-4"]);
    console.error("PASS explicitly opening the latest snapshot pins it until the user returns to live mode");

    // The user can switch to their review notes during a foreground check.
    await close();
    await page.waitForLoadState("networkidle");
    await step("arm");
    const background = page.waitForResponse(r => r.url() === url + "/api/refresh");
    await page.evaluate(() => window.dispatchEvent(new Event("online")));
    assert.equal((await (await background).json()).status, "running");
    await page.locator('.nav[data-view="history"]').click();
    const replay = page.locator('[data-action="replay"]');
    assert.ok(await replay.isDisabled());
    await page.locator(".review-item summary").first().click();
    const note = page.locator(".review-log textarea").first();
    await note.fill("待核对留存订单。");
    await page.locator(".replay-opening summary").click();
    const cutoff = page.locator("#replay-cutoff");
    await cutoff.fill("2026-09-09T12:30");
    await step("release");
    await page.locator('.historyrow [data-report="revision-11"]').waitFor();
    assert.ok(await replay.isEnabled());
    assert.equal(await note.inputValue(), "待核对留存订单。");
    assert.equal(await cutoff.inputValue(), "2026-09-09T12:30");
    assert.ok(await note.isVisible());
    console.error("PASS refresh completion updates the snapshot list and unlocks replay without erasing drafts");

    const baseline = await step("period");
    await page.locator('.nav[data-view="report"]').click();
    await reported("revision-11");
    await page.locator('[data-period="month"]').click();
    await show("[data-brief-run]:enabled");
    const month = page.locator(".date-chooser input");
    assert.equal(await month.inputValue(),"2026-09");
    await page.locator('[data-shift="-1"]').click();
    await show("[data-brief-run]:disabled");
    assert.equal(await month.inputValue(),"2026-08");
    await page.locator('[data-shift="1"]').click();
    await show("[data-brief-run]:enabled");
    await page.locator("[data-brief-source]").click();
    assert.equal(await page.locator("#period-detail .brief-sources li").count(),2);
    assert.equal(await page.locator("#period-detail [data-style]").count(),6);
    await page.locator("[data-brief-close]").click();
    await page.locator(".brief-choice .select-trigger").click();
    await page.getByRole("option").filter({hasText:"Buffett"}).first().click();
    assert.equal(await page.locator("[data-brief-style]").inputValue(),"buffett");
    assert.equal((await step("inspect")).runs,baseline.runs);
    await page.locator("[data-brief-run]").click();
    await show("#period-detail .research-result");
    assert.equal(await page.locator('#period-detail [data-style="buffett"]').getAttribute("aria-pressed"),"true");
    assert.equal((await step("inspect")).runs,baseline.runs+1);
    await page.locator("#period-detail [data-decision] + button").click();
    await page.getByRole("option",{name:"暂缓判断"}).click();
    await step("same");
    await update();
    await show("#period-detail .reader-sync:not([hidden])");
    assert.equal(await page.locator("#period-detail [data-decision]").inputValue(),"paused");
    assert.ok(await page.locator("#period-detail [data-renew]").isDisabled());
    await page.locator("#period-detail [data-save-review]").click();
    await show("#period-detail [data-goto-reviews]");
    const periodSaved = await step("inspect");
    assert.equal(periodSaved.saved,baseline.saved+1);
    assert.equal(periodSaved.runs,baseline.runs+1);
    await page.locator("[data-brief-close]").click();
    await reported("revision-12");
    const savedItems=await (await ctx.request.get(url+"/api/investment/reviews")).json();
    const entry=savedItems.items.find(i=>i.period?.period==="month");
    assert.equal(entry.report_id,"revision-11");
    assert.equal(entry.period.start,"2026-09-01");
    await page.locator('.nav[data-view="history"]').click();
    await page.locator(".review-item summary").filter({hasText:"月度组合"}).click();
    await show(".review-item[open] .research-letter");
    console.error("PASS monthly selection, one explicit model call, cross-tab refresh, save and read original review");

    const manual = await browser.newPage({viewport:{width:1280,height:720}, locale:"zh-CN"});
    manual.setDefaultTimeout(5000);
    manual.on("pageerror", e => errors.push(e.message));
    manual.on("request", req => { if (!req.url().startsWith("file:")) errors.push(req.url()); });
    await manual.goto(pathToFileURL("web/guide.html").href + "#ranking");
    await manual.locator(".guide-example").waitFor();
    for (const scenario of ["held", "later", "conflict", "watch"]) {
      await manual.locator("[data-case="+scenario+"]").click();
      assert.equal(await manual.locator(".guide-example tbody tr").count(),4);
    }
    await manual.locator("[data-guide-page=refresh]").click();
    assert.ok(manual.url().endsWith("#refresh"));
    await manual.reload();
    await manual.locator('[data-guide-panel="refresh"]').waitFor();
    await manual.locator("[data-guide-page=start]").click();
    await manual.locator(".guide-steps").waitFor();
    for(const [due,label,value] of [["1200","净回笼","240"],["960","净投放","0"],["800","净投放","160"]]){
      await manual.locator('[data-due="'+due+'"]').click();
      assert.equal(await manual.locator("[data-net-value]").innerText(),value);
      assert.equal(await manual.locator("[data-net-name]").innerText(),label);
    }
    await manual.locator("[data-guide-find]").fill("复权口径");
    await manual.locator(".guide-hit").first().click();
    assert.ok(manual.url().endsWith("#research"));
    assert.deepEqual(errors,[]);
    console.error("PASS standalone handbook opens from disk and all four scenarios work without HTTP");
  } finally {
    await browser.close();
  }
}
main().catch(e => { console.error(e); process.exitCode = 1; }).finally(() => input.close());
