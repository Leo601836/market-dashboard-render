import argparse
import json
import mimetypes
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from bridge import ingest
from datetime import datetime
from engine import watch_groups

from candles import CHINA, CSI_INDEXES, PERIODS, CandleCache, candle_end, csi_benchmark, csi_daily, history_coverage, index_reference
from catalog import FEEDS, FRED_MARKETS, MACRO, OFFICIAL_FEEDS
from demo import demo_quotes, seed_demo
from derivatives import hk_structured_quotes, tradier_options
from engine import Dashboard, market_move
from news_chinese import ChineseNews
from notify import Notifications
from official_evidence import source_fact
from providers import (
    binance_announcements, binance_daily, binance_spot, bls_mirror, china_statistics, fred_data, json_feed, positive, quote,
    official_bls, official_calendar, oil_inventory, okx_quotes, percent, rss_news, seed_calendar, seed_observations,
    safe_link, spark_daily_references, spark_quotes,
    treasury_quotes, us_pce,
)
from social_news import SocialNews
from releases import consensus_calendar, official_gdp, official_policy, release_codes
from market_quotes import public_stock_quotes
from symbols import BINANCE_FUTURES, DIRECTORIES, MARKETS


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web" / "v3"
APP_ID = "global-market-dashboard"
VERSION = 6
MAX_POST = 256 * 1024
ASSETS = {
    "/": "index.html", "/style.css": "style.css", "/app.js": "app.js", "/sw.js": "sw.js",
    "/terminal.js": "terminal.js", "/vendor/lightweight-charts.js": "vendor/lightweight-charts.js",
    "/chart-tools.js": "../../miniprogram/chart-tools.js",
    "/vendor/LIGHTWEIGHT-CHARTS-LICENSE.txt": "vendor/LIGHTWEIGHT-CHARTS-LICENSE.txt",
    "/vendor/LIGHTWEIGHT-CHARTS-NOTICE.txt": "vendor/LIGHTWEIGHT-CHARTS-NOTICE.txt",
}


def failure_reason(error):
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, (urllib.error.URLError, TimeoutError, OSError)):
        return "网络、解析或超时"
    return str(error)[:100] if isinstance(error, ValueError) and not isinstance(error, json.JSONDecodeError) else "响应格式或服务异常"


