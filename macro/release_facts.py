"""Conservative same-day grouping for two common releases in short news wires."""
from datetime import date
from decimal import Decimal
import re
from typing import NamedTuple, Optional


class Quote(NamedTuple):
    # USD/CNY has one level. LPR always has two, in 1Y, 5Y+ order.
    # An unpriced alert can corroborate a release, never supply a missing level.
    levels: Optional[tuple]
    changes: Optional[tuple]


LPR = re.compile(r"(?<![A-Za-z])LPR(?![A-Za-z])|贷款市场报价利率", re.I)
DATE = re.compile(r"(?<!\d)(?:(\d{4})年)?(\d{1,2})月(?:(\d{1,2})日)?")
TERM = r"([15])年期(?:LPR)?(?:利率|品种)?"
TERMS = TERM + r"[和与、及]" + TERM
RATE = r"(\d{1,2}(?:\.\d{1,4})?)%"
RATES = RATE + r"[和与、]" + RATE
MOVE = r"(上调|下调|调升|调降|加息|降息|下降)(\d+(?:\.\d+)?)(?:个)?(基点|BP|百分点)"
PAIR = re.compile(TERMS + r"(?:分别)?(维持在|为|报|:)" + RATES + r"(不变)?")
FROM_TO = re.compile(TERMS + r"(?:分别)?从" + RATES + r"(上调|下调)至" + RATES)
PRICED_MOVE = re.compile(TERMS + r"(?:均|分别|同步|双双)" + MOVE + r"至" + RATES
                         + r"(?:,上月分别为" + RATES + r")?")
SINGLE = TERM + r"(?:为|报|最新报|:)?" + RATE + r"(?:[,（(]?(?:上月|上次|前值)(?:为|是|:)?" + RATE + r"[）)]?)?"
TWO_QUOTES = re.compile(SINGLE + r"[,。;、]" + SINGLE)
SAME_MOVE = re.compile(TERMS + r"(?:均|同步|双双)(?:(?:维持|保持)?(?:不变|持平)|"
                       + MOVE + r")")
ONE_MOVE = re.compile(TERM + MOVE)
PREFIX = re.compile(r"^(?:中国人民银行授权全国银行间同业拆借中心公布,|据央行网站公布,|云财经讯,)?"
                    r"(?:中国(?:人民银行|央行)?将?|央行将|央行:中国)?(?:LPR(?:报价)?(?:公布|出炉|为)?[:,]?)?")
RUN_LENGTH = re.compile(r",?(?:为)?连续\d+个月(?:保持|维持)?不变$")
PUNCTUATION = str.maketrans("％，：；", "%,:;")
FIXING = re.compile(
    r"人民币[兑对]美元(?:汇率)?中间价(?:(?:报|为|定为)?(\d+\.\d{1,5})元?)?"
    r"(?:,?(?:较上日|较上一交易日|较昨日|较前一交易日)?(上调|下调|调高|调低)(\d+)(?:个)?(?:基)?点)?"
    r"(?:[,;]上一交易日中间价(?:为|报)?(\d+\.\d{1,5})(?:,上一交易日官方收盘价\d+\.\d+)?"
    r"(?:,上日夜盘报收\d+\.\d+)?)?")
WIRE = re.compile(r"^(财联社|新华社|新浪财经)?(?:\d{4}年)?\d{1,2}月\d{1,2}日(?:电|讯),?")
# Whitelist only the calculation method. Additional facts, changes to the
# method, other currencies and forecasts must survive as separate stories.
FIXING_NOTE = re.compile(
    r"注:人民币(?:汇率)?中间价由中国外汇交易中心(?:于每日(?:银行间外汇市场)?开盘前)?"
    r"向(?:所有)?(?:银行间外汇市场)?做市商询价,"
    r"(?:并将(?:全部)?做市商报价作为人民币对美元汇率中间价的计算样本,)?"
    r"(?:去掉最高和最低报价后,)?将(?:剩余)?做市商报价加权平均得到"
    r"(?:。人民币汇率中间价是即期银行间外汇交易市场和银行挂牌汇价的(?:最)?重要参考指标)?")


def dispatch(event, *, relay=False):
    """Only parse complete wires. A relay also needs a matching publisher and dateline."""
    archive = event.get("corpus") or {}
    body = event.get("quote") or ""
    key = archive.get("key", "")
    major = key == "major_news"
    if (event.get("kind") != "news" or event.get("fact_status") != "媒体报道"
            or not (key.startswith("news-") or (major and relay)) or event.get("status") == "conflict"
            or len(body) > 180 or archive.get("characters", len(body)) != len(body)
            or archive.get("truncated") or "no_body" in archive.get("flags", [])):
        return ()
    try:
        day = date.fromisoformat(event["date"])
    except (KeyError, ValueError, TypeError):
        return ()
    title = event["title"]
    if major:
        wire = WIRE.match(re.sub(r"\s+", "", body).translate(PUNCTUATION))
        if (not archive.get("characters") or len(body.splitlines()) != 1 or not wire
                or not wire[1] or wire[1] != event.get("source_name")):
            return ()
    body = body.removeprefix("【" + title + "】")
    if "中间价" in title:
        lines = body.splitlines()
        if (len(lines) == 2 and lines[0].rstrip("。") == title.rstrip("。")
                and FIXING_NOTE.fullmatch(lines[1].translate(PUNCTUATION).rstrip("。"))):
            body = lines[0]
    parts = []
    for raw in (title, body):
        text = re.sub(r"\s+", "", raw.upper()).translate(PUNCTUATION).strip("。.|")
        if not text or text in parts:
            continue
        for y, m, d in DATE.findall(text):
            if (y and int(y) != day.year) or int(m) != day.month or (d and int(d) != day.day):
                return ()
        text = WIRE.sub("", text)
        parts.append(DATE.sub("", text, count=1))
    return parts


