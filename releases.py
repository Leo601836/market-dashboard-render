import json
import re
from datetime import UTC, datetime, timedelta

from providers import calendar_entry, clean_text, download, number, rss_news
from catalog import FEEDS
from official_evidence import source_fact


CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
RELEASE_CODES = {
    "美国 CPI / 核心 CPI": ("CPI", "CORECPI"), "美国就业报告": ("NFP", "UNRATE"),
    "美国 PCE / 核心 PCE": ("PCE",), "美国 EIA 原油库存": ("OILSTOCK",),
    "中国 CPI / PPI": ("CN_CPI",), "中国官方制造业 PMI": ("CN_PMI",),
    "美联储 FOMC 决议": ("FED_RATE",),
}
FORECAST_CODES = {
    "CPI m/m": ("CPI", "美国 CPI 环比", "通胀"),
    "Core CPI m/m": ("CORECPI", "美国核心 CPI 环比", "通胀"),
    "Non-Farm Employment Change": ("NFP", "美国非农就业变动", "就业"),
    "Unemployment Rate": ("UNRATE", "美国失业率", "就业"),
    "Core PCE Price Index m/m": ("PCE", "美国核心 PCE 环比", "通胀"),
    "Crude Oil Inventories": ("OILSTOCK", "美国 EIA 原油库存周变动", "原油"),
    "Advance GDP q/q": ("GDP", "美国 GDP 初值", "增长"),
    "Prelim GDP q/q": ("GDP", "美国 GDP 修订值", "增长"),
    "Final GDP q/q": ("GDP", "美国 GDP 终值", "增长"),
    "Federal Funds Rate": ("FED_RATE", "美联储政策利率上限", "利率"),
}


def release_codes(row):
    if row.get("codes"):
        return row["codes"]
    title = row.get("title", "")
    if title in RELEASE_CODES:
        return RELEASE_CODES[title]
    if "GDP" in title and "美国" in title:
        return ("GDP",)
    return ()


def reference_period(code, scheduled):
    dt = datetime.fromtimestamp(scheduled, UTC)
    if code == "CN_PMI":
        return dt.date().replace(day=1).isoformat()
    if code == "OILSTOCK":
        return (dt - timedelta(days=(dt.weekday() - 4) % 7 or 7)).date().isoformat()
    if code in {"FED_RATE", "CN_LPR", "ECB_RATE", "BOJ_RATE"}:
        return dt.date().isoformat()
    if code == "GDP":
        month = ((dt.month - 1) // 3) * 3 + 1
        return dt.date().replace(year=dt.year - (month == 1), month=10 if month == 1 else month - 3, day=1).isoformat()
    return dt.date().replace(year=dt.year - (dt.month == 1), month=12 if dt.month == 1 else dt.month - 1, day=1).isoformat()


def forecast_number(value, code):
    if not isinstance(value, str) or not value.strip():
        return None
    match = re.fullmatch(r"([+-]?[\d,.]+)\s*([KMB%]?)", value.strip(), re.I)
    if not match:
        return None
    result = number(match[1].replace(",", ""))
    if result is None:
        return None
    result *= {"K": 1000, "M": 1000000, "B": 1000000000}.get(match[2].upper(), 1)
    return result / 10000 if code in {"NFP", "OILSTOCK"} else result


def consensus_calendar():
    rows = json.loads(download(CALENDAR_URL, timeout=12, limit=1500000))
    output = []
    for row in rows:
        country, title = row.get("country"), row.get("title", "")
        if country not in {"USD", "CNY", "HKD"} or row.get("impact") == "Holiday":
            continue
        spec = FORECAST_CODES.get(title) if country == "USD" else None
        if country == "CNY":
            spec = {"CPI y/y": ("CN_CPI", "中国 CPI 同比", "通胀"),
                    "Manufacturing PMI": ("CN_PMI", "中国官方制造业 PMI", "增长")}.get(title)
        try:
            scheduled = datetime.fromisoformat(row["date"]).timestamp()
        except (KeyError, ValueError, TypeError):
            continue
        code, name, topic = spec or (None, title, "综合")
        event = calendar_entry(name, topic, "美国" if country == "USD" else "中国" if country == "CNY" else "香港",
                               scheduled, "https://www.forexfactory.com/calendar", "Forex Factory 财经日历")
        event.update(sourceKind="calendar", codes=[code] if code else [],
                     stars=5 if spec and country == "USD" else 3 if row.get("impact") == "High" else 2)
        if code:
            event.update(expected=forecast_number(row.get("forecast"), code),
                         previous=forecast_number(row.get("previous"), code),
                         expectedSource="Forex Factory 市场预期", referencePeriod=reference_period(code, scheduled))
        output.append(event)
    if not output:
        raise ValueError("财经日历未返回关注市场事件")
    return output


def official_policy():
    rows = rss_news(next(feed for feed in FEEDS if feed[0] == "fed"))
    candidates = sorted((row for row in rows if "fomc statement" in row["title"].lower()),
                        key=lambda row: row.get("published") or 0, reverse=True)
    for row in candidates[:2]:
        facts = source_fact("fed", row)
        if facts and row.get("published"):
            return [{"id": "FED_RATE", "period": datetime.fromtimestamp(row["published"], UTC).date().isoformat(),
                     "value": facts["high"], "published": row["published"], "source": "美联储政策决议", "link": row["link"]}]
    return []


def official_gdp():
    rows = rss_news(next(feed for feed in FEEDS if feed[0] == "bea"))
    candidates = sorted((row for row in rows if row["title"].lower().startswith("gross domestic product")),
                        key=lambda row: row.get("published") or 0, reverse=True)
    for row in candidates[:2]:
        if not row["link"].startswith("https://www.bea.gov/news/"):
            continue
        text = clean_text(download(row["link"], timeout=9, limit=3000000).decode("utf-8"), 180000)
        match = re.search(r"Real gross domestic product\s*\(GDP\)\s*(increased|decreased)\s+at an annual rate of\s+([\d.]+)\s+percent\s+in the\s+(first|second|third|fourth)\s+quarter of\s+(20\d{2})", text, re.I)
        if match:
            value = float(match[2]) * (-1 if match[1].lower() == "decreased" else 1)
            month = {"first": 1, "second": 4, "third": 7, "fourth": 10}[match[3].lower()]
            return [{"id": "GDP", "period": f"{match[4]}-{month:02d}-01", "value": value,
                     "published": row.get("published"), "source": "美国经济分析局 GDP 发布", "link": row["link"]}]
    return []
