"use strict";
// Presentation helpers never overwrite saved source evidence or report snapshots.
const Display = (() => {
  const pad = (v) => String(v).padStart(2, "0");
  function dayKey(value) {
    if (/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return value;
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return "";
    const p = Object.fromEntries(
      new Intl.DateTimeFormat("en-GB", {
        timeZone: "Asia/Shanghai",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      })
        .formatToParts(d)
        .map((x) => [x.type, x.value]),
    );
    return `${p.year}-${p.month}-${p.day}`;
  }
  function date(value) {
    if (!value) return "未提供";
    if (/^\d{4}-\d{2}-\d{2}$/.test(value))
      return value.replaceAll("-", "/") + "（时刻未确认）";
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return "时间待确认";
    const p = Object.fromEntries(
      new Intl.DateTimeFormat("en-GB", {
        timeZone: "Asia/Shanghai",
        hourCycle: "h23",
        hour: "2-digit",
        minute: "2-digit",
      })
        .formatToParts(d)
        .map((x) => [x.type, x.value]),
    );
    return (
      dayKey(value).replaceAll("-", "/") + `-${p.hour}:${p.minute} (GMT+8)`
    );
  }
  const shiftDay = (key, n) => {
    const d = new Date(key + "T12:00:00Z");
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  };
  function shiftMonth(key, n) {
    const d = new Date(key + "T12:00:00Z"),
      day = d.getUTCDate();
    d.setUTCDate(1);
    d.setUTCMonth(d.getUTCMonth() + n);
    const last = new Date(
      Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 0),
    ).getUTCDate();
    d.setUTCDate(Math.min(day, last));
    return d.toISOString().slice(0, 10);
  }
  function range(key, mode) {
    if (mode === "day") return [key];
    let start = key,
      count = 7;
    if (mode === "month") {
      start = key.slice(0, 8) + "01";
      count = 42;
    }
    start = shiftDay(
      start,
      -((new Date(start + "T12:00:00Z").getUTCDay() + 6) % 7),
    );
    return Array.from({ length: count }, (_, i) => shiftDay(start, i));
  }
  function eventDay(e) {
    return e.calendar_date || dayKey(e.released_at || e.accepted_at || e.scheduled_at || e.date);
  }
  const onDay = (e, key) => {
    const last = eventDay(e),
      first =
        e.calendar_start ||
        (e.scheduled_at || e.released_at ? last : e.start_date || last);
    return !!last && first <= key && key <= last;
  };
  function cnNumber(s) {
    if (/^\d+$/.test(s)) return Number(s);
    const digits = {
      零: 0,
      〇: 0,
      一: 1,
      二: 2,
      两: 2,
      三: 3,
      四: 4,
      五: 5,
      六: 6,
      七: 7,
      八: 8,
      九: 9,
    };
    if (s.includes("十")) {
      const [a, b] = s.split("十");
      return (a ? digits[a] : 1) * 10 + (b ? digits[b] : 0);
    }
    return Number([...s].map((c) => digits[c]).join(""));
  }
  function normalize(value) {
    let s = String(value ?? "");
    const terms = {
      居民消费价格指数: "CPI",
      工业生产者出厂价格指数: "PPI",
      工业生产者价格指数: "PPI",
      国内生产总值: "GDP",
      采购经理指数: "PMI",
      个人消费支出价格指数: "PCE",
      中期借贷便利: "MLF",
      常备借贷便利: "SLF",
      贷款市场报价利率: "LPR",
      联邦公开市场委员会: "FOMC",
    };
    for (const [full, short] of Object.entries(terms))
      s = s.replaceAll(full, short);
    s = s.replace(/(CPI|PPI|GDP|PMI|PCE|MLF|SLF|LPR|FOMC)[（(]\1[）)]/g, "$1");
    s = s.replace(
      /([〇零一二三四五六七八九]{4})年/g,
      (_, n) => cnNumber(n) + "年",
    );
    s = s.replace(
      /([一二三四五六七八九十两\d]+)月([一二三四五六七八九十两\d]+)(?:日)?[至—–]([一二三四五六七八九十两\d]+)日/g,
      (_, m, a, b) => `${cnNumber(m)}月${cnNumber(a)}–${cnNumber(b)}日`,
    );
    s = s.replace(
      /(?<![上下每逐同第])([一二三四五六七八九十两\d]+)月(?:([一二三四五六七八九十两\d]+)(日|号))?/g,
      (_, m, d, u) => cnNumber(m) + "月" + (d ? cnNumber(d) + u : ""),
    );
    s = s.replace(
      /(上午|下午|晚上|凌晨|中午)([一二三四五六七八九十两\d]+)(?:时|点)(?:([一二三四五六七八九十零\d]+)分|(半))?/g,
      (_, period, h, m, half) => {
        let hour = cnNumber(h);
        if (["下午", "晚上"].includes(period) && hour < 12) hour += 12;
        if (period === "凌晨" && hour === 12) hour = 0;
        if (period === "中午" && hour < 11) hour += 12;
        return ` ${pad(hour)}:${half ? "30" : pad(m ? cnNumber(m) : 0)}`;
      },
    );
    return s;
  }
  const glossary = {
    CPI: [
      "居民消费价格指数",
      "Consumer Price Index",
      "衡量居民购买商品与服务的价格变化，是观察通胀的常用指标。",
    ],
    PPI: [
      "工业生产者出厂价格指数",
      "Producer Price Index",
      "观察工业品出厂价格变化；与企业成本、利润和需求有关。",
    ],
    GDP: [
      "国内生产总值",
      "Gross Domestic Product",
      "衡量一定时期内经济活动的总规模；需区分实际增速与名义增速。",
    ],
    PMI: [
      "采购经理指数",
      "Purchasing Managers’ Index",
      "企业调查形成的景气指标；通常以 50 作为扩张与收缩的分界。",
    ],
    PCE: [
      "个人消费支出价格指数",
      "Personal Consumption Expenditures Price Index",
      "美国消费价格指标，美联储关注其通胀变化。",
    ],
    FOMC: [
      "联邦公开市场委员会",
      "Federal Open Market Committee",
      "美联储货币政策决策机构，会议日程不等于已确认的利率调整。",
    ],
    MLF: [
      "中期借贷便利",
      "Medium-term Lending Facility",
      "中国央行向符合条件的金融机构提供中期资金的工具。",
    ],
    SLF: [
      "常备借贷便利",
      "Standing Lending Facility",
      "中国央行向金融机构提供短期流动性的工具。",
    ],
    LPR: [
      "贷款市场报价利率",
      "Loan Prime Rate",
      "贷款定价参考利率；变化需以正式公布为准。",
    ],
    CNY: [
      "在岸人民币",
      "Chinese Yuan",
      "本工具中的 USD/CNY 指 1 美元兑换的人民币数量。",
    ],
    CNH: [
      "离岸人民币",
      "Offshore Chinese Yuan",
      "离岸市场交易的人民币汇率，可能与在岸价格不同。",
    ],
    ADR: [
      "美国存托凭证",
      "American Depositary Receipt",
      "代表外国公司股票权益的凭证；与港股或 A 股可能属于同一发行人。",
    ],
  };
  // Return the first editable field so a collapsed or filtered card can be revealed.
  function portfolioIssue(assets, mode, selectedIds) {
    const symbols = {A:/^\d{6}\.(SH|SZ|BJ)$/, HK:/^\d{5}\.HK$/, US:/^[A-Z][A-Z0-9.-]{0,14}$/};
    const examples = {A:'600036.SH', HK:'00700.HK', US:'AAPL'};
    const seen = new Map();
    let total = 0;
    for (const [index, asset] of assets.entries()) {
      const error = (field, message) => ({index, field, message});
      if (!symbols[asset.market]?.test(asset.id)) return error('id', '请核对市场与证券代码，例如 '+examples[asset.market]);
      if (seen.has(asset.id)) return {...error('id','证券代码重复，请修改或删除重复项'), previous:seen.get(asset.id)};
      seen.set(asset.id,index);
      if (!asset.name.trim()) return error('name','请填写证券名称');
      if (asset.holding != null && (!Number.isFinite(asset.holding) || asset.holding < 0))
        return error('holding','持仓金额需为零或正数');
      if (asset.weight != null) {
        if (!Number.isFinite(asset.weight) || asset.weight < 0 || asset.weight > 100)
          return error('weight','权重应在 0% 到 100% 之间');
        total += asset.weight;
        if (total > 100.000001) return error('weight','关注池内已填权重之和不能超过 100%');
      }
    }
    if (!['cash','general'].includes(mode) &&
        !assets.some(a => mode==='all' || mode===a.market || (mode==='custom' && selectedIds.includes(a.id))))
      return {message:'请至少选择一只证券，或改用现金观望、市场概览'};
    return null;
  }
  return {
    portfolioIssue,
    date,
    dayKey,
    shiftDay,
    shiftMonth,
    changeClass: (value) => value == null ? "" : value > 0 ? "change-up" : value < 0 ? "change-down" : "change-flat",
    range,
    eventDay,
    onDay,
    normalize,
    glossary,
  };
})();
if (typeof module !== "undefined") module.exports = Display;
