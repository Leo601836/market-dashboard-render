import csv
import io
import json
import re
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor

from catalog import INSTRUMENTS
from providers import BINANCE, download, json_feed


MARKETS = ("A股", "港股", "美股", "加密", "期货", "期权")
SSE_PAGE = "https://www.sse.com.cn/assortment/stock/list/share/"
SSE = "https://query.sse.com.cn/sseQuery/commonQuery.do"
SZSE = "https://www.szse.cn/api/report/ShowReport"
HKEX = "https://www.hkex.com.hk/eng/services/trading/securities/securitieslists/ListOfSecurities.xlsx"
NASDAQ = "https://www.nasdaqtrader.com/dynamic/SymDir/"
SINA_DIRECTORY = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center."
CONNECT_CSV = ("https://www.hkex.com.hk/-/media/HKEX-Market/Mutual-Market/Stock-Connect/"
               "Eligible-Stocks/View-All-Eligible-Securities/SSE_Securities.csv")
BINANCE_FUTURES = "https://fapi.binance.com/fapi/v1"
OKX_PUBLIC = "https://www.okx.com/api/v5/public"


def market_of(item):
    if item["market"] == "加密":
        return "加密"
    if item["kind"] in {"期货", "期权"}:
        return item["kind"]
    return item["market"]


def include_instruments(items):
    return {code: item for code, item in items.items() if supported(item)}


def supported(item):
    market, kind = item.get("market"), item.get("kind")
    if kind == "期权":
        return market in {"美股", "期权"} and item.get("currency") == "USD"
    if market == "加密":
        return kind == "现货" or (kind in {"永续", "交割合约", "期货", "合约"} and item.get("currency") == "USDT"
                                 and item.get("marginAsset", "USDT") == "USDT")
    return market in MARKETS


def decorate(item):
    code, kind = item["id"], item["kind"]
    market = market_of(item)
    group, exchange, product = kind, market, item.get("ticker")
    provider = "yahoo" if product else "local"
    if market == "A股" and kind == "正股":
        if code.endswith(".SS"):
            group, exchange = ("科创板" if code.startswith(("688", "689")) else "沪市主板"), "上交所"
        elif code.endswith(".SZ"):
            group, exchange = ("创业板" if code.startswith(("300", "301")) else "深市主板"), "深交所"
        else:
            group = exchange = "北交所"
    elif market == "港股" and kind == "正股":
        group, exchange = "主板", "香港交易所"
    elif market == "美股":
        if code in {"VIX", "DXY", "US2Y", "US10Y"}:
            group = "风险指标"
        elif kind == "正股":
            group = "主要正股"
    elif market == "期货":
        group = "能源" if code in {"WTI", "BRENT", "NG"} else "金属" if code in {"GOLD", "COPPER"} else "股指" if code in {"ES", "NQ"} else kind
    elif market == "加密" and code in {"BTC", "ETH", "SOL", "BTC-PERP", "ETH-PERP", "SOL-PERP"}:
        if kind == "现货":
            provider, exchange, product = "binance", "Binance", code + "USDT"
        else:
            provider, exchange, product = "okx", "OKX", code.split("-")[0] + "-USDT-SWAP"
    if code in {"US2Y", "US10Y"}:
        provider = "treasury"
    return {"group": group, "exchange": exchange, "provider": provider, "product": product, **item,
            "directoryMarket": market, "code": item.get("code", code)}


def listing(identifier, name, market, kind, currency, ticker, group, exchange, **fields):
    return decorate({
        "id": identifier, "name": name, "market": market, "kind": kind, "currency": currency,
        "ticker": ticker, "group": group, "exchange": exchange, **fields,
    })


def nasdaq_list(filename):
    content = download(NASDAQ + filename, timeout=16).decode("utf-8-sig")
    rows = csv.DictReader(io.StringIO(content), delimiter="|")
    result = []
    reserved = {item["ticker"]: item["id"] for item in INSTRUMENTS if item["market"] == "美股" and item["kind"] in {"正股", "ETF"}}
    for row in rows:
        ticker = (row.get("Symbol") or row.get("CQS Symbol") or row.get("ACT Symbol") or "").strip()
        if row.get("Test Issue") != "N" or not re.fullmatch(r"[A-Z0-9][A-Z0-9.^$-]{0,15}", ticker):
            continue
        name = (row.get("Security Name") or ticker).strip()
        exchange = {"N": "NYSE", "A": "NYSE American", "P": "NYSE Arca", "Z": "Cboe BZX", "V": "IEX", "M": "NYSE Texas"}.get(row.get("Exchange"), "Nasdaq" if filename == "nasdaqlisted.txt" else "其他美股交易所")
        kind = "ETF" if row.get("ETF") == "Y" else "权证" if re.search(r"\bWarrants?\b", name, re.I) else "优先股" if re.search(r"\bPreferred\b", name, re.I) else "正股"
        group = exchange if kind == "正股" else kind
        product = ticker.replace(".", "-")
        result.append(listing(reserved.get(product, "US-" + ticker), name, "美股", kind, "USD", product, group, exchange,
                              code=ticker, listSource="Nasdaq Trader"))
    return result


