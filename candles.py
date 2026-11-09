import csv
import io
import json
import math
import threading
import time
from collections import OrderedDict
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from zoneinfo import ZoneInfo
from urllib.parse import quote

from providers import BINANCE, H15, OKX, download, json_feed, number, positive
from symbols import BINANCE_FUTURES


PERIODS = {
    "1m": (60, "1m", "5d", "1m"), "5m": (300, "5m", "1mo", "5m"),
    "15m": (900, "15m", "1mo", "15m"), "1h": (3600, "60m", "6mo", "1H"),
    "1d": (86400, "1d", "5y", "1Dutc"), "1w": (604800, "1wk", "10y", "1Wutc"),
}
HISTORY_LIMIT = 12000
PAGE_LIMIT = 2500
YAHOO_PAGE_DAYS = {"1m": 5, "5m": 28, "15m": 28, "1h": 90, "1d": 1825, "1w": 3650}
CHINA = timezone(timedelta(hours=8))
CSI_INDEXES = {"SSE": "000001", "CSI300": "000300"}
CSI_PERF = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
SINA_CHART = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
CBOE_VIX = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"


def candle_end(item, stamp, period):
    duration = PERIODS[period][0]
    market = item.get("directoryMarket") or item.get("market")
    if market not in {"A股", "港股", "美股", "期权"}:
        return stamp + duration
    location = ZoneInfo("Asia/Shanghai" if market == "A股" else "Asia/Hong_Kong" if market == "港股" else "America/New_York")
    local = datetime.fromtimestamp(stamp, location)
    close_minute = 15 if item["id"] in {"VIX", "US2Y", "US10Y"} else 0
    end = local.replace(hour=15 if market == "A股" else 16, minute=close_minute, second=0, microsecond=0)
    if period == "1w":
        end += timedelta(days=(4 - end.weekday()) % 7)
    if period in {"1d", "1w"}:
        return end.timestamp()
    lunch = local.replace(hour=11 if market == "A股" else 12, minute=30 if market == "A股" else 0, second=0)
    if market in {"A股", "港股"} and local < lunch:
        end = min(end, lunch)
    return min(stamp + duration, end.timestamp())


def bar(stamp, prices, volume=None):
    timestamp = positive(stamp)
    values = [number(value) for value in prices]
    if timestamp is None or timestamp > 4102444800 or any(value is None for value in values):
        return None
    opening, high, low, close = values
    if low > min(opening, close) or high < max(opening, close):
        return None
    return {"time": int(timestamp), "open": opening, "high": high, "low": low, "close": close, "volume": number(volume)}


def normalized(rows, limit=PAGE_LIMIT):
    by_time = {row["time"]: row for row in rows if row is not None}
    return [by_time[stamp] for stamp in sorted(by_time)][-limit:]


def yahoo_history(item, period, host="query2", before=None):
    _, interval, date_range, _ = PERIODS[period]
    product = quote(item["product"], safe="")
    source = f"https://{host}.finance.yahoo.com/v8/finance/chart/" + product
    params = {"interval": interval, "includePrePost": "false"}
    if before is None:
        params["range"] = date_range
    else:
        params.update(period1=max(1, before - YAHOO_PAGE_DAYS[period] * 86400), period2=before)
    body = json.loads(download(source, params, timeout=5.5))
    blocks = body.get("chart", {}).get("result") or []
    if not blocks:
        return []
    result = blocks[0]
    values = (result.get("indicators", {}).get("quote") or [{}])[0]
    prices = [values.get(key) or [] for key in ("open", "high", "low", "close")]
    rows = []
    for i, stamp in enumerate(result.get("timestamp") or []):
        if (before is not None and stamp >= before) or any(i >= len(field) for field in prices):
            continue
        volume = values.get("volume") or []
        rows.append(bar(stamp, [field[i] for field in prices], volume[i] if i < len(volume) else None))
    return normalized(rows)


