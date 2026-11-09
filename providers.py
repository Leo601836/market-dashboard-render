import calendar
import csv
import html
import io
import json
import math
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from catalog import FEEDS, FRED_MARKETS, INSTRUMENTS, MACRO, OFFICIAL_FEEDS, impact_for


YAHOO = "https://query1.finance.yahoo.com/v7/finance/spark"
BINANCE = "https://data-api.binance.vision/api/v3"
OKX = "https://www.okx.com/api/v5/market"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv"
BLS = "https://www.bls.gov/schedule/news_release/bls.ics"
H15 = (
    "https://www.federalreserve.gov/datadownload/Output.aspx"
    "?rel=H15&series=bf17364827e38702b42a58cf8eaa3f78&lastobs=12&from=&to=&filetype=csv&label=include&layout=seriescolumn"
)
EIA_TABLE = "https://ir.eia.gov/wpsr/table1.csv"
NBS_RELEASES = "https://www.stats.gov.cn/sj/zxfb/"
PRICES = {item["id"]: item for item in INSTRUMENTS}
MARKET_YAHOO = {item["ticker"]: item for item in INSTRUMENTS if item["ticker"]}
MAX_BODY = 8 * 1024 * 1024


def download(url, params=None, timeout=12, headers=None, limit=MAX_BODY):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MarketDashboard/1.0",
        "Accept": "*/*",
        **(headers or {}),
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError("响应超过大小限制")
    return body


def json_feed(url, params=None):
    return json.loads(download(url, params))


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def positive(value):
    result = number(value)
    return result if result is not None and result > 0 else None


def safe_link(value):
    if not isinstance(value, str) or len(value) > 1600:
        return ""
    url = urllib.parse.urlsplit(value)
    return value if url.scheme == "https" and url.hostname and not url.username else ""


def percent(value, base):
    return round((value / base - 1) * 100, 5) if value is not None and base and base > 0 else None