def xlsx_rows(content):
    with zipfile.ZipFile(io.BytesIO(content)) as book:
        def read(member, limit=26 * 1024 * 1024):
            if book.getinfo(member).file_size > limit:
                raise ValueError("证券目录 XML 过大")
            return book.read(member)

        try:
            shared = [
                "".join(text.text or "" for text in item.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"))
                for item in ET.fromstring(read("xl/sharedStrings.xml"))
            ]
        except KeyError:
            shared = []
        names = sorted(name for name in book.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name))
        if not names:
            raise ValueError("证券目录无工作表")
        root = ET.fromstring(read(names[0]))
        for row in root.findall(".//{*}row"):
            values = {}
            for cell in row.findall("{*}c"):
                column = re.match(r"[A-Z]+", cell.get("r", ""))
                if not column:
                    continue
                value = cell.findtext("{*}v") or cell.findtext("{*}is/{*}t") or ""
                if cell.get("t") == "s" and value:
                    value = shared[int(value)]
                values[column[0]] = value.strip()
            if values:
                yield values


def lookup_columns(row, names):
    return {key: next((column for column, value in row.items() if value.casefold() in targets), None) for key, targets in names.items()}


def szse_list():
    body = download(SZSE, {"SHOWTYPE": "xlsx", "CATALOGID": "1110", "TABKEY": "tab1"},
                    headers={"Referer": "https://www.szse.cn/market/product/stock/list/index.html"}, timeout=18)
    rows = iter(xlsx_rows(body))
    columns = {}
    for row in rows:
        columns = lookup_columns(row, {"code": {"a股代码", "证券代码"}, "name": {"a股简称", "证券简称"}, "industry": {"所属行业", "行业"}})
        if columns.get("code") and columns.get("name"):
            break
    if not columns.get("code"):
        raise ValueError("深交所目录列名变化")
    result = []
    for row in rows:
        raw = row.get(columns["code"], "")
        name = row.get(columns["name"], "")
        if not re.fullmatch(r"\d{1,6}", raw) or not name:
            continue
        code = raw.zfill(6)
        group = "创业板" if code.startswith(("300", "301")) else "深市主板"
        result.append(listing(code + ".SZ", name, "A股", "正股", "CNY", code + ".SZ", group, "深交所",
                              code=code, industry=row.get(columns["industry"], ""), listSource="深交所"))
    return result


def sse_list(stock_type):
    params = {
        "STOCK_TYPE": stock_type, "REG_PROVINCE": "", "CSRC_CODE": "", "STOCK_CODE": "",
        "sqlId": "COMMON_SSE_CP_GPJCTPZ_GPLB_GP_L", "COMPANY_STATUS": "2,4,5,7,8",
        "type": "inParams", "isPagination": "true", "pageHelp.cacheSize": "1",
        "pageHelp.beginPage": "1", "pageHelp.pageSize": "5000", "pageHelp.pageNo": "1", "pageHelp.endPage": "1",
    }
    response = json.loads(download(SSE, params, headers={"Referer": SSE_PAGE}, timeout=18))
    page = response.get("pageHelp") or {}
    rows = response.get("result") or page.get("data") or []
    result = []
    for row in rows:
        code = str(row.get("A_STOCK_CODE") or row.get("SECURITY_CODE_A") or row.get("STOCK_CODE") or "")
        name = row.get("SECURITY_ABBR_A") or row.get("COMPANY_ABBR") or row.get("COMPANY_ABBR_CN") or ""
        if re.fullmatch(r"6\d{5}", code) and name:
            group = "科创板" if code.startswith(("688", "689")) else "沪市主板"
            result.append(listing(code + ".SS", name, "A股", "正股", "CNY", code + ".SS", group, "上交所",
                                  code=code, industry=row.get("CSRC_CODE_DESC") or "", listSource="上交所"))
    return result


def shanghai_connect():
    raw = download(CONNECT_CSV, timeout=16)
    text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    delimiter = "\t" if "\t" in text.splitlines()[0] else ","
    result = []
    for row in csv.reader(io.StringIO(text), delimiter=delimiter):
        if len(row) < 4 or not re.fullmatch(r"[56]\d{5}", row[1].strip()):
            continue
        code, name = row[1].strip(), row[3].strip()
        kind = "ETF" if code.startswith("5") else "正股"
        group = "ETF" if kind == "ETF" else "科创板" if code.startswith(("688", "689")) else "沪市主板"
        result.append(listing(code + ".SS", name, "A股", kind, "CNY", code + ".SS", group, "上交所",
                              code=code, listSource="港交所沪股通目录"))
    return result