def csi_daily(code, days, end=None, align_week=False):
    end = end or datetime.now(CHINA).date()
    start = end - timedelta(days=days)
    if align_week:
        start -= timedelta(days=start.weekday())
    payload = json.loads(download(CSI_PERF, {
        "indexCode": code, "startDate": start.strftime("%Y%m%d"), "endDate": end.strftime("%Y%m%d"),
    }, timeout=6))
    rows = []
    for row in payload.get("data") or []:
        if str(row.get("indexCode", "")).zfill(6) != code:
            continue
        try:
            date = datetime.strptime(str(row["tradeDate"]), "%Y%m%d")
        except (KeyError, ValueError):
            continue
        if date.weekday() >= 5 or not start <= date.date() <= end:
            continue
        stamp = date.replace(hour=9, minute=30, tzinfo=CHINA).timestamp()
        rows.append(bar(stamp, [row.get(name) for name in ("open", "high", "low", "close")], row.get("tradingVol")))
    return normalized(rows, 1500)


def csi_history(item, period, before=None):
    code = CSI_INDEXES[item["id"]]
    days = 480 if period == "1d" else 1850
    end = datetime.fromtimestamp(before, CHINA).date() - timedelta(days=1) if before is not None else None
    daily = csi_daily(code, days, end, align_week=period == "1w")
    return group_bars(daily, period) if period == "1w" else daily


def index_reference(bars, stamp):
    day = datetime.fromtimestamp(stamp, CHINA).date()
    previous = [row for row in bars if datetime.fromtimestamp(row["time"], CHINA).date() < day]
    if not previous or (day - datetime.fromtimestamp(previous[-1]["time"], CHINA).date()).days > 10:
        return None, None
    return previous[-1]["close"], previous[-5]["close"] if len(previous) >= 5 else None


def csi_benchmark(code):
    bars = csi_daily(code, 14)
    if len(bars) < 2 or not bars[-2]["close"]:
        return None
    return {"value": round((bars[-1]["close"] / bars[-2]["close"] - 1) * 100, 3),
            "date": datetime.fromtimestamp(bars[-1]["time"], CHINA).date().isoformat()}


def cboe_history(item, period, before=None):
    content = download(CBOE_VIX, timeout=6).decode("utf-8-sig")
    rows = []
    for row in csv.DictReader(io.StringIO(content)):
        try:
            stamp = datetime.strptime(row["DATE"], "%m/%d/%Y").replace(hour=9, minute=30, tzinfo=ZoneInfo("America/New_York")).timestamp()
        except (KeyError, ValueError):
            continue
        if before is None or stamp < before:
            rows.append(bar(stamp, [row.get(field) for field in ("OPEN", "HIGH", "LOW", "CLOSE")]))
    daily = normalized(rows, HISTORY_LIMIT if period == "1w" else PAGE_LIMIT)
    return group_bars(daily, period) if period == "1w" else daily


def china_symbol(item):
    ticker = item.get("product") or ""
    number, sep, exchange = ticker.partition(".")
    if not sep or len(number) != 6 or not number.isdigit() or exchange not in {"SS", "SZ", "BJ"}:
        return None
    return {"SS": "sh", "SZ": "sz", "BJ": "bj"}[exchange] + number


def sina_history(item, period):
    product = china_symbol(item)
    if not product:
        return []
    scale = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "1d": 240, "1w": 240}[period]
    payload = json.loads(download(SINA_CHART, {"symbol": product, "scale": scale, "ma": "no", "datalen": 1000},
                                  timeout=5))
    rows = []
    for row in payload or []:
        try:
            date = datetime.fromisoformat(row["day"])
        except (KeyError, ValueError, TypeError):
            continue
        if date.weekday() >= 5:
            continue
        if scale == 240:
            date = date.replace(hour=9, minute=30)
        else:
            date -= timedelta(minutes=scale)
        rows.append(bar(date.replace(tzinfo=CHINA).timestamp(), [row.get(name) for name in ("open", "high", "low", "close")],
                        row.get("volume")))
    daily = normalized(rows, 1000)
    return group_bars(daily, period) if period == "1w" else daily


