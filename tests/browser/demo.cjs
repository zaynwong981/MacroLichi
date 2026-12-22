"use strict";
// Run with python tests/browser/run_demo.py, never against a personal database.
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const url=process.argv[2];

async function main() {
  const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||undefined});
  const ctx=await browser.newContext({locale:"zh-CN",timezoneId:"Asia/Shanghai",serviceWorkers:"block",reducedMotion:"reduce"});
  const errors=[];
  await ctx.route("**/*",route=>{
    const req=route.request(), u=new URL(req.url());
    if(u.origin!==url||(req.method()!=="GET"&&!["/api/profile","/api/housing/profile","/api/settings"].includes(u.pathname))) {
      errors.push(u.pathname);
      return route.abort();
    }
    return route.continue();
  });
  try {
    const page=await ctx.newPage();
    page.setDefaultTimeout(7000);
    page.on("pageerror",e=>errors.push(e.message));
    page.on("response",r=>{if(r.status()>=400)errors.push([r.status(),new URL(r.url()).pathname]);});
    const at=s=>page.locator(s).first();
    const click=s=>at(s).click();
    const ready=s=>at(s).waitFor({state:"visible"});
    const pick=async(sel,item)=>{
      await click(sel+" + .select-trigger");
      await page.getByRole("option").filter({hasText:item}).first().click();
    };
    const nav=name=>click(".nav[data-view="+name+"]");
    const panel=name=>click("[data-section="+name+"]");
    const period=name=>click("[data-period="+name+"]");
    const fit=async name=>{
      const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
      assert.ok(overflow<=1,name+" overflows by "+overflow+"px at "+page.viewportSize().width);
    };
    const detail=async id=>{
      const s='#day-events [data-event="'+id+'"]';
      if(!await at(s).isVisible())await click("[data-action=toggle-diary]");
      await click(s);
      await ready("#detail .method-grid");
    };
    const localCount=async target=>page.locator(target+" [data-style]").evaluateAll(cards=>
      cards.filter(el=>["li","deng","duan","feng","qiu","zhang"].includes(el.dataset.style)).length);
    const state=async()=> (await ctx.request.get(url+"/api/state")).json();
    assert.ok((await state()).demo_mode);
    await page.goto(url,{waitUntil:"networkidle"});
    for(const width of [1440,1280,1024]) {
      await page.setViewportSize({width,height:870});
      await nav("report");
      await ready("[data-brief-run]:enabled");
      await fit("market");
      await panel("calendar");
      await ready(".calendar-cell:enabled");
      await fit("calendar");
      await panel("portfolio");
      await fit("assets overview");
      await nav("assets");
      await fit("assets");
      await click(".section-nav [data-view=housing]");
      await ready("[data-housing-point]");
      await fit("housing");
      await nav("history");
      await ready("#investment-reviews h2");
      await fit("reviews");
      await nav("settings");
      await fit("settings");
      await click(".section-nav [data-view=sources]");
      await ready(".source-group");
      assert.equal(await page.locator("[data-source-key]:disabled").count(),30);
      assert.equal(await page.locator("[data-action=save-sources]").count(),0);
      await fit("offline source preview");
      await click(".section-nav [data-view=catalog]");
      await ready("#catalog-records table");
      await fit("catalog");
      assert.ok((await at("#catalog-summary").innerText()).includes("17"));
      console.log("PASS desktop width",width);
    }
    await page.setViewportSize({width:1366,height:820});
    await nav("report");
    await ready("[data-brief-run]:enabled");
    await click("#sidebar-toggle");
    await fit("collapsed navigation");
    await click("#sidebar-toggle");
    const input=at(".date-chooser input");
    for(const [key,previous,current] of [["day","2026-09-08","2026-09-09"],["month","2026-08","2026-09"],["year","2025","2026"]]) {
      await period(key);
      await ready("[data-brief-run]:enabled");
      await input.fill(previous);
      if(key==="year")await input.press("Tab");
      // August has a July housing release published in August plus an FX event.
      await ready(key==="month" ? "[data-brief-run]:enabled" : "[data-brief-run]:disabled");
      assert.equal(await input.inputValue(),previous);
      await click("[data-brief-source]");
      assert.equal(await page.locator("#period-detail [data-style]:enabled").count(),key==="month"?6:0);
      if(key==="month")assert.match(await at("#period-title").innerText(),/2026-08/);
      await click("[data-brief-close]");
      await click('[data-shift="1"]');
      await ready("[data-brief-run]:enabled");
      assert.equal(await input.inputValue(),current);
      assert.ok(await at('[data-shift="1"]').isDisabled());
      await click("[data-brief-run]");
      await ready("#period-detail .research-letter");
      assert.equal(await page.locator("#period-detail [data-style]").count(),6);
      assert.equal(await page.locator("#period-detail [data-save-review]").count(),0);
      await click("[data-brief-close]");
    }
    console.log("PASS direct date entry, historical periods, coverage limits and six local previews");
    await panel("calendar");
    await click('[data-calendar-day="2026-09-09"]');
    await detail("synthetic-repo");
    await ready("#detail .article-scroll table");
    assert.equal(await localCount("#detail"),6);
    assert.match(await at("#detail .article-scroll").innerText(),/980亿元[\s\S]+960亿元/);
    await pick("#detail [data-asset]","招商银行");
    assert.equal(await localCount("#detail"),3);
    await click("#detail [data-style=dalio]");
    await ready("#detail .research-letter");
    await pick("#detail [data-asset]","事件本身");
    assert.equal(await localCount("#detail"),6);
    assert.equal(await page.locator("#detail .research-letter").count(),0);
    await page.keyboard.press("Escape");
    await detail("synthetic-index");
    await ready("#detail .article-plot");
    await page.keyboard.press("Escape");
    await click(".report-actions summary");
    const [download]=await Promise.all([page.waitForEvent("download"),click(".report-actions a")]);
    assert.ok(download.suggestedFilename().endsWith(".md"));
    assert.equal(await download.failure(),null);
    console.log("PASS event and security switch, source table, time series and report download");

    await nav("assets");
    await pick("#selection-mode","自定义组合");
    const rows=page.locator("[data-asset-index]");
    for(let i=0;i<await rows.count();i++) {
      const row=rows.nth(i), include=await row.locator("[data-field=id]").inputValue()==="BABA";
      const checkbox=row.locator("[data-select-asset]");
      if(await checkbox.isChecked()!==include)await checkbox.click();
    }
    const save=async()=>{
      await click("[data-action=save-assets]");
      await ready("[data-brief-source]");
      const snapshot=(await state()).report;
      assert.ok(snapshot.cutoff.startsWith("2026-09-09T12:01:00"));
      return snapshot;
    };
    assert.deepEqual((await save()).profile.assets.map(a=>a.id),["BABA"]);
    const roster=async count=>{
      await period("month");
      await ready("[data-brief-run]:enabled");
      await click("[data-brief-source]");
      assert.equal(await localCount("#period-detail"),count);
      await click("[data-brief-close]");
    };
    await roster(3);
    await nav("assets");
    await at("#asset-query").fill("BABA");
    const row=".assetedit:not([hidden]) ";
    await click(row+"[data-edit-asset]");
    await pick(row+"[data-field=business_market]","其他");
    assert.equal((await save()).profile.assets[0].business_market,"other");
    await roster(0);
    await nav("assets");
    await click("[data-action=add-asset]");
    const first='[data-asset-index="0"] ';
    await at(first+"[data-field=id]").fill("EXAMPLE");
    await at(first+"[data-field=name]").fill("合成公司");
    await pick(first+"[data-field=market]","美股");
    await pick(first+"[data-field=business_market]","中国为主");
    const changed=await save();
    assert.equal(changed.profile.assets.find(a=>a.id==="EXAMPLE").business_market,"CN");
    await roster(3);
    console.log("PASS save custom basket, single China listing, override and new US-listed issuer");

    await nav("assets");
    await click(".section-nav [data-view=housing]");
    await ready("[data-housing-point]");
    await at("[data-housing-point]").hover();
    await ready("#housing-chart-tooltip");
    await click("[data-hcities-summary]");
    assert.equal(await page.locator(".housing-city-region").count(),7);
    const city=at('[data-hcity][value="广州"]');
    if(!await city.isChecked())await city.click();
    const [saved]=await Promise.all([page.waitForResponse(r=>r.url()===url+"/api/housing/profile"),click("#housing-save")]);
    assert.equal(saved.status(),200);
    await nav("report");
    await ready("[data-brief-run]:enabled");
    assert.ok((await state()).report.cutoff.startsWith("2026-09-09T12:01:00"));
    console.log("PASS housing chart, seven regions and fixed demo cutoff after city save");
    assert.deepEqual(errors,[]);
  } finally {await browser.close();}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
