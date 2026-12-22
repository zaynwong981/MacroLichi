"""Deterministic financial rules. None of these functions forecast prices."""

import hashlib
import json
import math
import re
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

VERSION = "0.10.1"
RULE_VERSION = "2026-12-22.1"
UTC = timezone.utc
CN = ZoneInfo("Asia/Shanghai")
FACTORS = ["中国利率", "中国需求", "美元利率", "人民币汇率", "风险偏好"]


def now():
    return datetime.now(UTC).isoformat()


def dt(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("时间必须包含时区")
    return result


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()[:20]


def url_ok(value):
    try:
        p = urlparse(value)
        return (
            p.scheme == "https"
            and bool(p.hostname)
            and not p.username
            and not p.password
        )
    except ValueError:
        return False


def finite(value):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ValueError("需要有限数值")
    return value


def fx_change(first, last):
    if finite(first) <= 0 or finite(last) <= 0:
        raise ValueError("汇率必须为正数")
    change = last / first - 1
    return {
        "change": change,
        "cny_direction": "贬值" if change > 0 else "升值" if change < 0 else "持平",
    }


def translated_return(security_return, first, last):
    fx_change(first, last)
    return (1 + finite(security_return)) * last / first - 1


def surprise(actual, forecast, event):
    if actual is None or not forecast or forecast.get("type") != "consensus":
        return None
    if any(forecast.get(k) != event.get(k) for k in ["unit", "reference", "basis"]):
        return None
    if any(not event.get(k) for k in ["unit", "reference", "basis"]):
        return None
    if not event.get("released_at") or dt(forecast["captured_at"]) >= dt(
        event["released_at"]
    ):
        return None
    return finite(actual) - finite(forecast["value"])


def net_liquidity(operation, maturity):
    return (
        None
        if operation is None or maturity is None
        else finite(operation) - finite(maturity)
    )


def local_time(value, zone):
    return dt(value).astimezone(ZoneInfo(zone)).isoformat()


def event_time(event):
    if event.get("scheduled_at"):
        return dt(event["scheduled_at"])
    # Date-only events are filtered by local calendar date; no artificial public timestamp.
    return None


def phase(event, cutoff):
    if event.get("status") == "conflict":
        return "来源冲突"
    if event.get("accepted_at") and dt(event["accepted_at"]) <= cutoff:
        return "已受理"
    if event.get("broadcast") and dt(event["known_at"]) <= cutoff:
        return "已播出"
    released = event.get("released_at")
    if released and dt(released) <= cutoff:
        return "已公布"
    if (not released and event.get("id", "").startswith("pboc-omo-") and event.get("date") and
            event["date"] <= cutoff.astimezone(CN).date().isoformat() and
            event.get("known_at") and dt(event["known_at"]) <= cutoff):
        return "已公布"
    t = event_time(event)
    if t:
        return "待公布" if t > cutoff else "等待数据"
    if event.get("date"):
        return (
            "待公布"
            if event["date"]
            >= cutoff.astimezone(
                ZoneInfo("America/New_York") if event.get("country") == "US" else CN
            )
            .date()
            .isoformat()
            else "等待数据"
        )
    return "时间待定"


def sanitize_event(event):
    if not isinstance(event, dict):
        raise ValueError("事件必须为对象")
    e = dict(event)
    for name in [
        "id",
        "title",
        "country",
        "source_url",
        "source_name",
        "quote",
        "known_at",
    ]:
        if not isinstance(e.get(name), str) or not e[name].strip():
            raise ValueError("事件缺少字段：" + name)
    if len(e["id"]) > 140 or len(e["title"]) > 300 or len(e["quote"]) > 12000:
        raise ValueError("事件字段过长")
    if e["country"] not in ["CN", "US"] or not url_ok(e["source_url"]):
        raise ValueError("国家或来源链接无效")
    for k in ["known_at", "released_at", "scheduled_at", "effective_at", "accepted_at"]:
        if e.get(k):
            dt(e[k])
    if e.get("date"):
        datetime.strptime(e["date"], "%Y-%m-%d")
    if not e.get("scheduled_at") and not e.get("date") and not e.get("released_at"):
        e["precision"] = "unknown"
    e.setdefault("precision", "minute" if e.get("scheduled_at") else "date")
    e.setdefault("factors", [])
    if not isinstance(e["factors"], list) or any(
        x not in FACTORS for x in e["factors"]
    ):
        raise ValueError("未知宏观因子")
    e.setdefault("fact_status", "单一来源")
    e.setdefault("actual", None)
    e.setdefault("forecast", None)
    if e["actual"] is not None:
        finite(e["actual"])
        if e.get("components") and not e.get("metric_name"):
            raise ValueError("组合发布的实际值需要说明具体指标 metric_name")
        if not e.get("released_at") or not e.get("unit") or not e.get("reference"):
            raise ValueError("实际值需要公布时间、单位和统计期")
        if dt(e["known_at"]) < dt(e["released_at"]):
            raise ValueError("实际值的资料可得时间不能早于公布时间")
    if e["forecast"] is not None:
        f = e["forecast"]
        if not isinstance(f, dict) or not all(
            k in f
            for k in [
                "value",
                "captured_at",
                "type",
                "source",
                "unit",
                "reference",
                "basis",
            ]
        ):
            raise ValueError("预期缺少来源、时间或统计口径")
        finite(f["value"])
        dt(f["captured_at"])
    return e


def validate_assets(profile):
    if (
        not isinstance(profile, dict)
        or not isinstance(profile.get("assets"), list)
        or len(profile["assets"]) > 50
        or (not profile["assets"] and profile.get("selection_mode") not in ["cash", "general"])
    ):
        raise ValueError("关注池最多 50 只证券，空组合可选择现金观望或市场概览")
    if profile.get("base_currency") not in ["CNY", "USD", "HKD"]:
        raise ValueError("不支持该记账币种")
    if profile.get("weight_scope") not in ["watchlist", "partial", "full"]:
        raise ValueError("请声明权重范围")
    from .portfolio import HORIZONS, selected
    if profile.get('horizon') is not None and profile['horizon'] not in HORIZONS + ['1–4 周','1–3 个月','长期关注']:
        raise ValueError('关注期限无效')
    if profile.get('selection_mode','all') not in ['all','A','HK','US','custom','cash','general']:
        raise ValueError('组合选择方式无效')
    if profile.get('topic', '') not in ['', *FACTORS]:
        raise ValueError('未知关注主题')
    ids = profile.get('selected_ids', [])
    if not isinstance(ids,list) or any(not isinstance(x,str) for x in ids) or len(set(ids)) != len(ids):
        raise ValueError('自定义组合无效')
    if any(x not in {a.get('id') for a in profile['assets'] if isinstance(a,dict)} for x in ids):
        raise ValueError('自定义组合包含未知证券')
    seen = set()
    total = 0
    for a in profile["assets"]:
        if not isinstance(a, dict) or not all(
            isinstance(a.get(k), str) and 0 < len(a[k]) < 150
            for k in ["id", "name", "market", "currency", "issuer"]
        ):
            raise ValueError("资产缺少代码、名称、市场、币种或发行人")
        if not re.fullmatch(
            {
                "A": r"[0-9]{6}\.(SH|SZ|BJ)",
                "HK": r"[0-9]{5}\.HK",
                "US": r"[A-Z][A-Z0-9.-]{0,14}",
            }.get(a["market"], r"(?!)"),
            a["id"],
        ):
            raise ValueError(
                "证券代码格式无效：A 股如 600036.SH，港股如 00700.HK，美股如 AAPL"
            )
        if a["id"] in seen:
            raise ValueError("证券代码重复")
        seen.add(a["id"])
        if (
            a["market"] not in ["A", "HK", "US"]
            or a["currency"] != {"A": "CNY", "HK": "HKD", "US": "USD"}[a["market"]]
        ):
            raise ValueError("证券市场与币种不匹配")
        if not isinstance(a.get("factors"), list) or any(
            f not in FACTORS for f in a["factors"]
        ):
            raise ValueError("资产暴露标签无效")
        if "business_market" in a and (a["market"] != "US" or a["business_market"] not in ("CN", "other")):
            raise ValueError("请为美股选择有效的主要经营市场")
        if a.get('position', 'watch') not in ['watch', 'held']:
            raise ValueError('请选择持有或关注')
        if a.get('holding') is not None and finite(a['holding']) < 0:
            raise ValueError('持仓金额不能为负数')
        if a.get("weight") is not None:
            w = finite(a["weight"])
            if not 0 <= w <= 100:
                raise ValueError("权重需为 0–100")
            total += w
        for k in ["industry", "exposure_basis"]:
            if a.get(k) is not None and (not isinstance(a[k], str) or len(a[k]) > 1000):
                raise ValueError("行业或暴露依据无效")
    if total > 100.000001:
        raise ValueError("录入权重之和不能超过 100%")
    if not selected(profile) and profile.get('selection_mode') not in ['general','cash']:
        raise ValueError('请至少选择一只关注证券')
    return profile


def relevance(event, assets):
    matches = []
    for a in assets:
        shared = sorted(set(event.get("factors", [])) & set(a.get("factors", [])))
        if shared:
            matches.append(
                {
                    "id": a["id"],
                    "name": a["name"],
                    "issuer": a["issuer"],
                    "factors": shared,
                    "confirmed": bool(a.get("confirmed")),
                }
            )
    # Issuers only counted once, no synthetic portfolio risk percentage.
    issuer_scores = {}
    for a in matches:
        issuer_scores[a["issuer"]] = max(
            issuer_scores.get(a["issuer"], 0), len(a["factors"])
        )
    score = sum(issuer_scores.values()) + (4 if event.get("kind") == "calendar" else 0)
    if event.get("status") == "conflict":
        score = 0
    return score, matches


def market_response(prices, event, cutoff):
    release = event.get("released_at") or event.get("scheduled_at")
    if not release or dt(release) > cutoff:
        return None
    valid = sorted(
        [
            p
            for p in prices
            if dt(p["close_at"]) <= cutoff and dt(p["available_at"]) <= cutoff
        ],
        key=lambda p: p["close_at"],
    )
    before = [p for p in valid if dt(p["close_at"]) < dt(release)]
    after = [p for p in valid if dt(p["close_at"]) >= dt(release)]
    if not before or not after:
        return None
    a, b = before[-1], after[0]
    if (
        a["adjustment"] != b["adjustment"]
        or a["currency"] != b["currency"]
        or a["source_url"] != b["source_url"]
    ):
        return None
    if (
        a.get("corporate_action")
        or b.get("corporate_action")
        or a["adjustment"] == "raw"
    ):
        return None
    return {
        "from": a["date"],
        "to": b["date"],
        "change": b["close"] / a["close"] - 1,
        "adjustment": a["adjustment"],
        "source_url": a["source_url"],
        "source_name": a.get("source_name"),
        "currency": a["currency"],
        "note": "同期收盘变化，不代表事件造成的收益；可能有财报等其他影响。",
    }


def validate_price(row):
    for k in [
        "asset_id",
        "date",
        "close",
        "close_at",
        "available_at",
        "currency",
        "adjustment",
        "source_url",
    ]:
        if k not in row:
            raise ValueError("行情缺少字段：" + k)
    if not isinstance(row["asset_id"], str) or not row["asset_id"]:
        raise ValueError("行情证券代码无效")
    datetime.strptime(row["date"], "%Y-%m-%d")
    dt(row["close_at"])
    dt(row["available_at"])
    if finite(row["close"]) <= 0:
        raise ValueError("收盘价必须为正数")
    if (
        row["currency"] not in ["CNY", "USD", "HKD"]
        or row["adjustment"] not in ["raw", "adjusted"]
        or not url_ok(row["source_url"])
    ):
        raise ValueError("行情币种、复权口径或来源无效")
    if dt(row["available_at"]) < dt(row["close_at"]):
        raise ValueError("行情可得时间不能早于收盘")
    return row


def in_window(event, cutoff):
    moment = event.get("scheduled_at") or event.get("released_at") or event.get("accepted_at")
    if moment:
        return cutoff - timedelta(days=7) <= dt(moment) < cutoff + timedelta(days=7)
    if not event.get("date"):
        return True
    zone = ZoneInfo("America/New_York") if event.get("country") == "US" else CN
    # Date-only records can overlap either edge; display their uncertain precision.
    return (
        (cutoff - timedelta(days=7)).astimezone(zone).date().isoformat()
        <= event["date"]
        <= (cutoff + timedelta(days=7)).astimezone(zone).date().isoformat()
    )


def price_version(row):
    """Observation refreshes are not new price facts; source/adjustments remain material."""
    return digest({k:v for k,v in row.items() if k not in ["available_at", "fallback_note"]})


def priority(event, assets, cutoff):
    _, matches = relevance(event, assets)
    issuers = {a['issuer'] for a in assets}
    count = len({a['issuer'] for a in matches})
    title = event['title']
    routine = event['id'].startswith('pboc-omo-') and not event.get('material_change')
    impact = (5 if routine else 25 if event.get('material_change') or
              any(x in title.upper() for x in ['FOMC','利率','降准','LPR','MLF','CPI','非农','PCE']) else
              18 if event.get('kind')=='calendar' else 12 if event.get('kind')=='policy' else 8)
    source = event.get('source_name','')
    official = source in ['中国人民银行','国家统计局','Federal Reserve','BEA','BLS']
    parts = dict(coverage=round(40*count/max(1,len(issuers)),3),breadth=2*min(count,10),
                 impact=impact,source=10 if official else 7 if 'npr' in source else 4,
                 followup=5 if phase(event,cutoff) in ['待公布','已公布'] else 2,
                 routine_penalty=-20 if routine else 0)
    return dict(parts=parts,total=0 if event.get('status')=='conflict' else max(0,round(sum(parts.values()),3)),
                issuer_count=count,asset_count=len(matches),version=RULE_VERSION)


def brief(text, limit=80):
    text = re.sub(r'\s+', ' ', text).strip()
    if len(text) <= limit: return text
    part = text[:limit-1]
    end = max(part.rfind('。'), part.rfind('；'))
    return part[:end+1] if end >= 30 else part.rstrip('，；、')+'…'
