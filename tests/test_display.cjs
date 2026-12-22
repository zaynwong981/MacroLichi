const test = require("node:test"),
  assert = require("node:assert/strict");
const D = require("../web/display.js");
test("US release converts across Beijing midnight and ignores machine timezone", () => {
  assert.equal(D.date("2026-09-16T14:00:00-04:00"), "2026/09/17-02:00 (GMT+8)");
  assert.equal(D.dayKey("2026-09-16T18:00:00Z"), "2026-09-17");
  assert.equal(D.date("2026-09-16T16:00:00Z"), "2026/09/17-00:00 (GMT+8)");
});
test("date-only schedules do not invent times", () => {
  assert.equal(D.date("2026-09-16"), "2026/09/16（时刻未确认）");
  assert.equal(D.dayKey("2026-09-16"), "2026-09-16");
  assert.equal(D.date("bad"), "时间待确认");
});
test("month and week grids cross year and leap boundaries", () => {
  assert.equal(D.range("2026-09-11", "week")[0], "2026-09-07");
  assert.equal(D.range("2026-09-11", "month").length, 42);
  assert.deepEqual(D.range("2027-01-01", "week"), [
    "2026-12-28",
    "2026-12-29",
    "2026-12-30",
    "2026-12-31",
    "2027-01-01",
    "2027-01-02",
    "2027-01-03",
  ]);
  assert.equal(D.shiftMonth("2028-01-31", 1), "2028-02-29");
  assert.equal(D.shiftMonth("2026-01-31", 1), "2026-02-28");
});
test("multi-day meetings appear on both dates and no others", () => {
  const e = { start_date: "2026-09-15", date: "2026-09-16" };
  assert.equal(D.onDay(e, "2026-09-15"), true);
  assert.equal(D.onDay(e, "2026-09-16"), true);
  assert.equal(D.onDay(e, "2026-09-17"), false);
  assert.equal(
    D.onDay({ ...e, scheduled_at: "2026-09-16T14:00:00-04:00" }, "2026-09-15"),
    false,
  );
});
test("Chinese dates and terms become readable without altering financial numbers", () => {
  assert.equal(D.normalize("九月十五日上午十时"), "9月15日 10:00");
  assert.equal(D.normalize("定于九月十五至十六日"), "定于9月15–16日");
  assert.equal(D.normalize("下午三点半"), " 15:30");
  assert.equal(D.normalize("居民消费价格指数与工业生产者价格指数"), "CPI与PPI");
  assert.equal(D.normalize("居民消费价格指数（CPI）"), "CPI");
  assert.equal(D.normalize("降息二十五个基点，5%"), "降息二十五个基点，5%");
});

test("ordinary Chinese words are never interpreted as clock times", () => {
  assert.equal(
    D.normalize("统一日历，第一时间，存在一点影响，上一月，下一月"),
    "统一日历，第一时间，存在一点影响，上一月，下一月",
  );
});
test("portfolio errors point to the first correctable field and respect selection modes", () => {
  const a = {market:"A", id:"600036.SH", name:"个股甲"};
  const b = {market:"HK", id:"00700.HK", name:"个股乙"};
  const c = {market:"US", id:"BRK.B", name:"个股丙"};
  const check = (rows,mode="all",ids=[])=>D.portfolioIssue(rows,mode,ids);
  assert.equal(check([a,b,c]),null);
  assert.equal(check([a,b,c],"custom",[c.id]),null);
  assert.ok(check([a,b,c],"custom"));
  assert.ok(check([a],"HK"));
  assert.equal(check([],"general"),null);
  assert.equal(check([],"cash"),null);
  assert.equal(check([{...b,market:"A"}]).field,"id");
  assert.equal(check([{...a,name:" "}]).field,"name");
  assert.equal(check([a,b,a]).previous,0);
  assert.equal(check([a,{...b,holding:-2}]).index,1);
  assert.equal(check([{...a,holding:Infinity}]).field,"holding");
  assert.equal(check([{...a,weight:0,holding:0},{...b,weight:100}]),null);
  assert.equal(check([{...a,weight:55},{...b,weight:46}]).field,"weight");
  assert.equal(check([{...a,weight:-1}]).field,"weight");
});
