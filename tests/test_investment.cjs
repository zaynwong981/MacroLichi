"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const Investment = require("../web/investment.js");
const skills = require("../resources/investor_skills.json");

test("all twelve bylines show Chinese before English and describe different methods", () => {
  global.esc = String;
  try {
    assert.equal(skills.length, 12);
    assert.equal(skills.filter(s => s.market === "A").length, 6);
    assert.equal(new Set(skills.map(s => s.focus)).size, 12);
    for (const style of skills) {
      const name = Investment.byline(style);
      assert.ok(name.includes(style.name) && name.indexOf(style.name) < name.indexOf(style.english));
      assert.match(name, /lang="en"/);
      const affiliation = Investment.affiliation(style);
      assert.ok(affiliation.includes(style.institution) && affiliation.includes(style.role));
      assert.doesNotMatch(style.method + style.focus, /[？?]/);
    }
    assert.equal(Investment.affiliation({name:"旧记录"}), "");
    assert.match(Investment.affiliation(skills.find(s => s.id === "livermore")), /独立交易员/);
    assert.doesNotMatch(Investment.byline({name: "历史方法"}), /undefined/);
  } finally { delete global.esc; }
});

test("reading cues use this asset literally and do not mutate the next reading", () => {
  const distinct = new Set();
  for (const style of skills) {
    const first = Investment.prompts(style, {name:"Meta"});
    assert.equal(first.length, 3);
    assert.ok(first[0].includes("Meta"));
    distinct.add(first[0]);
    const next = Investment.prompts(style, {name:"公司 $&"});
    assert.ok(next[0].includes("公司 $&") && !next[0].includes("Meta"));
    assert.doesNotMatch(next.join(""), /\{name\}|已联网|已查到|本人在线/);
  }
  assert.equal(distinct.size, 12);
});

test("a v0.9.0 review gains a bilingual byline without rewriting the saved opinion", async () => {
  const item = {
    style:"buffett", method:{id:"buffett",name:"巴菲特",method:"资本回报",limit:"当时的局限",url:""},
    target:{name:"示例企业",role:"仅关注"}, answer:{judgment:"旧的研究判断", evidence:["E"]},
    run:{}, local:[], notes:[], stats:{partial:[]}, status:"open", saved_at:"2026-09-09", revision:0
  };
  const snapshot = JSON.stringify(item);
  const root = {isConnected:true};
  global.esc = v => String(v ?? "");
  global.date = String;
  global.api = async () => ({items:[item], styles:skills, total:1, pages:1});
  global.UI = {enhanceSelects(node) {node.enhanced = true;}};
  try {
    await Investment.history(root);
    assert.equal(root.enhanced, true);
    assert.match(root.innerHTML, /巴菲特.*Warren Buffett/);
    assert.match(root.innerHTML, /资本回报/);
    assert.match(root.innerHTML, /当时的局限/);
    assert.match(root.innerHTML, /旧的研究判断/);
    assert.equal(JSON.stringify(item), snapshot);
  } finally {
    for (const key of ["esc","date","api","UI"]) delete global[key];
  }
});

test("only live, eligible event details show methods", () => {
  const report = {id: "r", mode: "观察框架"};
  const app = {report};
  assert.equal(Investment.available({kind: "calendar"}, report, app), true);
  assert.equal(Investment.available({kind: "calendar"}, report, app, true), false);
  for (const event of [
    {kind: "housing"}, {example: true}, {display_excluded: true},
    {status: "conflict"}, {conflicting_sources: [{}]}
  ]) assert.equal(Investment.available(event, report, app), false);
  assert.equal(Investment.available({}, report, {...app, demo_mode: "offline"}), false);
  assert.equal(Investment.available({}, {...report, id: "older"}, app), false);
  assert.equal(Investment.available({}, {...report, mode: "历史回放"}, app), false);
});

test("in-flight reads do not cross event, asset, provider, style or search boundaries", () => {
  const base = {report_id: "report", event_id: "e", asset_id: "a", provider: "openai", web: false, style: "marks"};
  const key = Investment.workKey(base);
  for (const k of Object.keys(base)) {
    assert.notEqual(Investment.workKey({...base, [k]: k === "web" ? true : "different"}), key);
  }
  assert.equal(Investment.workKey({...base, renew: "ticket"}), key);
  assert.notEqual(Investment.workKey({...base, report_id: "a/b", event_id:"c"}),
                  Investment.workKey({...base, report_id: "a", event_id:"b/c"}));
});

test("expanding the source keeps the full text and escapes both parts", () => {
  global.esc = value => String(value).replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  try {
    const body = "<a>" + "资料".repeat(110) + "<script>alert(1)</script>";
    const compact = Investment.quote(body, true);
    assert.match(compact, /aria-expanded="false"/);
    assert.match(compact, /&lt;a&gt;/);
    assert.match(compact, /&lt;script&gt;alert/);
    assert.doesNotMatch(compact, /<script>/);
    assert.doesNotMatch(Investment.quote(body, false), /展开原文/);
    assert.doesNotMatch(Investment.quote("短标题", true), /展开原文/);
  } finally { delete global.esc; }
});

test("public filing links stay on approved sites and send no portfolio identifiers", () => {
  global.esc = String;
  global.link = (url, label) => `<a href="${url}">${label}</a>`;
  try {
    for (const [market,id,host] of [["US","TSLA","www.sec.gov"],["HK","00700.HK","www1.hkexnews.hk"],
                                    ["A","600036.SH","www.cninfo.com.cn"]]) {
      const html = Investment.filingLink({style:"buffett",target:{market,id}});
      const href = new URL(html.match(/href="([^"]+)"/)[1]);
      assert.equal(href.hostname,host);
      assert.equal(href.protocol,"https:");
      assert.ok(!href.href.includes(id.split(".")[0]));
      assert.ok(html.includes(id.split(".")[0]));
    }
    assert.equal(Investment.filingLink({style:"soros",target:{id:""}}), "");
    assert.match(Investment.filingLink({style:"dalio",target:{market:"A",id:"600036.SH"},
      answer:{action:"查阅该行财报"}}), /巨潮资讯/);
    assert.equal(Investment.filingLink({style:"livermore",target:{market:"US",id:"TSLA"}}), "");
  } finally { delete global.esc; delete global.link; }
});