def binance_history(item, period, before=None):
    venue = BINANCE_FUTURES if item["provider"] == "binance_futures" else BINANCE
    params = {"symbol": item["product"], "interval": period, "limit": 1000}
    if before is not None:
        params["endTime"] = before * 1000 - 1
    rows = json_feed(venue + "/klines", params)
    return normalized(bar(int(row[0]) / 1000, row[1:5], row[5]) for row in rows if len(row) >= 6)


def okx_history(item, period, endpoint="/candles", before=None):
    params = {"instId": item["product"], "bar": PERIODS[period][3], "limit": 300}
    if before is not None:
        endpoint = "/history-candles"
        params["after"] = before * 1000
    data = json.loads(download(OKX + endpoint, params, timeout=6))
    if data.get("code") not in (None, "0", 0):
        raise ValueError("欧易历史接口未返回有效数据")
    return normalized(bar(int(row[0]) / 1000, row[1:5], row[5]) for row in data.get("data", [])
                      if len(row) >= 6 and (before is None or len(row) > 8 and row[8] == "1"))


def bucket_for(stamp, period):
    if period == "1w":
        return (int(stamp) + 3 * 86400) // 604800 * 604800 - 3 * 86400
    window = PERIODS[period][0]
    return int(stamp) // window * window


def group_bars(rows, period):
    grouped = {}
    for row in rows:
        if row is None:
            continue
        key = bucket_for(row["time"], period)
        current = grouped.get(key)
        if current:
            current["high"] = max(current["high"], row["high"])
            current["low"] = min(current["low"], row["low"])
            current["close"] = row["close"]
            if current["volume"] is not None and row["volume"] is not None:
                current["volume"] += row["volume"]
        else:
            grouped[key] = {**row, "time": key}
    return normalized(grouped.values())


def treasury_history(item, period):
    if period not in {"1d", "1w"}:
        return []
    field = "RIFLGFCY02_N.B" if item["id"] == "US2Y" else "RIFLGFCY10_N.B"
    content = download(H15.replace("lastobs=12", "lastobs=270")).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(content)))
    head = next((row for row in rows if row and row[0] == "Time Period"), [])
    if field not in head:
        return []
    index = head.index(field)
    bars = []
    for row in rows:
        if len(row) <= index or number(row[index]) is None:
            continue
        try:
            stamp = datetime.fromisoformat(row[0]).replace(hour=9, minute=30, tzinfo=ZoneInfo("America/New_York")).timestamp()
        except ValueError:
            continue
        bars.append(bar(stamp, [row[index]] * 4))
    return treasury_bars(bars, period)


def treasury_bars(bars, period):
    if period == "1w":
        weeks = {bucket_for(row["time"], "1w"): row for row in bars}
        bars = [{**row, "time": stamp} for stamp, row in weeks.items()]
    return normalized(bars)


def fred_treasury_history(item, period, before=None):
    if period not in {"1d", "1w"}:
        return []
    code = "DGS2" if item["id"] == "US2Y" else "DGS10"
    zone = ZoneInfo("America/New_York")
    end = datetime.fromtimestamp(before, zone).date() if before is not None else datetime.now(zone).date()
    start = end - timedelta(days=365 * (10 if period == "1d" else 25))
    payload = download("https://fred.stlouisfed.org/graph/fredgraph.csv",
                       {"id": code, "cosd": start.isoformat(), "coed": end.isoformat()}, timeout=6)
    bars = []
    for row in csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))):
        value = number(row.get(code))
        if value is None:
            continue
        try:
            stamp = datetime.fromisoformat(row.get("observation_date") or row.get("DATE") or "")
        except ValueError:
            continue
        timestamp = stamp.replace(hour=9, minute=30, tzinfo=zone).timestamp()
        if before is None or timestamp < before:
            bars.append(bar(timestamp, [value] * 4))
    return treasury_bars(bars, period)


