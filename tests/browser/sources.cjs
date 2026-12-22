"use strict";
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const url = process.argv[2];
async function main() {
  const browser = await chromium.launch({headless:true, args:["--disable-gpu"], executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH});
  try {
    const ctx = await browser.newContext({locale:"zh-CN",timezoneId:"Asia/Shanghai",serviceWorkers:"block",reducedMotion:"reduce"});
    const errors=[];
    await ctx.route("**/*", r => {
      const req=r.request(), u=new URL(req.url());
      if (u.origin!==url || (req.method()!=="GET" && !["/api/sources","/api/refresh"].includes(u.pathname))) {
        errors.push(u.pathname);
        return r.abort();
      }
      return r.continue();
    });
    const page=await ctx.newPage();
    page.setDefaultTimeout(6500);
    page.on("pageerror", e=>errors.push(e.message));
    page.on("response", r=>{if(r.status()>=400) errors.push([r.status(),new URL(r.url()).pathname]);});
    const find=s=>page.locator(s).first(), click=s=>find(s).click();
    const ready=async s=>find(s).waitFor({state:"visible"});
    const shot=async name=>{
      if (process.env.ML_SOURCE_SHOTS) {
        await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
        await page.screenshot({path:process.env.ML_SOURCE_SHOTS+"/"+name+".png"});
      }
    };
    const fit=async label=>{
      assert.equal(await page.locator(".topbar").count(),1);
      const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-window.innerWidth);
      assert.ok(overflow<=1,label+" overflow "+overflow);
    };
    const save=async()=>{
      await click("[data-action=save-sources]:enabled");
      await ready("#source-cancel:disabled");
      assert.equal(await page.locator("[data-action=save-sources]:enabled").count(),0);
    };
    await page.goto(url);
    await click(".nav[data-view=settings]");
    await click(".section-nav [data-view=sources]");
    await ready("#source-settings");
    assert.equal(await page.locator("[data-source-key]").count(),30);
    assert.equal(await page.locator("[data-source-key]:checked").count(),22);
    assert.ok(await find('[aria-label="SEC 公司披露"]').isDisabled());
    for(const width of [1440,1280,1024]){
      await page.setViewportSize({width,height:850});
      await fit("settings "+width);
      await shot("sources-"+width);
    }
    const us=page.locator(".source-group").filter({hasText:"美国官方来源"});
    await us.locator("[data-group-switch]").click();
    assert.equal(await us.locator("input:checked").count(),7);
    await click("#source-cancel");
    assert.equal(await us.locator("input:checked").count(),0);
    await click("[data-bulk=off]");
    await click('[aria-label="美联储公告"]');
    await click('[aria-label="BLS 统计数据"]');
    await save();
    await page.reload();
    await ready("#source-settings");
    assert.equal(await page.locator("[data-source-key]:checked").count(),2);
    await click('[aria-label="美联储公告"]');
    await click(".nav[data-view=settings]");
    await click(".section-nav [data-view=sources]");
    assert.equal(await page.locator("[data-source-key]:checked").count(),1);
    await click("#source-cancel");
    await click("[data-bulk=off]");
    await save();
    await page.reload();
    await ready("#source-settings");
    assert.equal(await page.locator("[data-source-key]:checked").count(),0);
    await click(".nav[data-view=report]");
    await click("[data-action=refresh-data]");
    await ready("[data-action=refresh-data]:enabled");
    await click("[data-section=official]");
    await ready(".tv-link");
    assert.equal(await page.locator(".official-metric").count(),3);
    assert.match(await find(".official-metric").innerText(),/已存值/);
    assert.match(await find(".official-entry").innerText(),/已存/);
    await click(".official-metric summary");
    await ready(".official-metric details[open] p");
    for(const width of [1440,1280,1024]){
      await page.setViewportSize({width,height:850});
      await find(".tv-link").evaluate(el=>el.scrollIntoView({block:"start"}));
      await fit("official "+width);
      await shot("official-"+width);
    }
    await click('[data-channel-start=broadcast]');
    await ready('#channel-rows [data-article]');
    await fit("catalog");
    assert.equal(await find("#channel-key").inputValue(),"broadcast");
    assert.equal(await find("#channel-day").inputValue(),"2026-09-08");
    await find("#channel-query").fill("贷款合同");
    await click("#channel-filters [type=submit]");
    await click("#channel-rows [data-article]");
    await ready("h2#catalog-detail-title");
    assert.match(await find("#catalog-detail-title").innerText(),/报价利率/);
    const text=await find("dialog[open]").innerText();
    assert.match(text,/合成样本/);
    assert.doesNotMatch(text,/责任编辑|央视网消息|查看清洗前|00:00:00/);
    assert.equal(await page.locator("#compare-source").count(),0);
    await shot("broadcast-detail");
    await click("#catalog-close");
    await click(".nav[data-view=report]");
    await click('.feed-row .feed-title[data-event^="tv-story-"]');
    await ready("#detail-title");
    assert.match(await find("#detail").innerText(),/播出日/);
    assert.doesNotMatch(await find("#detail").innerText(),/央视网消息|责任编辑/);
    await click('#detail [data-action=close]');
    assert.deepEqual(errors,[]);
    console.log("PASS source settings, persistence, local-only refresh, official metrics, cleaned broadcast and 3 desktop widths");
  } finally { await browser.close(); }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