class Workers:
    def __init__(self, dashboard, offline):
        self.dashboard = dashboard
        self.stop = threading.Event()
        self.notifications = Notifications(dashboard, remote_enabled=not offline and dashboard.mode == "live")
        self.five_days = {}
        self.coin_five_days = {}
        self.extra_spot_offset = 0
        self.social = SocialNews()
        self.board_requests = {}
        self.board_attempts = {}
        self.board_points = {}
        self.evidence_attempts = {}
        self.release_attempts = {}
        self.release_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="release")
        self.release_futures = {}
        self.tradier_token = os.getenv("DASHBOARD_TRADIER_TOKEN", "")
        self.jobs = []
        self.news_kicks = {key: threading.Event() for key in [*(feed[0] for feed in FEEDS), "binance_news", "x"]}
        self.news_refresh_time = 0
        now = time.time()
        self.release_started = now
        if dashboard.mode == "demo":
            seed_demo(dashboard, now)
            self.jobs.append(("demo", "模拟回放", 1, lambda: demo_quotes(dashboard, time.time(), now), False))
        else:
            calendar_count = len(rows := seed_calendar())
            dashboard.add_calendar(rows, now)
            dashboard.source("seed_calendar", "官方日历 · 随程序附带", "ok", calendar_count, now=now)
            observations = seed_observations()
            dashboard.add_macro([row for row in observations if row["id"] not in dashboard.macro], now)
            dashboard.source("seed_macro", "官方数据 · 随程序附带", "ok", len(observations), now=now)
            if not offline:
                self.jobs.extend([
                    ("yahoo", "Yahoo Finance 证券与期货参考行情", 75, self.yahoo, True),
                    ("yahoo_daily", "Yahoo Finance 日线比较基准", 1800, self.yahoo_daily, True),
                    ("index_daily", "中证指数公司 · 沪深指数日线", 900, self.index_daily, True),
                    ("binance", "Binance 现货", 1, self.binance, True),
                    ("binance_daily", "Binance 现货日线基准", 1800, self.binance_daily, True),
                    ("binance_extra", "Binance 自选现货", 4, self.extra_binance, True),
                    ("binance_futures", "Binance 自选合约", 10, self.binance_futures, True),
                    ("okx", "OKX USDT 永续", 2, self.okx, True),
                    ("fred", "FRED 经济数据与日频行情", 900, self.fred, True),
                    ("treasury", "美联储 H.15 美债收益率", 900, lambda: self.quotes(treasury_quotes()), True),
                    ("eia_data", "EIA 商业原油库存", 300, lambda: self.macro(oil_inventory()), True),
                    ("bea_data", "美国经济分析局核心 PCE", 300, lambda: self.macro(us_pce()), True),
                    ("bls_data", "美国劳工统计局 CPI / 就业镜像", 900, lambda: self.macro(bls_mirror()), True),
                    ("bls_cpi", "美国劳工统计局 CPI 官方发布", 120, lambda: self.macro(official_bls("cpi")), True),
                    ("bls_jobs", "美国劳工统计局就业官方发布", 120, lambda: self.macro(official_bls("jobs")), True),
                    ("china_data", "国家统计局 CPI 与 PMI", 600, lambda: self.macro(china_statistics()), True),
                    ("calendar", "美国劳工统计局日历", 14400, self.calendar, True),
                    ("consensus_calendar", "市场预期与财经日历", 300, self.consensus_calendar, True),
                    ("release_watch", "公布时点逐秒核对", 1, self.release_watch, False),
                    ("binance_news", "币安官方公告", 70, self.binance_news, True),
                    ("us_option_dir", "纳斯达克期权市场 · 合约目录", 900, self.refresh_us_options, True),
                ])
                for provider, name, url in (
                    ("binance", "币安现货实时推送", "wss://stream.binance.com:443/ws/!miniTicker@arr"),
                    ("binance_futures", "币安 USDT 合约实时推送", "wss://fstream.binance.com/market/ws/!miniTicker@arr"),
                ):
                    self.jobs.append(("stream_" + provider, name, 6,
                                      lambda key=provider, label=name, address=url: self.crypto_stream(key, label, address), False))
                if not self.tradier_token:
                    dashboard.source("tradier", "美股期权 · 授权实时", "off", message="等待券商实时授权或自有实时行情")
                else:
                    self.jobs.append(("tradier_watch", "美股期权自选授权行情", 3, self.watch_tradier, False))
                for feed in FEEDS:
                    self.jobs.append((feed[0], feed[1], 65, lambda item=feed: self.news(item), True))
                for index, url in enumerate(os.getenv("DASHBOARD_EXTRA_RSS", "").split()):
                    if index < 18 and safe_link(url):
                        feed = (f"rss_{index}", urlsplit(url).hostname, url, "综合")
                        self.news_kicks[feed[0]] = threading.Event()
                        self.jobs.append((feed[0], feed[1], 65, lambda item=feed: self.news(item), True))
                for key, name, fetch in DIRECTORIES:
                    self.jobs.append((key, name, 14400, lambda source=key, read=fetch: self.directory(source, read), True))
                for market in dashboard.boards.config:
                    self.jobs.append(("boards_" + market, market + "板块更新", 15,
                                      lambda value=market: self.board_memberships(value), False))
                self.jobs.extend([
                    ("board_benchmarks", "中证概念与行业指数", 1800, self.board_benchmarks, True),
                    ("board_coins", "币安板块成分报价", 60, self.board_coins, True),
                    ("board_stock_ref", "板块部分成分参考行情", 90, self.board_stock_quotes, True),
                    ("board_stock_bulk", "板块股票批量参考行情", 120, self.bulk_board_stocks, True),
                    ("board_view", "当前查看的成分行情", 1, self.board_member_quotes, False),
                    ("board_members_fill", "公开板块成分更新", 1, self.fill_board_members, False),
                ])
                self.board_offset = 0
                if self.social.token and self.social.handles:
                    saved = dashboard.store.load("x_cursor", {})
                    if saved.get("handles") == self.social.handles:
                        self.social.state = saved.get("state", {})
                    self.jobs.append(("x", "X 名人与机构时间线", 60, self.x_news, True))
                else:
                    dashboard.source("x", "X 名人与机构时间线", "off", message="待配置 DASHBOARD_X_BEARER_TOKEN")
            else:
                dashboard.source("offline", "联网数据", "off", message="离线启动")
        self.jobs.append(("maint", "本机告警与存储", 1, self.maintenance, False))
        self.jobs.append(("chinese", "本地中文翻译", .5, self.translate, False))

    def start(self):
        for key, name, interval, run, external in self.jobs:
            if external:
                self.dashboard.source(key, name, "loading", interval=interval)
            thread = threading.Thread(target=self.loop, args=(key, name, interval, run, external), daemon=True)
            thread.start()

    def loop(self, key, name, interval, run, external):
        fails = 0
        while not self.stop.is_set():
            started = time.monotonic()
            try:
                result = run()
                fails = 0
                if external:
                    count, note = result if isinstance(result, tuple) else (result, None)
                    if not count and key not in {"x", "binance_extra", "binance_futures"}:
                        raise ValueError("本轮未取得有效数据")
                    self.dashboard.source(key, name, "partial" if note else "ok", count, note, interval)
            except Exception as error:
                fails += 1
                if external:
                    self.dashboard.source(key, name, "error", message=failure_reason(error), interval=interval)
                else:
                    print(f"{name}异常 {type(error).__name__}", flush=True)
            delay = max(min(interval, 300), min(120, 3 * 2 ** min(fails, 5))) if fails else interval
            wait = max(0.2, delay - (time.monotonic() - started))
            if key in self.news_kicks:
                self.news_kicks[key].wait(wait)
                self.news_kicks[key].clear()
            else:
                self.stop.wait(wait)

    def refresh_news(self):
        with self.dashboard.lock:
            if time.time() - self.news_refresh_time < 5:
                return 0
            self.news_refresh_time = time.time()
            for event in self.news_kicks.values():
                event.set()
            return len(self.news_kicks)

    def quotes(self, rows):
        if not self.stop.is_set():
            return self.dashboard.add_quotes(rows)
        return 0

    def products(self, provider):
        with self.dashboard.lock:
            selected = set(self.dashboard.settings["watch"]) | {
                rule["code"] for rule in self.dashboard.settings["rules"] if rule["enabled"]
            }
            return {
                item["product"]: item for code, item in self.dashboard.tracked.items()
                if item.get("provider") == provider and item.get("product") and code in selected
            }

    def yahoo_symbols(self):
        with self.dashboard.lock:
            mapping = {item["ticker"]: item for item in self.dashboard.instruments.values()
                       if item.get("ticker") and item["id"] not in self.dashboard.tracked}
        mapping.update({item["ticker"]: item for item in self.products("yahoo").values()})
        symbols = list(mapping)
        return mapping, [symbols[i:i + 16] for i in range(0, len(symbols), 16)]

    def yahoo(self):
        count, errors = 0, []
        mapping, batches = self.yahoo_symbols()
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = [pool.submit(spark_quotes, codes, self.five_days, mapping) for codes in batches]
            for future in as_completed(tasks):
                if self.stop.is_set():
                    break
                try:
                    quotes, histories = future.result()
                except Exception as error:
                    errors.append(failure_reason(error))
                    continue
                count += self.dashboard.add_quotes(quotes, histories)
        if not count and errors:
            raise ValueError(errors[0])
        goal = len(mapping)
        return count, f"取得 {count}/{goal} 个标的" if count < goal else None

    def yahoo_daily(self):
        result = {}
        mapping, batches = self.yahoo_symbols()
        for batch in batches:
            if self.stop.is_set():
                break
            result.update(spark_daily_references(batch, mapping))
        self.five_days = result
        return len(result)

    def index_daily(self):
        state = self.dashboard
        count = 0
        for identifier, code in CSI_INDEXES.items():
            try:
                bars = csi_daily(code, 35)
            except (OSError, ValueError, TypeError, KeyError):
                bars = []
            if len(bars) < 6:
                item = state.directory.lookup(identifier, state.instruments)
                saved = CandleCache(offline=True, store=state.store).get(item, "1d", [])
                if saved["source"] == "中证指数公司" and len(saved["bars"]) > len(bars):
                    bars = saved["bars"]
            if len(bars) < 2:
                continue
            latest = bars[-1]
            stamp = candle_end(state.instruments[identifier], latest["time"], "1d")
            if stamp > time.time():
                continue
            previous, five_day = index_reference(bars, stamp)
            daily = quote(state.instruments[identifier], latest["close"], stamp, "中证指数公司", "daily",
                          prev=previous, previous_5d=five_day, baseline="前收",
                          date=datetime.fromtimestamp(stamp, CHINA).date().isoformat())
            with state.lock:
                state.add_quotes([daily])
                current = state.quotes.get(identifier)
                if current and current.get("fiveDay") is None:
                    _, baseline = index_reference(bars, current["time"])
                    change = percent(current["price"], baseline)
                    if change is not None:
                        state.quotes[identifier] = {**current, "fiveDay": change}
                        state.changed("quotes")
            count += 1
        return count

    def binance(self):
        now = time.time()
        rows = [row for row in binance_spot() if 0 < row["time"] <= now + 30]
        for row in rows:
            row["fiveDay"] = percent(row["price"], self.coin_five_days.get(row["id"]))
        self.quotes(rows)
        return len(rows)

    def binance_daily(self):
        self.coin_five_days = binance_daily()
        return len(self.coin_five_days)

    def extra_binance(self):
        products = self.products("binance")
        codes = list(products)
        if not codes:
            return 0
        start = self.extra_spot_offset % len(codes)
        batch = codes[start:start + 18]
        self.extra_spot_offset = 0 if start + 18 >= len(codes) else start + 18
        return self.quotes(binance_spot({code: products[code] for code in batch}))

    def binance_futures(self):
        products = self.products("binance_futures")
        if not products:
            return 0
        result = []
        for row in json_feed(BINANCE_FUTURES + "/ticker/24hr"):
            item = products.get(row.get("symbol"))
            price, stamp = positive(row.get("lastPrice")), positive(row.get("closeTime"))
            if item and price and stamp:
                result.append(quote(item, price, stamp / 1000, "Binance 合约", "live",
                                    prev=positive(row.get("openPrice")), baseline="滚动 24 小时", session=item["id"]))
        return self.quotes(result)

    def okx(self):
        with self.dashboard.lock:
            items = {row["product"]: row for row in self.dashboard.directory.index.values() if row.get("provider") == "okx"}
        rows = okx_quotes(items)
        self.save_board_quotes(rows)
        self.quotes(rows)
        return len(rows)

    def crypto_stream(self, provider, name, url):
        state = self.dashboard
        key = "stream_" + provider
        stream = None
        try:
            import websocket

            stream = websocket.create_connection(url, timeout=8, suppress_origin=True)
            index = None
            status_at = 0
            while not self.stop.is_set():
                rows = json.loads(stream.recv())
                current = state.directory.index
                if current is not index:
                    items = {row["product"]: row for row in current.values() if row.get("provider") == provider}
                    index = current
                if not isinstance(rows, list):
                    continue
                source = "Binance 现货" if provider == "binance" else "Binance 合约"
                quotes = []
                now = time.time()
                for row in rows:
                    item = items.get(row.get("s"))
                    price, stamp = positive(row.get("c")), positive(row.get("E"))
                    if not item or not price or not stamp or not -30 <= now - stamp / 1000 <= 120:
                        continue
                    session = "24h" if provider == "binance" else item["id"]
                    snapshot = quote(item, price, stamp / 1000, source, "live", prev=positive(row.get("o")),
                                     baseline="滚动 24 小时", session=session)
                    if provider == "binance":
                        snapshot["fiveDay"] = percent(price, self.coin_five_days.get(item["id"]))
                    quotes.append(snapshot)
                if quotes:
                    self.save_board_quotes(quotes)
                    self.quotes(quotes)
                    if now - status_at >= 15:
                        state.source(key, name, "ok", len(quotes), interval=1)
                        status_at = now
        except Exception as error:
            if not self.stop.is_set():
                state.source(key, name, "error", message=failure_reason(error), interval=1)
        finally:
            if stream is not None:
                stream.close(timeout=1)

    def fred(self):
        macro, quotes = fred_data(time.time())
        if not self.stop.is_set():
            self.dashboard.add_macro(macro)
            self.dashboard.add_quotes(quotes)
        count = len(macro) + len(quotes)
        expected = sum(bool(row[2]) for row in MACRO) + len(FRED_MARKETS)
        return count, f"取得 {count}/{expected} 项，缺失项保留其他源或缓存" if count < expected else None

    def macro(self, rows):
        if not self.stop.is_set():
            with self.dashboard.lock:
                older = sum(row["period"] < self.dashboard.macro.get(row["id"], {}).get("period", "") for row in rows)
            self.dashboard.add_macro(rows)
            return len(rows), f"{older} 条观察期早于本地数据" if older else None
        return 0

    def news(self, feed):
        rows = rss_news(feed)
        if feed[0] in {"fed", "bea"}:
            rows = self.with_official_evidence(feed[0], rows)
        if not self.stop.is_set():
            self.dashboard.add_news(feed[0], rows, trusted=feed[0] in OFFICIAL_FEEDS)
        return len(rows)

    def with_official_evidence(self, source, rows):
        now = time.time()
        state = self.dashboard
        with state.lock:
            known = dict(state.official_facts)
            for row in state.news.values():
                if row.get("officialFacts") and row.get("link"):
                    known[row["link"]] = row["officialFacts"]
        pending = [row for row in rows if row["link"] not in known and now - self.evidence_attempts.get(row["link"], 0) >= 900][:12]
        def read(row):
            try:
                return row["link"], source_fact(source, row)
            except (OSError, ValueError, TypeError, KeyError):
                return row["link"], None
        if pending:
            with ThreadPoolExecutor(max_workers=3) as pool:
                results = dict(pool.map(read, pending))
            with state.lock:
                self.evidence_attempts.update(dict.fromkeys(results, now))
                known.update({key: value for key, value in results.items() if value})
        return [{**row, "officialFacts": known[row["link"]]} if row["link"] in known else row for row in rows]
    def binance_news(self):
        rows = binance_announcements()
        if not self.stop.is_set():
            self.dashboard.add_news("binance_news", rows)
        return len(rows)

    def x_news(self):
        rows, checkpoint, note = self.social.read()
        if not self.stop.is_set():
            with self.dashboard.lock:
                self.dashboard.add_news("x", rows, trusted=False, notify=bool(self.social.state.get("after")))
                if checkpoint != self.social.state:
                    entries = {"x_cursor": {"state": checkpoint, "handles": self.social.handles}}
                    if "news" in self.dashboard.dirty:
                        entries["news"] = self.dashboard.news
                    self.dashboard.store.save(entries)
                    self.dashboard.dirty.discard("news")
                    self.social.state = checkpoint
        return len(rows), note

    def directory(self, key, fetch):
        rows = fetch()
        if self.stop.is_set():
            return 0
        with self.dashboard.lock:
            old = self.dashboard.directory.index
            count = self.dashboard.directory.update(key, rows)
            if old is not self.dashboard.directory.index:
                self.dashboard.board_changed()
            return count

    def board_memberships(self, market):
        state = self.dashboard
        with state.lock:
            due = state.boards.due(market, time.time())
        if not due:
            return
        results = state.boards.fetch(due)
        if self.stop.is_set():
            return
        with state.lock:
            now = time.time()
            state.boards.apply(market, due, results, now)
            status = state.boards.market_status(market, now)
            state.board_changed()
        incomplete = status["updated"] != status["sources"]
        state.source("boards_" + market, market + "板块归属", "partial" if incomplete else "ok",
                     status["updated"], f"本交易日已核对 {status['updated']}/{status['sources']} 项来源" +
                     ("；失败来源保留上次结果" if incomplete else ""))

    def board_benchmarks(self):
        state = self.dashboard
        with state.lock:
            state.boards.rebuild(state.directory.index)
            codes = sorted({row["indexCode"] for row in state.boards.items.values() if row.get("indexCode")})
        def fetch(code):
            try:
                return code, csi_benchmark(code)
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                return code, None
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = {key: value for key, value in pool.map(fetch, codes) if value}
        if rows and not self.stop.is_set():
            with state.lock:
                state.boards.benchmarks.update(rows)
                state.board_changed()
        return len(rows), "部分指数暂未取到" if len(rows) < len(codes) else None

    def board_coins(self):
        state = self.dashboard
        with state.lock:
            state.boards.rebuild(state.directory.index)
            items = {item["product"]: item for code in self.board_codes({"加密"})
                     if (item := state.directory.index.get(code)) and item.get("provider") == "binance"}
        rows = [row for row in binance_spot(items, bulk=True) if 0 < row["time"] <= time.time() + 30] if items else []
        self.save_board_quotes(rows)
        return len(rows)

    def board_codes(self, markets):
        return sorted({code for row in self.dashboard.boards.items.values()
                       if row["market"] in markets and row["kind"] == "concept" for code in row["priced"]})

    def board_stock_quotes(self):
        state = self.dashboard
        with state.lock:
            state.boards.rebuild(state.directory.index)
            codes = self.board_codes({"A股", "港股", "美股"})
            if not codes:
                return 0
            ordered = sorted(codes, key=lambda code: (code in state.quotes, code))
            start = self.board_offset % len(ordered)
            batch = (ordered[start:] + ordered[:start])[:32]
            self.board_offset += len(batch)
            items = {item["product"]: item for code in batch if (item := state.directory.index.get(code)) and item.get("product")}
        rows = self.read_board_stocks(items)
        self.save_board_quotes(rows)
        return len(rows), f"取得 {len(rows)}/{len(items)} 个标的，缺失报价继续重试" if len(rows) < len(items) else None

    def bulk_board_stocks(self):
        state = self.dashboard
        with state.lock:
            state.boards.rebuild(state.directory.index)
            codes = {code for board in state.boards.items.values() if board["market"] in {"A股", "港股", "美股"} for code in board["priced"]}
            items = [state.directory.index[code] for code in codes]
        rows, expected = public_stock_quotes(items)
        self.save_board_quotes(rows)
        return len(rows), f"取得 {len(rows)}/{expected} 个标的；按来源时间显示参考报价" if len(rows) < expected else None

    @staticmethod
    def read_board_stocks(items):
        rows, history, errors = [], {}, []
        symbols = list(items)
        for offset in range(0, len(symbols), 16):
            try:
                batch, points = spark_quotes(symbols[offset:offset + 16], {}, items)
                rows.extend(batch)
                history.update(points)
            except (OSError, ValueError) as error:
                errors.append(error)
        if not rows and errors:
            raise errors[0]
        for row in rows:
            row["moves"] = {"5m": market_move(history.get(row["id"]), row, 300, "%")}
        return rows

    def request_board_quotes(self, items):
        now = time.time()
        with self.dashboard.lock:
            if len(self.board_attempts) > 800:
                self.board_attempts = {key: stamp for key, stamp in self.board_attempts.items() if now - stamp < 300}
            count = 0
            for item in items:
                provider, code = item.get("provider"), item["id"]
                if provider not in {"yahoo", "binance"} or not item.get("product"):
                    continue
                authorized_option = item.get("kind") == "期权" and self.tradier_token
                ttl = 2 if authorized_option else 45 if provider == "binance" else 90
                if now - (item.get("quote") or {}).get("time", 0) < ttl:
                    continue
                if now - self.board_attempts.get(code, 0) < ttl:
                    continue
                if code not in self.board_requests and len(self.board_requests) < 100:
                    self.board_requests[code] = item
                count += code in self.board_requests
            return count

    def board_member_quotes(self):
        with self.dashboard.lock:
            codes = list(self.board_requests)[:30]
            if not codes:
                return
            items = [self.board_requests.pop(code) for code in codes]
            self.board_attempts.update(dict.fromkeys(codes, time.time()))
        option_items = [row for row in items if row["kind"] == "期权"] if self.tradier_token else []
        hk = [row for row in items if row["market"] == "港股" and row["kind"] in {"权证", "牛熊证"}]
        skipped = {row["id"] for row in option_items + hk}
        stocks = {row["product"]: row for row in items if row["provider"] == "yahoo" and row["id"] not in skipped}
        coins = {row["product"]: row for row in items if row["provider"] == "binance"}
        if hk:
            try:
                fetched = hk_structured_quotes(hk)
                self.save_board_quotes(fetched)
                found = {row["id"] for row in fetched}
                stocks.update({row["product"]: row for row in hk if row["id"] not in found})
            except (OSError, ValueError, TypeError, KeyError):
                stocks.update({row["product"]: row for row in hk})
        if option_items:
            try:
                fetched = tradier_options(option_items, self.tradier_token)
                self.save_board_quotes(fetched)
                self.quotes(fetched)
                self.dashboard.source("tradier", "美股期权 · 授权实时", "ok" if fetched else "partial", len(fetched))
            except (OSError, ValueError, TypeError, KeyError):
                self.dashboard.source("tradier", "美股期权 · 授权实时", "error", message="授权或行情服务未返回可用报价")
        if stocks:
            try:
                self.save_board_quotes(self.read_board_stocks(stocks))
            except (OSError, ValueError, TypeError, KeyError):
                pass
        if coins:
            try:
                self.save_board_quotes(binance_spot(coins))
            except (OSError, ValueError, TypeError, KeyError):
                pass

    def save_board_quotes(self, rows):
        if self.stop.is_set() or not rows:
            return 0
        now = time.time()
        with self.dashboard.lock:
            board_quotes = self.dashboard.boards.board_quotes
            prepared = []
            for incoming in rows:
                row = dict(incoming)
                if row["quality"] == "reference":
                    points = self.board_points.setdefault(row["id"], deque(maxlen=16))
                    if not points or row["time"] > points[-1][0]:
                        points.append((row["time"], row["price"], row.get("session")))
                    if (row.get("moves") or {}).get("5m") is None:
                        row["moves"] = {**(row.get("moves") or {}), "5m": market_move(list(points), row, 300, "%")}
                prepared.append(row)
            updates = {row["id"]: row for row in prepared if board_quotes.get(row["id"]) != row
                       and board_quotes.get(row["id"], {}).get("time", 0) <= row["time"] <= now + 30}
            if updates:
                board_quotes.update(updates)
                self.dashboard.board_changed()
        return len(updates)

    def calendar(self):
        rows = official_calendar()
        if not self.stop.is_set():
            self.dashboard.add_calendar(rows)
        return len(rows)

    def fill_board_members(self):
        with self.dashboard.lock:
            book = self.dashboard.boards
            book.rebuild(self.dashboard.directory.index)
            due = book.member_due(time.time())
        if not due:
            return 0
        results = book.fetch_members(due)
        if not self.stop.is_set():
            with self.dashboard.lock:
                if book.apply_members(results, time.time()):
                    self.dashboard.board_changed()
        return len(results)

    def consensus_calendar(self):
        rows = consensus_calendar()
        if not self.stop.is_set():
            self.dashboard.add_calendar(rows)
        return len(rows)

    def release_watch(self):
        now = time.time()
        pending = self.dashboard.release_tasks(now, self.release_started)
        jobs = {}
        for event in pending:
            for code in release_codes(event):
                if code in {"CPI", "CORECPI"}:
                    jobs["cpi"] = lambda: official_bls("cpi")
                elif code in {"NFP", "UNRATE"}:
                    jobs["jobs"] = lambda: official_bls("jobs")
                elif code == "PCE":
                    jobs["pce"] = us_pce
                elif code == "OILSTOCK":
                    jobs["oil"] = oil_inventory
                elif code == "GDP":
                    jobs["gdp"] = official_gdp
                elif code == "FED_RATE":
                    jobs["fed"] = official_policy
                elif code.startswith("CN_"):
                    jobs["china"] = china_statistics
                else:
                    jobs["fred"] = lambda: fred_data(time.time())[0]
        def run(item):
            key, load = item
            retry = self.release_attempts.get(key, (0, 0))
            started = time.time()
            try:
                rows = load()
                if self.stop.is_set():
                    return
                self.dashboard.add_macro(rows)
                self.release_attempts[key] = (started + 1, 0)
                self.dashboard.source("release_" + key, "公布时点数据核对 · " + key, "ok", len(rows), interval=1)
            except Exception as error:
                if self.stop.is_set():
                    return
                failures = retry[1] + 1
                delay = min(60, 2 ** min(failures, 6)) if isinstance(error, urllib.error.HTTPError) and error.code in {403, 429} else 1
                self.release_attempts[key] = (started + delay, failures)
                self.dashboard.source("release_" + key, "公布时点数据核对 · " + key, "error", message=failure_reason(error), interval=delay)
        self.release_futures = {key: future for key, future in self.release_futures.items() if not future.done()}
        for key, load in jobs.items():
            if key not in self.release_futures and now >= self.release_attempts.get(key, (0, 0))[0]:
                self.release_futures[key] = self.release_pool.submit(run, (key, load))
        return len(pending)

    def refresh_us_options(self):
        count = self.dashboard.option_directory.refresh()
        if not self.stop.is_set():
            with self.dashboard.lock:
                self.dashboard.board_changed()
        return count

    def watch_tradier(self):
        with self.dashboard.lock:
            items = [self.dashboard.instruments[code] for code in self.dashboard.settings["watch"]
                     if self.dashboard.instruments[code]["kind"] == "期权"]
        if items:
            self.request_board_quotes([{**item, "quote": self.dashboard.quotes.get(item["id"])} for item in items[:28]])

    def maintenance(self):
        self.dashboard.calendar_alerts(time.time())
        self.dashboard.flush()
        self.notifications.step(time.time())

    def translate(self):
        chinese = self.dashboard.chinese
        unavailable = chinese.unavailable
        changed = chinese.run()
        if (changed or unavailable != chinese.unavailable) and not self.stop.is_set():
            with self.dashboard.lock:
                for section in ("news", "calendar", "alerts"):
                    self.dashboard.changed(section, persist=False)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, dashboard, stop, offline=False, board_quotes=None, refresh_news=None, host="127.0.0.1"):
        self.dashboard = dashboard
        self.refresh_news = refresh_news
        self.stop = stop
        self.feed_token = os.getenv("DASHBOARD_FEED_TOKEN", "")
        self.candles = CandleCache(offline, dashboard.store)
        self.board_quotes = board_quotes
        super().__init__((host, port), Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def valid_host(self):
        allowed = {"localhost", "127.0.0.1"}
        port = self.server.server_port
        return self.headers.get("Host", "") in allowed | {f"{host}:{port}" for host in allowed}

    def respond(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def result(self, data, status=200):
        self.respond(status, json.dumps(data, ensure_ascii=False, allow_nan=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        if not self.valid_host():
            self.result({"error": "请使用本机访问地址"}, 403)
            return
        try:
            self.get()
        except (BrokenPipeError, ConnectionError, TimeoutError):
            self.close_connection = True
        except ValueError:
            self.result({"error": "请求参数无效"}, 400)

    def get(self):
        url = urlsplit(self.path)
        state = self.server.dashboard
        params = parse_qs(url.query, max_num_fields=10)
        value = lambda name, default="": params.get(name, [default])[0]
        if url.path == "/api/health":
            with state.lock:
                health = {"app": APP_ID, "version": VERSION, "mode": state.mode, "quotes": len(state.quotes), "news": len(state.news),
                          "options": sum(map(len, state.options.values())), "optionContracts": state.option_directory.count, "macro": len(state.macro)}
            self.result(health)
        elif url.path == "/api/frame":
            self.respond(200, state.frame(max(0, int(params.get("since", [0])[0])), params.get("epoch", [""])[0]),
                         "application/json; charset=utf-8")
        elif url.path == "/api/stream":
            self.stream(state)
        elif url.path == "/api/detail":
            detail = state.detail(params.get("kind", [""])[0], params.get("id", [""])[0])
            self.result(detail or {"error": "未找到详情"}, 200 if detail else 404)
        elif url.path == "/api/quote":
            identifier = value("id")[:64]
            with state.lock:
                item = state.directory.lookup(identifier, state.instruments)
                current = state.current_quote(identifier) if item else None
                groups = watch_groups(state.settings)
                selected_group = next((group for group in groups if group["id"] == value("watchGroup")), groups[0])
                watched = identifier in selected_group["codes"]
            if not item:
                self.result({"error": "标的不存在"}, 404)
                return
            if self.server.board_quotes:
                self.server.board_quotes([{**item, "quote": current}])
            self.result({"quote": current, "watched": watched, "time": time.time()})
        elif url.path == "/api/news":
            page, size = self.paging(value)
            stars = int(value("stars", 0))
            if not 0 <= stars <= 5:
                raise ValueError("新闻星级无效")
            self.result(state.news_page(stars, value("topic")[:60], value("kind")[:20],
                                        value("q")[:100].strip().casefold(), page, size))
        elif url.path == "/api/releases":
            page, size = self.paging(value)
            scope = value("scope", "upcoming")
            if scope not in {"upcoming", "all", "past", "today", "future"}:
                raise ValueError("日历时间范围无效")
            self.result(state.release_page(scope, value("q")[:100], page, size))
        elif url.path == "/api/paper":
            item, mode, period, current = self.paper_context(value("id"), value("mode", "live"), value("period", "1d"), value("cursor"))
            with state.lock:
                self.result(state.paper.view(item, mode, period, current["time"], current["close"]))
        elif url.path == "/api/symbols":
            page, size = self.paging(value)
            market = value("market", "A股")
            if market not in MARKETS:
                raise ValueError("市场不在关注范围")
            board, segment = value("board")[:90], value("segment")
            if segment not in {"", "spot", "contract"}:
                raise ValueError("加密细分无效")
            result = state.symbols_page(market, value("group")[:60], value("q")[:100], page, size, value("watch") == "1", board, segment, value("watchGroup")[:32])
            if self.server.board_quotes and (board or market in {"港股", "期权", "加密"}):
                self.server.board_quotes(result["rows"])
            self.result(result)
        elif url.path == "/api/boards":
            market, kind, window = value("market"), value("kind", "concept"), value("window", "day")
            if market not in ("", *MARKETS) or kind not in {"concept", "industry"} or window not in {"day", "5m", "fiveDay"}:
                raise ValueError("板块查询参数无效")
            result = state.board_page(market, kind, window)
            query = value("q")[:100].strip().casefold()
            result["sourceOptions"] = [{"id": key, "name": source} for key, source in sorted({(row["sourceKey"], row["source"].split(" · ")[0]) for row in result["rows"]})]
            result["levels"] = sorted({row["level"] for row in result["rows"] if row.get("level")})
            source, level, coverage = value("source")[:24], value("level"), value("coverage")
            if market == "A股" and not source and any(row["sourceKey"] == "ths" for row in result["rows"]):
                source = "ths"
                result["preferredSource"] = "ths"
            rows = [row for row in result["rows"] if (source in {"", "all"} or row["sourceKey"] == source) and
                    (not level or str(row["level"]) == level) and
                    (coverage != "ranked" or row["ranked"]) and (coverage != "pending" or not row["ranked"]) and
                    (not query or query in (row["name"] + " " + row.get("originalName", "") + " " + row["source"]).casefold())]
            result["total"] = len(rows)
            if "page" in params:
                page, size = self.paging(value)
                rows = rows[(page - 1) * size:page * size]
            result["rows"] = rows
            self.result(result)
        elif url.path == "/api/board-members":
            page, size = self.paging(value)
            window = value("window", "day")
            if window not in {"day", "5m", "fiveDay"}:
                raise ValueError("行情区间无效")
            result = state.board_members_page(value("id")[:90], window, page, min(size, 30))
            if result is None:
                self.result({"error": "没有此板块"}, 404)
                return
            result["queued"] = self.server.board_quotes(result["rows"]) if self.server.board_quotes else 0
            self.result(result)
        elif url.path in {"/api/chart", "/api/drawings"}:
            identifier = value("id")
            with state.lock:
                item = state.directory.lookup(identifier, state.instruments)
                if not item:
                    self.result({"error": "标的不存在"}, 404)
                    return
                if url.path == "/api/drawings":
                    self.result({"drawings": state.drawings.get(identifier, [])})
                    return
                points = list(state.histories.get(identifier, []))
                state.boards.rebuild(state.directory.index)
                labels = state.classifications(item)
            period = value("period", "1d")
            demo = state.mode == "demo"
            before = value("before")
            if before and demo:
                raise ValueError("演示行情没有更早记录")
            if before:
                candles = self.server.candles.older(item, period, int(before), value("source")[:60])
            else:
                candles = self.server.candles.get(item, period, points, demo, cache_first=True)
            coverage = history_coverage(item, period, candles, not demo and not self.server.candles.offline)
            bars = [{**row, "end": candle_end(item, row["time"], period)} for row in candles["bars"]]
            self.result({"symbol": {**item, **labels}, **candles, "bars": bars, "coverage": coverage,
                         "nextClose": bars[-1]["end"] if bars else None, "time": time.time()})
        elif url.path in ASSETS:
            file = WEB / ASSETS[url.path]
            media_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            if media_type in {"text/html", "text/css", "text/javascript", "application/javascript"}:
                media_type += "; charset=utf-8"
            self.respond(200, file.read_bytes(), media_type)
        else:
            self.result({"error": "页面不存在"}, 404)

    @staticmethod
    def paging(value):
        return max(1, min(100000, int(value("page", 1)))), max(1, min(100, int(value("size", 30))))

    def paper_context(self, identifier, mode, period, cursor):
        state = self.server.dashboard
        if mode not in {"live", "replay"}:
            raise ValueError("模拟模式无效")
        if period not in PERIODS:
            raise ValueError("周期无效")
        with state.lock:
            item = state.directory.lookup(identifier, state.instruments)
            points = list(state.histories.get(identifier, []))
        if not item:
            raise ValueError("模拟标的不存在")
        if mode == "live":
            with state.lock:
                latest = state.current_quote(identifier)
            max_age = 120 if item.get("directoryMarket") == "加密" else 4 * 86400
            if (latest and positive(latest.get("price")) and positive(latest.get("time"))
                    and -30 <= time.time() - latest["time"] <= max_age):
                return item, mode, period, {"time": latest["time"], "close": latest["price"]}
        history = self.server.candles.get(item, period, points, state.mode == "demo")
        bars = history["bars"]
        if not bars:
            raise ValueError("当前没有可供模拟的 K 线")
        current = next((row for row in bars if row["time"] == positive(cursor)), None) if mode == "replay" else bars[-1]
        if not current:
            raise ValueError("回放时间超出当前已加载历史，请重新选择")
        if mode == "replay" and candle_end(item, current["time"], period) > time.time():
            raise ValueError("该根 K 线尚未收盘，不能用于历史回放撮合")
        return item, mode, period, current

    def stream(self, state):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.connection.settimeout(6)
        self.close_connection = True
        since, epoch = 0, None
        while not self.server.stop.is_set():
            started = time.monotonic()
            with state.lock:
                frame = state.frame(since, epoch)
                since, epoch = state.revision, state.epoch
            self.wfile.write(b"data: " + frame + b"\n\n")
            self.wfile.flush()
            self.server.stop.wait(max(0, 1 - (time.monotonic() - started)))

    def do_POST(self):
        self.close_connection = True
        origin = self.headers.get("Origin")
        if not self.valid_host() or (origin and origin != "http://" + self.headers.get("Host", "")):
            self.result({"error": "请求来源无效"}, 403)
            return
        if self.headers.get_content_type() != "application/json":
            self.result({"error": "需要 JSON 请求"}, 415)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_POST:
                self.result({"error": "请求大小无效"}, 413)
                return
            self.connection.settimeout(8)
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("请求须为 JSON 对象")
            self.post(urlsplit(self.path).path, body)
        except (BrokenPipeError, ConnectionError, TimeoutError):
            return
        except (UnicodeError, ValueError, TypeError) as error:
            self.result({"error": str(error)[:180]}, 400)

    def post(self, path, body):
        state, now = self.server.dashboard, time.time()
        if path == "/api/paper":
            item, mode, period, current = self.paper_context(body.get("id"), body.get("mode", "live"), body.get("period", "1d"), body.get("cursor"))
            with state.lock:
                self.result(state.paper.order(item, mode, period, current["time"], current["close"], body))
            return
        if path == "/api/refresh-news":
            count = self.server.refresh_news() if self.server.refresh_news else 0
            self.result({"scheduled": count, "time": now})
            return
        if path == "/api/ack":
            identifier = body.get("id")
            if not isinstance(identifier, str) or not state.acknowledge(identifier, now):
                self.result({"error": "未找到该告警"}, 404)
                return
        elif path == "/api/test-alert":
            state.test_alert(now)
        elif path == "/api/settings":
            state.settings_update(body.get("action"), body)
        elif path == "/api/drawings":
            self.result({"drawings": state.edit_drawing(body.get("id"), body)})
            return
        elif path == "/api/ingest":
            token = self.server.feed_token
            auth = self.headers.get("Authorization", "")
            if not token or state.mode != "live" or not secrets.compare_digest(auth.encode(), ("Bearer " + token).encode()):
                self.result({"error": "授权数据入口未开启或令牌无效"}, 403)
                return
            self.result(ingest(state, body, now))
            return
        else:
            self.result({"error": "接口不存在"}, 404)
            return
        self.result({"ok": True})


def existing_dashboard(url, demo):
    try:
        with urllib.request.urlopen(url + "api/health", timeout=2) as response:
            health = json.load(response)
        return health if health.get("app") == APP_ID and (health.get("mode") == "demo") == demo else None
    except (OSError, ValueError):
        return False


def main():
    parser = argparse.ArgumentParser(description="全球金融新闻与预警看板")
    parser.add_argument("--port", type=int)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--state", type=Path)
    args = parser.parse_args()
    port = args.port if args.port is not None else (8788 if args.demo else 8787)
    if not 1 <= port <= 65535:
        parser.error("端口必须在 1–65535")
    url = f"http://127.0.0.1:{port}/"
    current = existing_dashboard(url, args.demo)
    if current:
        if current.get("version") != VERSION:
            raise SystemExit("旧版还在运行。请在旧启动窗口按 Ctrl+C 后再打开新版。")
        print("看板正在运行 " + url, flush=True)
        if args.open:
            webbrowser.open(url)
        return
    path = args.state or ROOT / "data" / "dashboard.sqlite3"
    if not args.demo:
        path.parent.mkdir(parents=True, exist_ok=True)
    assets = Path(os.getenv("DASHBOARD_TRANSLATION_ASSETS", ROOT / "data"))
    chinese = ChineseNews(assets, None if args.demo else path.parent / "news-zh.sqlite3")
    state = Dashboard(":memory:" if args.demo else path, "demo" if args.demo else "live", chinese)
    workers = Workers(state, args.offline)
    try:
        board_quotes = None if args.demo or args.offline else workers.request_board_quotes
        server = Server(port, state, workers.stop, args.offline, board_quotes,
                        workers.refresh_news if not args.offline and not args.demo else None)
    except OSError:
        state.close()
        raise SystemExit(f"端口 {port} 无法使用。请尝试 start.cmd --port 8791")
    print("全球金融新闻与预警看板 " + url, flush=True)
    print("按 Ctrl+C 停止本地后台。", flush=True)
    workers.start()
    if args.open:
        threading.Timer(.25, webbrowser.open, args=[url]).start()
    try:
        with server:
            server.serve_forever(poll_interval=.25)
    except KeyboardInterrupt:
        pass
    finally:
        workers.stop.set()
        workers.release_pool.shutdown(wait=False, cancel_futures=True)
        state.flush()


if __name__ == "__main__":
    main()