def demo_history(item, period, now):
    seconds = PERIODS[period][0]
    last = bucket_for(now, period)
    salt = int(sha256(item["id"].encode()).hexdigest()[:4], 16) / 999
    base = 26 + salt
    rows = []
    for index in range(150):
        stamp = last - (149 - index) * seconds
        opening = base + math.sin(index / 10 + salt) * 1.8 + index * .019
        close = base + math.sin((index + 1) / 10 + salt) * 1.8 + index * .02 + math.sin(index + salt) * .25
        rows.append(bar(stamp, (opening, max(opening, close) + .22, min(opening, close) - .25, close),
                        8000 + int(abs(math.sin(index * 3)) * 17000)))
    return rows


FETCHERS = {
    "yahoo": (yahoo_history, "Yahoo Finance", "参考 K 线"),
    "binance": (binance_history, "Binance 现货", "交易所 K 线"),
    "binance_futures": (binance_history, "Binance 合约", "交易所 K 线"),
    "okx": (okx_history, "OKX", "交易所 K 线"),
    "treasury": (treasury_history, "美联储 H.15", "日频点位"),
}


def candidate_sources(item, period):
    provider = item.get("provider")
    if provider == "treasury" and period in {"1d", "1w"}:
        return [(fred_treasury_history, "美联储 H.15 · FRED", "日频点位"), FETCHERS["treasury"]]
    if provider == "okx":
        return [FETCHERS["okx"],
                (lambda row, value: okx_history(row, value, "/history-candles"), "OKX 历史接口", "交易所 K 线")]
    if provider != "yahoo":
        return [FETCHERS[provider]] if provider in FETCHERS else []
    sources = []
    if item["id"] in CSI_INDEXES and period in {"1d", "1w"}:
        sources.append((csi_history, "中证指数公司", "官方历史行情"))
    if item["id"] == "VIX" and period in {"1d", "1w"}:
        sources.append((cboe_history, "芝加哥期权交易所", "官方历史行情"))
    index_intraday = item["id"] == "CSI300" and period not in {"1d", "1w"} and china_symbol(item)
    if index_intraday:
        sources.append((sina_history, "新浪财经", "参考 K 线"))
    sources.append(FETCHERS["yahoo"])
    if not index_intraday and item.get("market") == "A股" and china_symbol(item):
        sources.append((sina_history, "新浪财经", "参考 K 线"))
    sources.append((lambda row, value: yahoo_history(row, value, "query1"), "Yahoo Finance 备用", "参考 K 线"))
    if period == "1w":
        sources.append((lambda row, value: group_bars(yahoo_history(row, "1d", "query1"), "1w"),
                        "Yahoo Finance 日线聚合", "参考 K 线"))
    return sources


def minimum_history(item, period):
    if item["kind"] == "指数" and period in {"1d", "1w"}:
        return 12
    return 2


def older_fetcher(item, period, source):
    provider = item.get("provider")
    if provider == "treasury" and source == "美联储 H.15 · FRED" and period in {"1d", "1w"}:
        return fred_treasury_history
    if provider in {"binance", "binance_futures"} and source == FETCHERS[provider][1]:
        return binance_history
    if provider == "okx" and source in {"OKX", "OKX 历史接口"}:
        return lambda item, period, before: okx_history(item, period, before=before)
    if provider == "yahoo":
        if source == "中证指数公司" and item["id"] in CSI_INDEXES and period in {"1d", "1w"}:
            return csi_history
        if source == "芝加哥期权交易所" and item["id"] == "VIX" and period in {"1d", "1w"}:
            return cboe_history
        if source in {"Yahoo Finance", "Yahoo Finance 备用"}:
            host = "query1" if source == "Yahoo Finance 备用" else "query2"
            return lambda item, period, before: yahoo_history(item, period, host, before)
    return None


