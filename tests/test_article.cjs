"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const Article = require("../web/article.js");

test("source tables never interpolate executable provider markup or unconstrained attributes", () => {
  global.esc = value => String(value).replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  try {
    const html = Article.render({origin:"<bad>",verified:true,parts:[
      {kind:"text",text:"<svg onload=evil>"},
      {kind:"table",caption:"<img>",headings:1,rows:[
        [{text:"期限",colspan:2},{text:"利率"}],
        [{text:"<script>",rowspan:'2" onload=hack'},{text:"1.24%"}]]}]}, "正文");
    assert.match(html,/已核对源本/);
    assert.match(html,/colspan="2"/);
    assert.doesNotMatch(html,/<bad>|<svg|<img|<script|onload=hack/);
    assert.match(html,/对照文本/);
  } finally {delete global.esc;}
});