def clean_text(value, limit=650):
    value = re.sub(r"<[^>]*>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(value)).strip()[:limit]


def quote(item, price, stamp, source, quality, *, prev=None, previous_5d=None, baseline="前收", session=None, end=None, **details):
    return {
        "id": item["id"], "price": price, "time": stamp, "source": source, "quality": quality,
        "previous": prev, "day": percent(price, prev), "fiveDay": percent(price, previous_5d),
        "baseline": baseline, "session": session, "sessionEnd": end, **details,
    }


def parse_spark(data, mapping=None):
    mapping = MARKET_YAHOO if mapping is None else mapping
    for block in data.get("spark", {}).get("result") or []:
        responses = block.get("response") or []
        item = mapping.get(block.get("symbol"))
        if responses and item:
            yield item, responses[0]


def spark_points(response):
    indicator = (response.get("indicators", {}).get("quote") or [{}])[0]
    return [
        (float(t), price)
        for t, value in zip(response.get("timestamp") or [], indicator.get("close") or [])
        if (price := positive(value)) is not None and positive(t) is not None
    ]


def spark_quotes(symbols, five_day, mapping=None):
    body = json_feed(YAHOO, {"symbols": ",".join(symbols), "range": "1d", "interval": "1m"})
    quotes, histories = [], {}
    for item, response in parse_spark(body, mapping):
        meta = response.get("meta") or {}
        points = spark_points(response)
        price = positive(meta.get("regularMarketPrice"))
        stamp = positive(meta.get("regularMarketTime"))
        if not price or not stamp:
            continue
        regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
        start, end = positive(regular.get("start")), positive(regular.get("end"))
        current_session = start if start and end and start <= stamp <= end else None
        prev = positive(meta.get("previousClose")) or positive(meta.get("chartPreviousClose"))
        history = [
            (t + 60, p, current_session) for t, p in points
            if t + 60 <= stamp and (not current_session or t >= current_session)
        ]
        if not current_session and points:
            current_session = points[0][0]
            history = [(t + 60, p, current_session) for t, p in points if t + 60 <= stamp]
        ref = five_day.get(item["id"])
        is_current = start and current_session == start
        contract = None
        if item["kind"] == "期货":
            text = meta.get("shortName") or meta.get("longName") or ""
            contract = next(iter(re.findall(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{2,4}\b", text, re.I)), None)
            current_session = f"{current_session}:{contract}" if current_session and contract else None
            history = []
        quotes.append(quote(
            item, price, stamp, "Yahoo Finance", "reference", prev=prev,
            previous_5d=ref[1] if ref and abs(stamp - ref[0]) < 18 * 3600 else None,
            session=current_session, end=end if is_current else None, contract=contract,
        ))
        histories[item["id"]] = history
    return quotes, histories


def spark_daily_references(symbols, mapping=None):
    body = json_feed(YAHOO, {"symbols": ",".join(symbols), "range": "1mo", "interval": "1d"})
    return {
        item["id"]: (points[-1][0], points[-6][1])
        for item, response in parse_spark(body, mapping)
        if len(points := spark_points(response)) >= 6
    }


def binance_spot(symbols=None, bulk=False):
    symbols = symbols or {code + "USDT": PRICES[code] for code in ("BTC", "ETH", "SOL")}
    params = {"type": "MINI"} if bulk else {"symbols": json.dumps(list(symbols), separators=(",", ":"))}
    rows = json_feed(BINANCE + "/ticker/24hr", params)
    quotes = []
    for row in rows:
        item = symbols.get(row.get("symbol"))
        price, stamp = positive(row.get("lastPrice")), positive(row.get("closeTime"))
        if item and price and stamp:
            quotes.append(quote(
                item, price, stamp / 1000, "Binance 现货", "live",
                prev=positive(row.get("openPrice")), baseline="滚动 24 小时", session="24h",
            ))
    return quotes


def okx_quotes(extra=None):
    codes = {code + "-USDT-SWAP": PRICES[code + "-PERP"] for code in ("BTC", "ETH", "SOL")}
    codes.update(extra or {})
    response = json_feed(OKX + "/tickers", {"instType": "SWAP"})
    if response.get("code") != "0":
        raise ValueError("OKX 返回接口错误")
    quotes = []
    for row in response.get("data") or []:
        item = codes.get(row.get("instId"))
        price, stamp = positive(row.get("last")), positive(row.get("ts"))
        if item and price and stamp:
            quotes.append(quote(
                item, price, stamp / 1000, "OKX 永续", "live",
                prev=positive(row.get("open24h")), baseline="滚动 24 小时", session="24h",
            ))
    return quotes


def binance_daily():
    result = {}
    for code in ("BTC", "ETH", "SOL"):
        bars = json_feed(BINANCE + "/klines", {"symbol": code + "USDT", "interval": "1d", "limit": 7})
        if len(bars) >= 6 and (value := positive(bars[-6][4])):
            result[code] = value
    return result


def classify_title(title, default_topic):
    text = title.casefold()
    if re.search(r"intermeeting|unscheduled rate|emergency rate|emergency liquidity|紧急降息|紧急加息|紧急流动性", text):
        return "利率", "P0", "标题包含非例行利率或紧急流动性行动"
    if re.search(r"shipping disruption|oil supply disruption|strait of hormuz|strikes.{0,20}iran|制裁|停航|供应中断|航运中断|地缘|霍尔木兹", text):
        return "地缘", "P1", "消息涉及供应或运输扰动"
    if re.search(r"consumer price index|producer price index|personal income and outlays|core pce|inflation|通胀|cpi|pce", text):
        return "通胀", "P1", "属于通胀与货币政策观察指标"
    if re.search(r"employment situation|nonfarm|payroll|jobs report|unemployment rate|(?:added|lost|shed)\s+[\d,]+\s+jobs|非农|失业率", text):
        return "就业", "P1", "属于就业与利率路径观察指标"
    if re.search(r"fomc statement|monetary policy decision|bank rate|interest rates?.{0,15}(?:hiked|increased|raised)|利率决议|政策利率", text):
        return "利率", "P1", "央行决议可能改变利率路径预期"
    if re.search(r"petroleum status|inventor|库存|减产|增产|opec", text):
        return "原油", "P1", "供需或库存变化可能影响能源价格"
    if re.search(r"gross domestic product|gdp|purchasing managers|pmi", text):
        return "增长", "P1", "属于增长或景气度观察指标"
    return default_topic, "P2", "常规更新，适合在信息流中跟踪"


def parse_timestamp(value):
    if not value:
        return None
    for parse in (parsedate_to_datetime, lambda text: datetime.fromisoformat(text.replace("Z", "+00:00"))):
        try:
            date = parse(value)
            if date.tzinfo is not None:
                return date.timestamp()
        except (ValueError, TypeError, OverflowError):
            continue
    return None


def rss_news(feed):
    key, name, url, default_topic = feed
    raw = download(url)
    if b"<!ENTITY" in raw.upper() or b"<!DOCTYPE" in raw.upper():
        raise ValueError("不支持带实体声明的资讯源")
    root = ET.fromstring(raw)
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    market = {"ecb": "欧洲", "boe": "英国", "fed": "美国", "bea": "美国", "bls": "美国",
              "sec": "美国", "white_house": "美国", "hkgov": "香港"}.get(key, "")
    rows = []
    for item in (root.findall(".//item") or root.findall(".//entry"))[:100]:
        title = clean_text(item.findtext("title"), 230)
        link_node = item.find("link")
        href = (link_node.get("href") or link_node.text or "").strip() if link_node is not None else ""
        link = safe_link(urllib.parse.urljoin(root.get("{http://www.w3.org/XML/1998/namespace}base", url), href)) if href else ""
        publication_kind = next((key for key in ("pubDate", "date", "published") if item.findtext(key)), "unknown")
        published = parse_timestamp(item.findtext(publication_kind))
        if not title or not link:
            continue
        topic, level, reason = classify_title(title, default_topic)
        rows.append({
            "type": "news", "title": title, "source": name, "link": link, "published": published,
            "updated": parse_timestamp(item.findtext("updated")),
            "publicationKind": publication_kind,
            "sourceKind": "official" if key in OFFICIAL_FEEDS else "media",
            "topic": topic, "market": market, "level": level, "reason": reason,
            "summary": clean_text(item.findtext("description") or item.findtext("summary"), 450),
            "analysis": impact_for(topic, market, title=title),
        })
    if not rows:
        raise ValueError("资讯源未返回可读条目")
    return rows


def binance_announcements():
    url = "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query"
    body = json.loads(download(url, {"type": 1, "pageNo": 1, "pageSize": 15}, timeout=9,
                               headers={"Accept-Language": "zh-CN,zh;q=0.9", "lang": "zh-CN"}))
    entries = {}
    for catalog in (body.get("data") or {}).get("catalogs", []):
        for item in catalog.get("articles") or []:
            identifier = item.get("code", "")
            title = clean_text(item.get("title"), 230)
            released = positive(item.get("releaseDate"))
            if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier) or not title or not released:
                continue
            topic, _, _ = classify_title(title, "加密")
            entries[identifier] = {"type": "news", "title": title, "topic": topic, "market": "加密",
                                   "published": released / 1000, "source": "币安官方公告", "sourceKind": "official",
                                   "summary": "", "link": "https://www.binance.com/zh-CN/support/announcement/detail/" + identifier}
    return list(entries.values())


def eastern(local):
    def sunday(month, count):
        first_weekday = calendar.weekday(local.year, month, 1)
        return 1 + (6 - first_weekday) % 7 + (count - 1) * 7

    summer = datetime(local.year, 3, sunday(3, 2), 2) <= local < datetime(local.year, 11, sunday(11, 1), 2)
    return local.replace(tzinfo=timezone(timedelta(hours=-4 if summer else -5)))


def calendar_entry(title, topic, market, stamp, link, source, precision="time"):
    return {
        "type": "calendar", "title": title, "source": source, "link": link, "scheduled": stamp,
        "precision": precision, "market": market, "topic": topic, "level": "P1",
        "reason": "官方日历中的重点发布", "summary": "页面显示计划时间与关注路径。实际值发布后进入金融数据区。",
        "analysis": impact_for(topic, market),
    }


def parse_bls_calendar(text):
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    rows = []
    for event in re.findall(r"BEGIN:VEVENT\r?\n(.*?)END:VEVENT", unfolded, re.S):
        fields = {}
        for line in event.splitlines():
            key, sep, value = line.partition(":")
            if sep:
                fields[key.split(";")[0]] = (key, value)
        title = fields.get("SUMMARY", ("", ""))[1].replace(r"\,", ",")
        matched = next((
            (name, topic) for key, name, topic in [
                ("Consumer Price Index", "美国 CPI / 核心 CPI", "通胀"),
                ("Employment Situation", "美国就业报告", "就业"),
                ("Producer Price Index", "美国 PPI", "通胀"),
                ("Job Openings", "美国 JOLTS 职位空缺", "就业"),
            ] if key.casefold() in title.casefold()
        ), None)
        spec, value = fields.get("DTSTART", ("", ""))
        if not matched or not value:
            continue
        try:
            local = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
            if value.endswith("Z"):
                when = local.replace(tzinfo=UTC)
            elif "TZID" not in spec or re.search(r"Eastern|America/New_York|US/Eastern", spec, re.I):
                when = eastern(local)
            else:
                continue
        except ValueError:
            continue
        name, topic = matched
        rows.append(calendar_entry(name, topic, "美国", when.timestamp(), "https://www.bls.gov/schedule/", "美国劳工统计局"))
    return rows


def official_calendar():
    rows = parse_bls_calendar(download(BLS).decode("utf-8-sig"))
    if not rows:
        raise ValueError("日历暂未返回重点发布")
    return rows


def seed_calendar():
    file = Path(__file__).with_name("calendar.json")
    with file.open(encoding="utf-8") as handle:
        rows = json.load(handle)
    return [
        calendar_entry(row["title"], row["topic"], row["market"], datetime.fromisoformat(row["when"]).timestamp(),
                       row["link"], row["source"], row.get("precision", "time"))
        for row in rows
    ]


def seed_observations():
    return json.loads(Path(__file__).with_name("observations.json").read_text(encoding="utf-8"))


def fred_data(now):
    ids = list(dict.fromkeys([series for _, _, series, *_ in MACRO if series] + list(FRED_MARKETS.values())))
    start = datetime.fromtimestamp(now, UTC).date() - timedelta(days=760)
    observations = {code: [] for code in ids}
    for offset in range(0, len(ids), 5):
        chunk = ids[offset:offset + 5]
        try:
            body = download(FRED, {"id": ",".join(chunk), "cosd": start.isoformat()}, timeout=20)
            observations.update(parse_fred_download(body, chunk))
        except (OSError, ValueError, zipfile.BadZipFile):
            for code in chunk:
                try:
                    body = download(FRED, {"id": code, "cosd": start.isoformat()}, timeout=12)
                    observations.update(parse_fred_download(body, [code]))
                except (OSError, ValueError, zipfile.BadZipFile):
                    continue
    if not any(observations.values()):
        raise ValueError("FRED 未返回可用观察值")
    return parse_fred(observations)


def parse_fred_download(body, codes):
    if body.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as archive:
                files = [entry for entry in archive.infolist() if entry.filename.lower().endswith(".csv")]
                if sum(entry.file_size for entry in files) > MAX_BODY:
                    raise ValueError("FRED 解压数据超过大小限制")
                contents = [archive.read(entry) for entry in files]
        except (zipfile.BadZipFile, zlib.error, RuntimeError, EOFError) as error:
            raise ValueError("FRED 压缩数据无法读取") from error
    else:
        contents = [body]
    observations = {code: {} for code in codes}
    for content in contents:
        for row in csv.DictReader(io.StringIO(content.decode("utf-8-sig"))):
            date = row.get("observation_date") or row.get("DATE")
            if not date or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                continue
            for code in codes:
                value = number(row.get(code))
                if value is not None:
                    observations[code][date] = value
    if not any(observations.values()):
        raise ValueError("FRED 响应缺少有效日期和数值")
    return {code: sorted(rows.items()) for code, rows in observations.items()}


def parse_fred(observations):
    macro, quotes = [], []
    for code, name, series, transform, unit, topic, _ in MACRO:
        rows = observations.get(series, [])
        values = []
        for index, (date, value) in enumerate(rows):
            if transform != "raw":
                if not index:
                    continue
                previous = rows[index - 1][1]
                value = percent(value, previous) if transform == "mom" else (value - previous) / 10
            if value is not None:
                values.append((date, round(value, 2 if transform == "raw" else 1)))
        if values:
            macro.append({
                "id": code, "value": values[-1][1], "period": values[-1][0], "unit": unit,
                "previous": values[-2][1] if len(values) > 1 else None,
                "series": values[-12:], "source": "FRED 数据观察值", "link": "https://fred.stlouisfed.org/series/" + series,
            })
    for code, series in FRED_MARKETS.items():
        rows = observations.get(series, [])
        if rows:
            date, price = rows[-1]
            stamp = datetime.fromisoformat(date).replace(tzinfo=UTC).timestamp()
            quotes.append(quote(
                PRICES[code], price, stamp, "FRED · " + series, "daily", date=date,
                prev=rows[-2][1] if len(rows) >= 2 else None, previous_5d=rows[-6][1] if len(rows) >= 6 else None,
            ))
    return macro, quotes


def treasury_quotes():
    rows = list(csv.reader(io.StringIO(download(H15).decode("utf-8-sig"))))
    head = next((row for row in rows if row and row[0] == "Time Period"), [])
    result = []
    for code, key in (("US2Y", "RIFLGFCY02_N.B"), ("US10Y", "RIFLGFCY10_N.B")):
        if key not in head:
            continue
        column = head.index(key)
        values = [
            (row[0], value) for row in rows
            if len(row) > column and re.fullmatch(r"\d{4}-\d{2}-\d{2}", row[0])
            and (value := number(row[column])) is not None
        ]
        if values:
            date, price = values[-1]
            result.append(quote(
                PRICES[code], price, datetime.fromisoformat(date).replace(tzinfo=UTC).timestamp(),
                "美联储 H.15", "daily", date=date, prev=values[-2][1] if len(values) >= 2 else None,
                previous_5d=values[-6][1] if len(values) >= 6 else None,
            ))
    return result


def oil_inventory():
    raw = download(EIA_TABLE)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("windows-1252")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or len(rows[0]) < 4 or rows[0][3].strip().lower() != "difference":
        return []
    for row in rows[1:]:
        if len(row) < 4 or not re.search(r"excluding.*\bSPR\b", row[0], re.I):
            continue
        change = number(row[3])
        if change is not None:
            date = datetime.strptime(rows[0][1], "%m/%d/%y").date().isoformat()
            return [{
                "id": "OILSTOCK", "value": round(change * 100, 1), "period": date, "unit": "万桶",
                "previous": None, "source": "EIA 周度石油报告", "link": "https://www.eia.gov/petroleum/supply/weekly/",
            }]
    return []


def us_pce():
    candidates = rss_news(next(feed for feed in FEEDS if feed[0] == "bea"))
    releases = []
    for row in candidates:
        match = re.fullmatch(r"Personal Income and Outlays, ([A-Za-z]+) (\d{4})", row["title"])
        if match and urllib.parse.urlsplit(row["link"]).hostname in {"www.bea.gov", "bea.gov"}:
            date = datetime.strptime(f"{match[1]} {match[2]}", "%B %Y").date().isoformat()
            releases.append((date, row))
    if not releases:
        return []
    date, latest = max(releases, key=lambda item: item[0])
    data = parse_pce_report(download(latest["link"]))
    return [{"id": "PCE", "period": date, "unit": "%", "previous": data["previous"], "value": data["value"],
             "published": latest["published"], "source": "美国经济分析局", "link": latest["link"]}] if data else []


def parse_pce_report(content):
    page = clean_text(content.decode("utf-8"), 220000)
    headline = re.search(
        r"excluding food and energy,\s*the PCE price index\s+(?:also\s+)?(?:(increased|decreased)\s+([\d.]+)\s+percent|(was unchanged))",
        page, re.I,
    )
    if not headline:
        return None
    value = 0 if headline[3] else float(headline[2]) * (-1 if headline[1].lower() == "decreased" else 1)
    prior = re.search(r"PCE price index excluding food and energy\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)", page, re.I)
    previous = float(prior[1]) if prior and abs(float(prior[2]) - value) < 0.001 else None
    total = re.search(r"\bPCE price index\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+PCE price index excluding", page, re.I)
    return {"value": value, "previous": previous, "total": float(total[2]) if total else None,
            "totalPrevious": float(total[1]) if total else None}


def china_statistics():
    base = "https://www.stats.gov.cn/"
    cpi, pmi = {}, {}
    for address in (NBS_RELEASES, base + "sj/zxfbhjd/", NBS_RELEASES + "index_1.html"):
        try:
            page = download(address).decode("utf-8-sig")
        except (OSError, UnicodeError):
            continue
        for href, raw in re.findall(r"""<a\b[^>]*href=["']([^"']+)["'][^>]*>(.*?)</a>""", page, re.S | re.I):
            link = urllib.parse.urljoin(address, href)
            if not link.startswith(base + "sj/"):
                continue
            title = clean_text(raw, 260)
            match = re.search(r"(\d{4})年\s*(\d{1,2})月份?\s*居民消费价格同比(上涨|下降|持平)\s*([\d.]+)?", title)
            if match:
                date = f"{match[1]}-{int(match[2]):02d}-01"
                value = 0 if match[3] == "持平" else number(match[4])
                if value is not None:
                    cpi[date] = ((-value if match[3] == "下降" else value), link)
            match = re.search(r"(\d{4})年\s*(\d{1,2})月\s*中国采购经理指数运行情况", title)
            if match:
                date = f"{match[1]}-{int(match[2]):02d}-01"
                pmi[date] = link
    result = []
    if cpi:
        ordered = sorted(cpi.items())
        date, (value, link) = ordered[-1]
        result.append({
            "id": "CN_CPI", "value": value, "period": date, "unit": "%", "source": "国家统计局",
            "previous": ordered[-2][1][0] if len(ordered) > 1 else None, "link": link,
        })
    if pmi:
        date = max(pmi)
        link = pmi[date]
        try:
            text = clean_text(download(link).decode("utf-8-sig"), 240000)
        except (OSError, UnicodeError):
            text = ""
        values = re.search(r"制造业采购经理指数\s*[（(]PMI[）)]\s*为\s*([\d.]+)\s*%", text)
        if values:
            value = float(values[1])
            prior = re.search(r"比上月\s*(上升|下降)\s*([\d.]+)\s*个百分点", text[values.end():values.end() + 90])
            previous = round(value + float(prior[2]) * (1 if prior[1] == "下降" else -1), 2) if prior else None
            result.append({
                "id": "CN_PMI", "value": value, "period": date, "unit": "点", "source": "国家统计局",
                "previous": previous, "link": link,
            })
    return result


def bls_mirror():
    specs = {
        "CPIAUCSL": "cu/CUSR0000SA0", "CPILFESL": "cu/CUSR0000SA0L1E",
        "PAYEMS": "ce/CES0000000001", "UNRATE": "ln/LNS14000000",
    }
    base = "https://api.db.nomics.world/v22/series/BLS/"
    observations = {}
    failures = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = {pool.submit(json_feed, base + code, {"observations": 1}): series for series, code in specs.items()}
        for task in as_completed(tasks):
            try:
                docs = task.result().get("series", {}).get("docs") or []
            except (OSError, ValueError) as error:
                failures.append(error)
                continue
            if not docs:
                continue
            doc = docs[0]
            observations[tasks[task]] = [
                (period + "-01", value) for period, item in zip(doc.get("period", []), doc.get("value", []))
                if re.fullmatch(r"\d{4}-\d{2}", period) and (value := number(item)) is not None
            ]
    macro, _ = parse_fred(observations)
    for row in macro:
        series = next(item[2] for item in MACRO if item[0] == row["id"])
        row.update(source="美国劳工统计局 · DBnomics 镜像", link="https://db.nomics.world/BLS/" + specs[series])
    if not macro and failures:
        raise failures[0]
    return macro


def parse_bls_release(text, kind, link):
    patterns = {"cpi": r"CONSUMER PRICE INDEX", "jobs": r"(?:THE )?EMPLOYMENT SITUATION"}
    date = re.search(patterns[kind] + r"\s*[-–—]+\s*([A-Za-z]+) (\d{4})", text, re.I)
    if not date:
        return []
    period = datetime.strptime(f"{date[1]} {date[2]}", "%B %Y").date().isoformat()
    date_line = re.search(
        r"(\d{1,2}):(\d{2})\s*([ap]\.m\.)\s*\(ET\)\s+\w+,\s+([A-Za-z]+ \d{1,2}, \d{4})", text, re.I,
    )
    published = None
    if date_line:
        clock = date_line[1] + ":" + date_line[2] + " " + date_line[3].replace(".", "")
        dt = datetime.strptime(date_line[4] + " " + clock, "%B %d, %Y %I:%M %p")
        published = eastern(dt).timestamp()
    content = text[date.end():date.end() + 1800]

    def result(code, value):
        return {
            "id": code, "value": value, "period": period, "source": "美国劳工统计局 · 官方发布",
            "link": link, "published": published,
        }

    rows = []
    if kind == "cpi":
        targets = {
            "CPI": r"Consumer Price Index for All Urban Consumers\s*\(CPI-U\)",
            "CORECPI": r"(?:index for )?all items less food and energy(?: index)?",
        }
        for code, prefix in targets.items():
            match = re.search(
                prefix + r"\s+(?:(increased|rose|decreased|declined|fell)\s+([\d.]+)\s+percent|((?:was |remained )unchanged))",
                content, re.I,
            )
            if match:
                value = 0 if match[3] else float(match[2]) * (-1 if match[1].lower() in {"decreased", "declined", "fell"} else 1)
                rows.append(result(code, value))
    else:
        jobs = re.search(r"nonfarm payroll employment[^.]{0,125}?\(([+-]?[\d,]+)\)", content, re.I)
        if not jobs:
            jobs = re.search(r"nonfarm payroll employment\s+(?:increased|decreased|rose|fell|declined)\s+by\s+([\d,]+)", content, re.I)
        if jobs:
            value = int(jobs[1].replace(",", "")) / 10000
            if re.search(r"decreased|fell|declined", jobs[0], re.I) and value > 0:
                value *= -1
            rows.append(result("NFP", value))
        rate = re.search(r"unemployment rate[^.]{0,48}?(?:\(|\bat\s+|\bwas\s+)([\d.]+)\s*percent", content, re.I)
        if rate:
            rows.append(result("UNRATE", float(rate[1])))
    return rows


def official_bls(kind):
    link = "https://www.bls.gov/news.release/" + ("cpi.nr0.htm" if kind == "cpi" else "empsit.nr0.htm")
    text = clean_text(download(link).decode("utf-8-sig"), 130000)
    return parse_bls_release(text, kind, link)
