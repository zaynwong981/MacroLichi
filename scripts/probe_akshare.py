"""Optional, bounded AKShare smoke tests. No workspace, keys or raw records are used."""
from datetime import datetime, timedelta, timezone
import json
import subprocess
import sys
import time


def probes():
    day = datetime.now(timezone(timedelta(hours=8))).date()
    span = dict(start_date=(day-timedelta(days=12)).strftime("%Y%m%d"),
                end_date=day.strftime("%Y%m%d"))
    return {
        "stock_zh_a_hist_min_em": dict(symbol="600036", period="1"),
        "stock_zh_a_hist_min_sina": dict(symbol="sh600036", period="1"),
        "stock_hk_hist_min_em": dict(symbol="00700", period="1"),
        "stock_us_hist_min_em": dict(symbol="105.AAPL"),
        "stock_news_global_cls": {},
        "stock_news_global_em": {},
        "stock_news_global_sina": {},
        "stock_news_em": dict(symbol="600036"),
        "stock_zh_a_hist_em": dict(symbol="600036", **span),
        "stock_zh_a_hist_tx": dict(symbol="sh600036", **span),
        "stock_hk_hist_em": dict(symbol="00700", **span),
        "stock_hk_hist_sina": dict(symbol="00700"),
        "stock_us_hist_em": dict(symbol="105.AAPL", **span),
        "stock_us_hist_sina": dict(symbol="AAPL"),
        "interest_rate_lpr_em": {},
        "macro_usa_cpi_yoy": {},
        "bond_zh_us_yield_em": dict(start_date=span["start_date"]),
        "fx_spot_quote": {},
        "macro_china_new_house_price": dict(city_first="深圳", city_second="广州"),
    }


def measure(name):
    import contextlib
    import io
    import akshare
    result = {"akshare": akshare.__version__}
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            frame = getattr(akshare, name)(**probes()[name])
        result.update(rows=len(frame), columns=list(map(str, frame.columns)))
        if not frame.empty:
            for column in ("发布时间", "日期", "时间", "数据日期", "交易日", "统计时间", "day", "date", "TIME"):
                if column in frame:
                    times = frame[column].dropna().astype(str)
                    if column == "发布时间" and "发布日期" in frame:
                        times = (frame["发布日期"].astype(str) + " " + frame[column].astype(str)).dropna()
                    if len(times):
                        result["latest_field"] = column
                        result["latest"] = str(times.max())[:25]
                        result["duplicate_times"] = int(times.duplicated().sum())
                        break
            for column in ("收盘", "close", "最新价"):
                if column in frame:
                    result["missing_prices"] = int(frame[column].isna().sum())
                    break
    except Exception as exc:
        result["error"] = type(exc).__name__
    print(json.dumps(result, ensure_ascii=False))


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--one" and sys.argv[2] in probes():
        return measure(sys.argv[2])
    names = sys.argv[1:] or list(probes())
    if not set(names) <= set(probes()):
        raise SystemExit("Choose a supported probe: " + ", ".join(probes()))
    for name in names:
        start = time.monotonic()
        try:
            child = subprocess.run([sys.executable, __file__, "--one", name],
                                   capture_output=True, timeout=25, encoding="utf-8")
            result = json.loads(child.stdout) if child.returncode == 0 else {"error": "RunnerError"}
        except subprocess.TimeoutExpired:
            result = {"error": "Timeout"}
        except (UnicodeError, json.JSONDecodeError):
            result = {"error": "ResponseError"}
        print(json.dumps(dict(probe=name, checked_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                              seconds=round(time.monotonic()-start, 2), **result), ensure_ascii=False), flush=True)
        time.sleep(1)


if __name__ == "__main__":
    main()