def sina_shanghai():
    def rows_for(page):
        return json.loads(download(SINA_DIRECTORY + "getHQNodeData", {
            "page": page, "num": 100, "sort": "symbol", "asc": 1, "node": "sh_a",
        }, timeout=12))

    total = int(json.loads(download(SINA_DIRECTORY + "getHQNodeStockCount", {"node": "sh_a"}, timeout=12)))
    pages = (total + 99) // 100
    if not 1 <= pages <= 40:
        raise ValueError("沪市目录分页数量异常")
    result = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for rows in pool.map(rows_for, range(1, pages + 1)):
            for row in rows:
                code, name = row.get("code", ""), row.get("name", "")
                if re.fullmatch(r"6\d{5}", code) and name:
                    group = "科创板" if code.startswith(("688", "689")) else "沪市主板"
                    result[code] = listing(code + ".SS", name, "A股", "正股", "CNY", code + ".SS", group,
                                           "上交所", code=code, listSource="新浪财经沪市目录")
    if len(result) < total * .92:
        raise ValueError("沪市备用目录未取齐")
    return list(result.values())


def hkex_list():
    rows = iter(xlsx_rows(download(HKEX, timeout=20)))
    columns = {}
    for row in rows:
        columns = lookup_columns(row, {
            "code": {"stock code", "stock code (up to 5 digits)", "股份代號", "證券代號"},
            "name": {"name of securities", "name of securities (english)", "securities name", "股份名稱", "證券名稱"},
            "type": {"category", "security type", "類別"}, "sub": {"sub-category", "sub-category (if applicable)", "子類別"},
            "currency": {"trading currency", "currency", "交易貨幣"},
        })
        if columns.get("code") and columns.get("name"):
            break
    if not columns.get("code") or not columns.get("name"):
        raise ValueError("港交所目录列名变化")
    result = []
    for row in rows:
        raw, name = row.get(columns["code"], ""), row.get(columns["name"], "")
        if not re.fullmatch(r"\d{1,5}", raw) or not name:
            continue
        code = raw.zfill(4)
        if len(code) == 5 and code[0] == "0":
            code = code[1:]
        category = " ".join(row.get(columns[key], "") for key in ("type", "sub")).casefold()
        kind = "正股"
        if "etf" in category or "exchange traded" in category:
            kind = "ETF"
        elif "reit" in category or "real estate" in category:
            kind = "REIT"
        elif "derivative warrant" in category or "衍生權證" in category:
            kind = "权证"
        elif "warrant" in category or "權證" in category:
            kind = "公司权证"
        elif "bull/bear" in category or "cbbc" in category:
            kind = "牛熊证"
        elif "debt" in category or "bond" in category:
            kind = "债券"
        elif "other" in category or not category.strip():
            kind = "其他证券"
        group = ("创业板" if re.search(r"\bgem\b", category) else "主板") if kind == "正股" else kind
        ticker = code + ".HK"
        result.append(listing(ticker, name, "港股", kind, row.get(columns["currency"]) or "—", ticker, group,
                              "香港交易所", code=code, listSource="香港交易所"))
    return result


def binance_symbols(futures=False):
    base = BINANCE_FUTURES if futures else BINANCE
    params = None if futures else {"showPermissionSets": "false"}
    body = json.loads(download(base + "/exchangeInfo", params, timeout=20, limit=32 * 1024 * 1024))
    result = []
    for row in body.get("symbols", []):
        code = row.get("symbol", "")
        if row.get("status") != "TRADING" or not re.fullmatch(r"[A-Z0-9_]{2,35}", code):
            continue
        base, currency = row.get("baseAsset"), row.get("quoteAsset")
        if not base or not currency or (futures and (currency != "USDT" or row.get("marginAsset") != "USDT")):
            continue
        kind = ("永续" if row.get("contractType") == "PERPETUAL" else "交割合约") if futures else "现货"
        identifier = ("BF-" if futures else "BN-") + code
        if not futures and code in {"BTCUSDT", "ETHUSDT", "SOLUSDT"}:
            identifier = base
        result.append(listing(identifier, base + "/" + currency, "加密", kind, currency, None, kind, "Binance",
                              code=code, product=code, baseAsset=base, marginAsset=row.get("marginAsset"),
                              provider="binance_futures" if futures else "binance",
                              listSource="Binance 合约目录" if futures else "Binance 现货目录"))
    return result


