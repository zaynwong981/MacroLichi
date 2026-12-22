"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const Reader = require("../web/reader.js");
const Guide = require("../web/guide.js");

const snapshot = {id:"one", profile_version:"original", mode:"按组合重排"};
const article = {id:"a", version:1, kind:"news", title:"示例", quote:"原文", matches:[{id:"a"}]};

test("only the same evidence and saved portfolio may follow an updated cutoff", () => {
  const next = {...snapshot, id:"two"};
  assert.equal(Reader.unchanged(snapshot, next, article, {...article, ranking:{total:46}}), true);
  assert.equal(Reader.unchanged(snapshot, {...next, profile_version:"other"}, article, article), false);
  assert.equal(Reader.unchanged(snapshot, next, article, null), false);
  for (const change of [{id:"other"}, {quote:"原文有修订"}, {version:2}, {kind:"housing"}, {matches:[]},
    {factors:["中国利率"]}, {conflicting_sources:[{}]}, {actual:0}, {lpr_check:{value:1}},
    {quote_clean:"不同原文"}, {repo_changes:[{}]}, {fact_status:"修订"}, {market_responses:[{}]},
    {reference:"当月"}, {basis:"同比"}, {forecast:3}]) {
    assert.equal(Reader.unchanged(snapshot, next, article, {...article,...change}), false);
  }
});

test("default additional material remains in a single menu with unavailable states explained", () => {
  const plain = Reader.menu(article);
  assert.match(plain,/label="更多资料"/);
  assert.match(plain,/原有解读与行情/);
  assert.match(plain,/历史版本（0）/);
  assert.doesNotMatch(plain,/推荐分解|<details>/);
  assert.match(Reader.menu({...article, ranking:{parts:{}}}),/推荐分解/);
  assert.match(Reader.reason(article, snapshot, {report:snapshot}, true),/当时的资料/);
  assert.match(Reader.reason({...article, status:"conflict"}, snapshot, {}), /分歧/);
  assert.match(Reader.reason({...article, kind:"housing"}, snapshot, {}), /房价/);
  assert.match(Reader.reason(article, snapshot, {demo_mode:true}), /离线演示/);
});

test("actual scores use the recorded totals, explain clipping and escape report fields", () => {
  global.UI = {icon:() => ""};
  try {
    const info = {events:[{},article], cutoff:"2026-12-01T12:00:00+08:00"};
    const row = {...article, released_at:"2026-12-01T11:30:00+08:00",
      ranking:{why:"<script>unsafe</script>", version:"<svg>", story:"新闻", source:"合成",
        parts:{relation:32,importance:19,source:13,timing:14,preference:0}, base_score:78,
        diversity_penalty:11, total:67, repeat_costs:{subject:11}}};
    const html = Guide.score(row, info);
    assert.match(html, /第 2 条/);
    assert.match(html, /发布至截止 30 分钟/);
    assert.match(html, /同一主体扣 11 分/);
    assert.match(html, /67 分/);
    assert.doesNotMatch(html, /<script>|<svg>/);
    assert.match(Guide.score({...row, status:"conflict"}, info), /冲突.*均为 0/);
    row.ranking.repeat_costs = {subject:32,category:14,product:16,title:35};
    row.ranking.diversity_penalty = 78;
    row.ranking.total = 0;
    assert.match(Guide.score(row, info), /扣分超过基础分/);
    delete row.ranking.base_score;
    assert.match(Guide.score(row, info), /没有保存完整扣分/);
  } finally { delete global.UI; }
});

test("handbook events and values are formatted for reading and escaped", () => {
  const table = Guide.table({id:"held", rows:[
    {title:"<img>", parts:[32,19,13,14,0], conflict:false, base:78, penalty:11, final:67}]});
  assert.match(table,/−11/);
  assert.match(table,/&lt;img&gt;/);
  assert.match(table,/74.18/);
  assert.doesNotMatch(table,/<img>/);
});
