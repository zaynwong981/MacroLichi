"""Local asset universe and selection; no network or credential access."""
import copy
from .sample import PROFILE

HORIZONS = ['lt30', '30_90', '90_180', 'gt180']


# Curated starting points for US listings with substantial China operations.
# This routing hint is independent of currency, factor exposure and position size.
CHINA_LISTINGS = frozenset("BABA PDD JD BIDU NTES TCOM LI XPEV NIO BILI BEKE YUMC TME EDU TAL YMM ZTO HTHT".split())


def china_listing(asset):
    if asset.get("market") != "US":
        return False
    override = asset.get("business_market")
    return override == "CN" if override else asset["id"] in CHINA_LISTINGS


def horizon(value):
    return value if value in HORIZONS else {'1–4 周':'lt30','1–3 个月':'30_90','长期关注':'gt180'}.get(value,'lt30')


def baseline():
    p = copy.deepcopy(PROFILE)
    p['assets'] = [a for a in p['assets'] if a['id'] != '601899.SH']
    for id, name, issuer, industry in [
        ('AAPL','苹果','apple','消费电子'), ('MSFT','微软','microsoft','软件 / 云计算'),
        ('AMZN','亚马逊','amazon','电商 / 云计算'), ('GOOGL','Alphabet','alphabet','搜索 / AI'),
        ('META','Meta','meta','社交 / 广告'), ('TSLA','特斯拉','tesla','新能源汽车')]:
        p['assets'].append(dict(id=id,name=name,issuer=issuer,industry=industry,market='US',currency='USD',
                                factors=['美元利率','风险偏好'],confirmed=False,weight=None,holding=None))
    p.update(horizon='lt30', selection_mode='all', selected_ids=[], example=False)
    return p


def selected(profile):
    mode = profile.get('selection_mode','all')
    return [a for a in profile['assets'] if mode=='all' or
            (mode in ['A','HK','US'] and a['market']==mode) or
            (mode=='custom' and a['id'] in profile.get('selected_ids',[]))]


def effective(profile):
    p = copy.deepcopy(profile)
    p['assets'] = selected(p)
    return p