def okx_symbols():
    body = json_feed(OKX_PUBLIC + "/instruments", {"instType": "SWAP"})
    result = []
    for row in body.get("data", []):
        code = row.get("instId", "")
        if row.get("state") != "live" or row.get("settleCcy") != "USDT" or not re.fullmatch(r"[A-Z0-9-]+-USDT-SWAP", code):
            continue
        identifier = code.replace("-USDT-SWAP", "-PERP") if code in {"BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP"} else "OKX-" + code
        result.append(listing(identifier, code, "加密", "永续", row.get("settleCcy") or "USD", None, "永续", "OKX",
                              code=code, product=code, baseAsset=code.split("-", 1)[0],
                              provider="okx", listSource="OKX 合约目录"))
    return result


DIRECTORIES = [
    ("sh_connect", "沪股通目录（补充）", shanghai_connect),
    ("sh_sina", "新浪财经沪市备用目录", sina_shanghai),
    ("sse", "上交所主板目录", lambda: sse_list("1")),
    ("star", "上交所科创板目录", lambda: sse_list("8")),
    ("szse", "深交所证券目录", szse_list),
    ("hkex", "港交所证券目录", hkex_list),
    ("nasdaq", "纳斯达克证券目录", lambda: nasdaq_list("nasdaqlisted.txt")),
    ("nasdaq_other", "美股其他交易所目录", lambda: nasdaq_list("otherlisted.txt")),
    ("binance_symbols", "Binance 现货目录", binance_symbols),
    ("binance_futures_symbols", "Binance 合约目录", lambda: binance_symbols(True)),
    ("okx_symbols", "OKX 永续目录", okx_symbols),
]


class MarketDirectory:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.default = {item["id"]: decorate(item) for item in INSTRUMENTS}
        self.sources = {key: store.load("listing_" + key, {}) for key, _, _ in DIRECTORIES}
        self.options = None
        self.index = {}
        self.rebuild()

    def rebuild(self):
        index = dict(self.default)
        for batch in self.sources.values():
            for row in batch.get("rows", []):
                if not supported(row):
                    continue
                base = self.default.get(row["id"])
                index[row["id"]] = {**row, "name": base["name"],
                                    "currency": base["currency"] if row["currency"] == "—" else row["currency"]} if base else row
        self.index = index

    def update(self, key, rows, now=None):
        if not rows:
            raise ValueError("目录没有有效标的")
        now = time.time() if now is None else now
        with self.lock:
            previous = self.sources.get(key, {})
            data = {"rows": rows, "time": now}
            self.store.save({"listing_" + key: data})
            self.sources[key] = data
            if previous.get("rows") != rows:
                self.rebuild()
        return len(rows)

    def lookup(self, code, active):
        row = self.index.get(code)
        if code in active and not row:
            return decorate(active[code])
        if not row and self.options and re.fullmatch(r"[A-Z0-9]{1,6}\d{6}[CP]\d{8}", code):
            return self.options.lookup(code)
        return row

    def search(self, active, quote_rows, watch, market, group, query, page, size, watch_only, members=None, label_match=None, segment=""):
        index = self.index.copy()
        for code, item in active.items():
            if code not in index:
                index[code] = decorate(item)
        totals = dict.fromkeys(MARKETS, 0)
        groups = {}
        rows = []
        query = query.strip().casefold()
        for item in index.values():
            symbol_market = item["directoryMarket"]
            if symbol_market not in totals:
                continue
            totals[symbol_market] += 1
            if market != symbol_market or (watch_only and item["id"] not in watch) or (members is not None and item["id"] not in members):
                continue
            if market == "加密" and segment and (item["kind"] == "现货") != (segment == "spot"):
                continue
            subgroup = item["underlying"] + " 期权" if market == "期权" and item.get("underlying") else item["group"]
            groups[subgroup] = groups.get(subgroup, 0) + 1
            if group and subgroup != group:
                continue
            if query:
                searchable = " ".join(str(item.get(key) or "") for key in ("id", "name", "code", "exchange", "industry", "underlying")).casefold()
                if query not in searchable and not (label_match and label_match(item, query)):
                    continue
            rows.append({**item, "group": subgroup} if subgroup != item["group"] else item)
        watch_order = {code: index for index, code in enumerate(watch)}
        rows.sort(key=lambda item: (watch_order.get(item["id"], len(watch_order)), item["id"] not in self.default, item["code"]))
        end = page * size
        return {
            "market": market, "totals": totals, "groups": groups, "matched": len(rows), "page": page, "size": size,
            "rows": [
                {**item, "watched": item["id"] in watch, "quote": quote_rows.get(item["id"])}
                for item in rows[end - size:end]
            ],
        }