def history_coverage(item, period, result, enabled=True):
    rows = result["bars"]
    duration = PERIODS[period][0]
    provider = item.get("provider")
    holes = (sum(1 for a, b in zip(rows, rows[1:]) if b["time"] - a["time"] > duration)
             if provider in {"binance", "binance_futures", "okx"} else None)
    return {"from": rows[0]["time"] if rows else None, "to": rows[-1]["time"] if rows else None,
            "count": len(rows), "gaps": holes,
            "canLoadOlder": bool(enabled and rows and len(rows) < HISTORY_LIMIT and
                                 older_fetcher(item, period, result["source"]))}


def merge_history(previous, current):
    if current["source"].startswith("Yahoo Finance"):
        old = {row["time"]: row for row in previous["bars"][:-1]}
        ratios = [row["close"] / old[row["time"]]["close"] for row in current["bars"][:-1]
                  if row["time"] in old and old[row["time"]]["close"] > 0 and row["close"] > 0]
        if len(ratios) >= 3 and abs(ratios[-1] - 1) > .02 and all(abs(ratio / ratios[-1] - 1) < .005 for ratio in ratios[-3:]):
            return {**current, "message": "来源重算了历史价格，请重新读取更早区段"}
    return {**current, "bars": normalized([*previous["bars"], *current["bars"]], HISTORY_LIMIT)}