def consistent(quotes):
    """Do not combine contradictory headlines and bodies, even from one source."""
    if not quotes or None in quotes:
        return None
    levels = {q.levels for q in quotes if q.levels is not None}
    moves = {q.changes for q in quotes if q.changes is not None}
    if len(levels) > 1 or len(moves) > 1:
        return None
    return Quote(next(iter(levels), None), next(iter(moves), None))


def fixing(event):
    if "中间价" not in event["title"]:
        return None
    quotes = []
    for text in dispatch(event):
        match = FIXING.fullmatch(text)
        if not match:
            return None
        value, direction, points, prev = match.groups()
        if not value and (not points or prev):
            return None
        delta = int(points) * (1 if direction in ("上调", "调高") else -1) if points else None
        if prev and delta is not None and (Decimal(prev) - Decimal(value)) * 10000 != delta:
            return None
        quotes.append(Quote((Decimal(value),) if value else None, (delta,) if delta is not None else None))
    return consistent(quotes)


def movement(direction, amount, unit):
    delta = Decimal(amount or 0) * (100 if unit == "百分点" else 1)
    return -delta if direction in ("下调", "调降", "降息", "下降") else delta


def rate_statement(text):
    text = text.replace("一年期", "1年期").replace("五年期", "5年期").replace("5年期以上", "5年期")
    text = re.sub(r"贷款市场报价利率(?:[（(]LPR[）)])?", "LPR", text)
    return PREFIX.sub("", text).removesuffix("。以上LPR在下一次发布LPR之前有效")


def two_terms(text):
    text = rate_statement(text)
    statement = RUN_LENGTH.sub("", text)
    prior_a = prior_b = expected_direction = None
    changes = None
    if move := SAME_MOVE.fullmatch(statement):
        a, b, direction, amount, unit = move.groups()
        delta = movement(direction, amount, unit)
        levels, changes = None, (delta, delta)
    elif pair := PAIR.fullmatch(statement):
        a, b, verb, current_a, current_b, flat = pair.groups()
        levels = (Decimal(current_a), Decimal(current_b))
        changes = (0, 0) if verb == "维持在" or flat else None
    elif change := PRICED_MOVE.fullmatch(statement):
        a, b, direction, amount, unit, current_a, current_b, prior_a, prior_b = change.groups()
        levels = (Decimal(current_a), Decimal(current_b))
        changes = (movement(direction, amount, unit),) * 2
    elif pair := FROM_TO.fullmatch(statement):
        a, b, prior_a, prior_b, expected_direction, current_a, current_b = pair.groups()
        levels = (Decimal(current_a), Decimal(current_b))
    elif singles := TWO_QUOTES.fullmatch(statement):
        a, current_a, prior_a, b, current_b, prior_b = singles.groups()
        if bool(prior_a) != bool(prior_b):
            return None
        levels = (Decimal(current_a), Decimal(current_b))
    else:
        return None
    if prior_a:
        computed = ((levels[0] - Decimal(prior_a)) * 100, (levels[1] - Decimal(prior_b)) * 100)
        if changes is not None and changes != computed:
            return None
        if expected_direction and any(x == 0 or (x > 0) != (expected_direction == "上调") for x in computed):
            return None
        changes = computed
    if a == b or (text != statement and changes != (0, 0)):
        return None
    if a == "5":
        return Quote(levels and levels[::-1], changes and changes[::-1])
    return Quote(levels, changes)


def lpr(event):
    """A term-specific change must never be applied to both tenors."""
    if not LPR.search(event["title"]):
        return None
    parts = dispatch(event, relay=True)
    if (event.get("corpus") or {}).get("key") == "major_news":
        body = two_terms(parts[1]) if len(parts) == 2 else None
        if not body or not body.levels:
            return None
    if len(parts) == 2 and (move := ONE_MOVE.fullmatch(rate_statement(parts[0]))):
        # A single-tenor headline is only a check on a complete two-tenor body.
        # Never assume the other rate was unchanged or borrow it from another wire.
        body = two_terms(parts[1])
        term, direction, amount, unit = move.groups()
        if (body and body.levels and body.changes
                and body.changes[0 if term == "1" else 1] == movement(direction, amount, unit)):
            return body
        return None
    return consistent([two_terms(t) for t in parts])
