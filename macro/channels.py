"""Workspace data-source controls. Network permissions never remove saved evidence."""
import os
from . import broadcast, corpus, official, sources

HOUSE = "70 城房价"
DOCS = {"中国货币网 LPR": "lpr", "全国房贷政策": "national", "深圳楼市政策": "sz"}
NYFED = "纽约联储日历"
A = "Tushare A 股"
HK = "Tushare 港股"
HK_PUBLIC = "Yahoo 港股"
US = "Yahoo 美股"
FLASH = {"资讯 · " + label + "快讯": "news-" + name for name, label in corpus.FLASH.items()}
ARCHIVES = {"资讯 · 国家政策法规库": "npr", "资讯 · 长篇通讯": "major_news", **FLASH}
PAID = {A, HK, broadcast.CHANNEL, *ARCHIVES}
US_OPT_IN = {*official.OPTIONS, NYFED}
GROUPS = {
    "国内公告与日历": {
        "央行公告": ("中国人民银行", "公开市场操作公告"),
        "国家统计局日历": ("国家统计局", "主要经济数据发布日程"),
    },
    "美国官方来源": {
        **official.OPTIONS,
        NYFED: ("纽约联储经济日历", "BLS 日历关闭或失败时使用"),
    },
    "行情": {
        A: ("A 股 · Tushare", "日线与复权因子"),
        HK: ("港股 · Tushare", "日线，优先使用"),
        HK_PUBLIC: ("港股 · Yahoo Finance", "Tushare 关闭或不可用时使用"),
        US: ("美股 · Yahoo Finance", "含中概股的日线"),
    },
    "房价与贷款": {
        HOUSE: ("国家统计局 · 70 城", "新房、二手房月度指数"),
        "中国货币网 LPR": ("中国货币网", "1 年期和 5 年期以上 LPR"),
        "全国房贷政策": ("央行 · 房贷政策", "全国房贷利率定价政策样本"),
        "深圳楼市政策": ("深圳市政府", "深圳楼市政策样本"),
    },
    "政策与新闻 · Tushare": {
        "资讯 · 国家政策法规库": ("国家政策法规库", "政策原文与来源"),
        "资讯 · 长篇通讯": ("长篇通讯", "综合财经报道"),
        broadcast.CHANNEL: ("央视新闻联播", "整理稿 · 07:05、22:35"),
    },
    "财经快讯 · Tushare": {name: (name[5:], "滚动快讯") for name in FLASH},
}
OPTIONS = {k: value for group in GROUPS.values() for k, value in group.items()}


def preferences(store):
    if store.get("demo_mode"):
        return {key: False for key in OPTIONS}
    values = store.get("source_preferences", {})
    return {key: values.get(key, key not in US_OPT_IN) is True for key in OPTIONS}


def validate(values, store):
    if (not isinstance(values, dict) or any(k not in OPTIONS or type(v) is not bool
                                           for k,v in values.items()) or store.get("demo_mode")):
        raise ValueError("请选择可用的数据来源")
    if values.get(official.SEC) and not official.valid_contact(sources.secret("SEC_CONTACT")):
        raise ValueError("请先在本机配置 SEC 联络邮箱")
    return {**preferences(store), **values}


def available(store, has_token):
    return {k for k, on in preferences(store).items() if on and (has_token or k not in PAID)}


def options(store, has_token, contact, assets):
    values = preferences(store)
    free = os.environ.get("MACROLICHI_FREE_SOURCES") == "1"
    result = []
    for group, choices in GROUPS.items():
        for key, (label, note) in choices.items():
            unavailable = ""
            if key in PAID and not has_token:
                unavailable = "免费模式" if free else "需配置 Tushare"
            elif key == official.SEC:
                if not contact:
                    unavailable = "需配置联络邮箱"
                elif not official.symbols(assets):
                    unavailable = "待关注美股"
            elif key in (A, HK, HK_PUBLIC, US):
                market = "A" if key == A else "US" if key == US else "HK"
                if not any(a["market"] == market for a in assets):
                    unavailable = "待选择对应市场"
            result.append(dict(id=key, title=label, note=note, group=group, enabled=values[key],
                               unavailable=unavailable,
                               blocked=(key == official.SEC and not contact and not values[key])))
    return result


def price_allowed(asset, enabled):
    return bool({"A": {A}, "HK": {HK, HK_PUBLIC}, "US": {US}}[asset["market"]] & enabled)