class CandleCache:
    def __init__(self, offline=False, store=None):
        self.offline = offline
        self.store = store
        self.lock = threading.Lock()
        self.data = OrderedDict()
        self.refreshing = set()
        self.older_slots = threading.BoundedSemaphore(2)

    @staticmethod
    def keys(item, period):
        key = (item["id"], item.get("provider"), item.get("product"), period)
        return key, "chart3_" + sha256(str(key).encode()).hexdigest()

    def save(self, key, storage_key, result, minimum, prepend=False):
        with self.lock:
            previous = self.data.get(key)
            if prepend and previous and previous["source"] != result["source"]:
                raise ValueError("当前来源已更新，请重新读取图表")
            if previous and previous["source"] == result["source"]:
                first, last = (result, previous) if prepend else (previous, result)
                result = merge_history(first, last)
                if prepend and result.get("message") == last.get("message"):
                    result["message"] = None
            self.data[key] = result
            self.data.move_to_end(key)
            while len(self.data) > 70 or sum(len(view["bars"]) for view in self.data.values()) > 90000:
                self.data.popitem(last=False)
            if self.store and (prepend or key[-1] in {"1d", "1w"}) and len(result["bars"]) >= minimum:
                self.store.save({storage_key: result})
        return result

    def older(self, item, period, before, source):
        if period not in PERIODS or not 0 < before < 4102444800:
            raise ValueError("历史时间或周期无效")
        fetch = older_fetcher(item, period, source)
        if self.offline or not fetch:
            raise ValueError("当前来源未提供更早历史")
        key, storage_key = self.keys(item, period)
        with self.lock:
            base = self.data.get(key)
        if base is None and self.store:
            base = self.store.load(storage_key, None)
        if not base or base["source"] != source:
            raise ValueError("当前来源已更新，请重新读取图表")
        if len(base["bars"]) >= HISTORY_LIMIT:
            return {**base, "message": "已达到单图保留上限"}
        if base["bars"] and base["bars"][0]["time"] < before:
            return base
        if not self.older_slots.acquire(blocking=False):
            raise ValueError("历史行情正在读取，请稍后重试")
        try:
            bars = [row for row in fetch(item, period, before) if row["time"] < before]
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            raise ValueError("本次未能读取更早历史，请稍后重试") from None
        finally:
            self.older_slots.release()
        if not bars:
            return {**base, "message": "该来源本次没有返回更早的 K 线"}
        # Retain the existing latest bars and use only the older rows that fit.
        bars = normalized(bars, HISTORY_LIMIT - len(base["bars"]))
        return self.save(key, storage_key, {**base, "bars": [*bars, *base["bars"]], "message": None},
                         minimum_history(item, period), prepend=True)

    def get(self, item, period, points, demo=False, cache_first=False):
        if period not in PERIODS:
            raise ValueError("周期无效")
        provider = item.get("provider")
        now = time.time()
        if demo:
            return {"bars": demo_history(item, period, now), "source": "演示回放", "quality": "模拟行情", "updated": now}
        if provider == "treasury" and period not in {"1d", "1w"}:
            return {"bars": [], "source": "美联储 H.15", "quality": "来源只发布日频", "updated": now,
                    "message": "此收益率只发布日频点位。可切换日 K 或周 K 查看。"}
        sources = candidate_sources(item, period)
        cache_key, storage_key = self.keys(item, period)
        ttl = 25 if provider in {"binance", "binance_futures", "okx"} else 65
        minimum = minimum_history(item, period)
        with self.lock:
            cached = self.data.get(cache_key)
        if cached and now - cached["updated"] < ttl:
            return cached
        saved = self.store.load(storage_key, None) if self.store else None
        previous = max((item for item in (cached, saved) if item and len(item["bars"]) >= minimum),
                       key=lambda item: item["updated"], default=None)
        if cache_first and previous and sources and not self.offline:
            with self.lock:
                if cache_key not in self.refreshing and len(self.refreshing) < 2:
                    self.refreshing.add(cache_key)
                    def refresh():
                        try:
                            self.get(item, period, points)
                        finally:
                            with self.lock:
                                self.refreshing.discard(cache_key)
                    threading.Thread(target=refresh, daemon=True).start()
            return {**previous, "quality": "历史缓存", "message": "先显示已保存历史，行情源正在核对更新"}
        if not sources or self.offline:
            if previous:
                return {**previous, "quality": "历史缓存", "message": "当前使用最近一次取得的完整历史序列"}
            bars = group_bars((bar(stamp, [value] * 4) for stamp, value, _ in points), period)
            return {"bars": bars, "source": "本机累计报价", "quality": "本地样本", "updated": now,
                    "message": None if bars else "当前没有可用的该品种 K 线"}
        best = None
        result = None
        goal = {"1m": 180, "5m": 120, "15m": 100, "1h": 100, "1d": 80, "1w": 30}[period]
        for fetch, name, quality in sources:
            try:
                bars = fetch(item, period)
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                continue
            view = {"bars": bars, "source": name, "quality": quality, "updated": time.time(), "message": None}
            if len(bars) >= minimum and (not result or
                    len(bars) > len(result["bars"]) and bars[-1]["time"] >= result["bars"][-1]["time"] - PERIODS[period][0]):
                result = view
            if result and len(result["bars"]) >= goal:
                break
            if bars and (not best or len(bars) > len(best["bars"])):
                best = view
        if not result and previous:
            return {**previous, "quality": "历史缓存", "message": "本轮历史不足，显示最近一次完整历史"}
        if not result and best:
            result = {**best, "quality": "历史数据不足",
                      "message": f"本轮只取得 {len(best['bars'])} 根，暂不视为完整历史"}
        if not result:
            result = {"bars": [], "source": sources[0][1], "quality": "暂无数据", "updated": time.time(),
                      "message": "当前来源未提供可用的该品种和周期历史"}
        if previous and previous["source"] == result["source"]:
            result = merge_history(previous, result)
        elif previous and len(previous["bars"]) > len(result["bars"]) and (
                not result["bars"] or previous["bars"][-1]["time"] >= result["bars"][-1]["time"]):
            result = {**previous, "updated": now, "quality": "历史缓存", "message": "保留覆盖更长的同标的历史"}
        return self.save(cache_key, storage_key, result, minimum)
