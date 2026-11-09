import csv
import io
import json
import re
import sys
from hashlib import sha256
from collections import defaultdict
from datetime import date, datetime
from functools import partial
from urllib.parse import urljoin

from catalog import INSTRUMENTS
from providers import download, number, percent
from symbols import lookup_columns, xlsx_rows


CSI_FILES = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/closeweight/"
CNI_INDUSTRY = "https://www.cnindex.com.cn/zh_information/data_resource/fljg/"
IWV = "https://www.ishares.com/us/products/239714/ishares-russell-3000-etf"
BINANCE_CATEGORIES = "https://www.binance.com/bapi/asset/v2/public/asset-service/product/get-products"
BINANCE_PAGE = "https://www.binance.com/en/markets/overview"
CME = "https://www.cmegroup.com/trading-hours.html"
ICE = "https://www.ice.com/products/219/Brent-Crude-Oil-Futures"
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
           "Accept": "*/*"}

THEMES_A = {
    "931071": ("人工智能", "人工智能"), "931865": ("半导体", "半导"),
    "930997": ("新能源汽车", "新能源车"), "931151": ("光伏产业", "光伏"),
    "931079": ("5G 通信", "5G通信"), "930902": ("大数据", "数据"),
    "399967": ("国防军工", "军工"), "931152": ("创新药", "创新药"),
    "932438": ("机器人 · 双创", "机器人"), "H30590": ("机器人", "机器人"),
    "930851": ("云计算与大数据", "云计算"), "399997": ("白酒", "白酒"),
    "000922": ("高股息", "红利"),
}
THEMES_HK = {
    "931637": ("互联网", "互联网"), "931250": ("创新药", "创新药"),
    "931573": ("科技", "科技"), "931027": ("大消费", "消费"),
    "931024": ("非银行金融", "非银"), "931233": ("央企高股息", "红利"),
}
HK_INDUSTRIES = {
    "930960": ("能源", "能源"), "930961": ("材料", "材料"), "930962": ("工业", "工业"),
    "930964": ("主要消费", "消费"), "930965": ("医药卫生", "医药"),
    "930966": ("金融", "金融"), "930967": ("信息技术", "信息"), "930968": ("通信服务", "通信"),
    "930969": ("公用事业", "公用"),
}
US_THEMES = {
    "SOXX": ("半导体", "239705/ishares-semiconductor-etf"),
    "ARTY": ("人工智能", "297905/ishares-future-ai-tech-etf"),
    "ITA": ("航空航天与国防", "239502/ishares-us-aerospace-defense-etf"),
    "ICLN": ("清洁能源", "239738/ishares-global-clean-energy-etf"),
    "IBB": ("生物科技", "239699/ishares-biotechnology-etf"),
    "IHAK": ("网络安全", "307352/ishares-cybersecurity-and-tech-etf"),
}
US_SECTORS = {
    "Materials": "基础材料", "Consumer Discretionary": "非必需消费",
    "Consumer Staples": "必需消费", "Energy": "能源", "Financials": "金融",
    "Health Care": "医疗保健", "Industrials": "工业",
    "Real Estate": "房地产", "Information Technology": "科技", "Communication": "通信",
    "Communication Services": "通信",
    "Utilities": "公用事业",
}
COIN_TAGS = {
    "Layer1_Layer2": ("第一层与第二层网络", "公链与扩容"),
    "pos": ("权益证明", None), "BSC": ("币安智能链生态", None),
    "Solana": ("索拉纳生态", None), "defi": ("去中心化金融", "去中心化金融"),
    "Infrastructure": ("基础设施", "协议与基础设施"), "AI": ("人工智能", "人工智能与数据"),
    "Meme": ("模因币", "社群代币"), "RWA": ("现实资产代币化", "现实资产代币化"),
    "Gaming": ("区块链游戏", "区块链游戏"), "NFT": ("非同质化代币", "数字藏品"),
    "Payments": ("支付", "支付与结算"), "storage-zone": ("去中心化存储", "数据存储"),
    "stablecoin": ("稳定币", "稳定币"), "fan_token": ("粉丝代币", "粉丝代币"),
    "mining-zone": ("挖矿", None), "bStocks": ("代币化股票", "代币化证券"),
    "tCommodities": ("代币化商品", "代币化商品"),
    "HODLer": ("持币者空投", None), "Launchpad": ("币安发行平台", None),
    "Launchpool": ("币安新币挖矿", None), "Megadrop": ("币安大额空投", None),
    "Monitoring": ("监控标签", None), "Seed": ("种子标签", None),
    "innovation-zone": ("创新区", None), "newListing": ("新上线币种", None),
}


def fetch(url, params=None, *, referer=None, limit=12_000_000):
    headers = {**BROWSER, "Referer": referer or url}
    return download(url, params, timeout=12, headers=headers, limit=limit)


def group(identifier, name, market, kind, source, link, members, *, as_of=None, details=None):
    return {
        "id": identifier, "name": name, "market": market, "kind": kind, "source": source, "link": link,
        "members": sorted(set(members)), "asOf": as_of, "details": details or {},
    }


def equity_code(raw, exchange):
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    code = str(raw).strip().split(".")[0]
    if not code.isdecimal():
        return None
    if any(key in exchange for key in ("香港", "Hong Kong")) and len(code) <= 5:
        return str(int(code)).zfill(4) + ".HK"
    if any(key in exchange for key in ("上海", "Shanghai", "上交所")) and len(code) <= 6:
        return code.zfill(6) + ".SS"
    if any(key in exchange for key in ("深圳", "Shenzhen", "深交所")) and len(code) <= 6:
        return code.zfill(6) + ".SZ"
    if any(key in exchange for key in ("北京", "Beijing", "北交所")) and len(code) <= 6:
        return code.zfill(6) + ".BJ"
    return None


def csi_board(market, index, name, expected, runtime, kind="concept"):
    if runtime.is_dir() and str(runtime) not in sys.path:
        sys.path.insert(0, str(runtime))
    import xlrd

    content = fetch(CSI_FILES + index + "closeweight.xls", referer="https://www.csindex.com.cn/")
    sheet = xlrd.open_workbook(file_contents=content).sheet_by_index(0)
    if sheet.nrows < 3 or "指数代码" not in sheet.cell_value(0, 1) or "成份券代码" not in sheet.cell_value(0, 4):
        raise ValueError("中证成分工作簿结构变化")
    dates, members = set(), set()
    for i in range(1, sheet.nrows):
        row = sheet.row_values(i)
        if str(row[1]).strip() != index or (expected and expected not in row[2]):
            continue
        code = equity_code(row[4], row[7])
        if code and ((market == "港股") == code.endswith(".HK")):
            members.add(code)
            stamp = str(row[0]).strip()
            if re.fullmatch(r"\d{8}", stamp):
                dates.add(stamp[:4] + "-" + stamp[4:6] + "-" + stamp[6:])
    if not members or len(dates) != 1:
        raise ValueError("中证成分代码、市场或日期未通过核对")
    if name is None:
        name = str(sheet.cell_value(1, 2)).replace("港股通", "").replace("综合", "").strip()
    row = group("csi-" + index, name, market, kind, "中证指数 · 指数成分",
                "https://www.csindex.com.cn/zh-CN/indices/index-detail/" + index, members, as_of=dates.pop())
    row["indexCode"] = index
    return [row]


def us_code(value):
    return str(value or "").strip().upper().replace("/", ".").replace("-", ".")


def us_industries():
    data, headers, as_of = holdings(IWV)
    sectors = defaultdict(set)
    for row in data:
        if not equity_holding(row, headers):
            continue
        symbol, sector = us_code(row[0]), row[headers.index("Sector")]
        if re.fullmatch(r"[A-Z0-9.]{1,15}", symbol) and sector in US_SECTORS:
            sectors[US_SECTORS[sector]].add(symbol)
    if sum(map(len, sectors.values())) < 1500:
        raise ValueError("罗素 3000 基金持仓数据未取齐")
    return [
        group("iwv-" + str(index), name, "美股", "industry", "贝莱德 · 罗素 3000 基金持仓行业",
              IWV, sectors[name], as_of=as_of) for index, name in enumerate(sorted(sectors))
    ]


def holdings(url):
    lines = fetch(url + "/latest-holdings.csv").decode("utf-8-sig").splitlines()
    rows = list(csv.reader(lines))
    headers = next((i for i, row in enumerate(rows) if row and row[0].strip() == "Ticker"), None)
    if headers is None:
        raise ValueError("基金持仓文件列名不符")
    label = next((row[1] for row in rows[:headers] if len(row) >= 2 and row[0] == "Fund Holdings as of"), None)
    as_of = datetime.strptime(label, "%b %d, %Y").date().isoformat() if label else None
    return rows[headers + 1:], rows[headers], as_of


def equity_holding(row, headers):
    exchange, kind = headers.index("Exchange"), headers.index("Asset Class")
    return len(row) > max(exchange, kind) and row[kind] == "Equity" and row[exchange].upper() in {
        "NYSE", "NASDAQ", "NYSE AMERICAN", "CBOE BZX", "NYSE ARCA", "NYSE TEXAS"
    }


def ishares_theme(ticker, name, path):
    url = "https://www.ishares.com/us/products/" + path
    data, headers, as_of = holdings(url)
    members = [us_code(row[0]) for row in data if equity_holding(row, headers)
               and re.fullmatch(r"[A-Z0-9.]{1,15}", us_code(row[0]))]
    if len(members) < 4:
        raise ValueError("基金持仓未取得足够美股正股")
    return [group("ishares-" + ticker.lower(), name, "美股", "concept", "贝莱德 · 基金持仓", url, members, as_of=as_of)]


def cn_industries():
    html = fetch(CNI_INDUSTRY).decode("utf-8")
    matches = re.findall(r"dataInfoRequestUrl\('(\./\d{6}/P0(\d{8})\d+\.xlsx)'\)", html)
    if not matches:
        raise ValueError("国证分类下载入口变化")
    relative, stamp = max(matches, key=lambda row: row[1])
    url = urljoin(CNI_INDUSTRY, relative)
    as_of = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:])).isoformat()
    return parse_cn_industries(fetch(url), url, as_of)


def parse_cn_industries(content, url, as_of):
    rows = iter(xlsx_rows(content))
    columns = lookup_columns(next(rows, {}), {
        "symbol": {"证券代码"}, "sector": {"一级行业名称"}, "sector_id": {"一级行业编码"},
        "level2": {"二级行业名称"}, "level3": {"三级行业名称"}, "level4": {"四级行业名称"},
    })
    if not all(columns.values()):
        raise ValueError("国证行业工作簿列名变化")
    sectors = defaultdict(dict)
    for row in rows:
        symbol = row.get(columns["symbol"], "").strip()
        sector, identifier = (row.get(columns[field], "").strip() for field in ("sector", "sector_id"))
        if not re.fullmatch(r"\d{6}", symbol) or not sector or not re.fullmatch(r"C\d{2}", identifier):
            continue
        details = [row.get(columns[level], "").strip() for level in ("level2", "level3", "level4")]
        sectors[identifier, sector][symbol] = " / ".join(dict.fromkeys(item for item in details if item and item != sector))
        for level, name in enumerate(details, 2):
            if name and name != sector:
                key = identifier + "-l" + str(level) + "-" + sha256((sector + "/" + "/".join(details[:level - 1])).encode()).hexdigest()[:10]
                sectors[key, name][symbol] = " / ".join(item for item in [sector, *details] if item)
    if len({symbol for members in sectors.values() for symbol in members}) < 4000:
        raise ValueError("国证分类记录少于完整下载预期")
    return [
        group("cni-" + identifier.lower(), sector, "A股", "industry", "国证指数 · 上市公司行业",
              url, members, as_of=as_of, details=members)
        for (identifier, sector), members in sectors.items()
    ]


def nasdaq_industries():
    link = "https://api.nasdaq.com/api/screener/stocks"
    data = json.loads(fetch(link, {"download": "true", "limit": 20000}, referer="https://www.nasdaq.com/market-activity/stocks/screener"))
    rows = (data.get("data") or {}).get("rows") or []
    if len(rows) < 3000:
        raise ValueError("纳斯达克全市场分类数据未取齐")
    groups = defaultdict(set)
    for row in rows:
        symbol = us_code(row.get("symbol"))
        if not re.fullmatch(r"[A-Z0-9.]{1,15}", symbol):
            continue
        for level in ("sector", "industry"):
            name = (row.get(level) or "").strip()
            if name:
                groups[level, name].add(symbol)
    return [group("nasdaq-" + level + "-" + sha256(name.encode()).hexdigest()[:12],
                  US_SECTORS.get(name, {"Finance": "金融", "Consumer Services": "消费服务", "Technology": "科技", "Basic Materials": "基础材料", "Miscellaneous": "综合"}.get(name, name)),
                  "美股", "industry", "纳斯达克 · " + ("行业大类" if level == "sector" else "细分行业"),
                  "https://www.nasdaq.com/market-activity/stocks/screener", members)
            for (level, name), members in groups.items()]


def coin_boards():
    body = json.loads(fetch(BINANCE_CATEGORIES, {"includeEtf": "true"}, referer=BINANCE_PAGE))
    tags = defaultdict(set)
    if len(body.get("data") or []) < 100:
        raise ValueError("币安分类目录未取齐")
    for row in body["data"]:
        base = row.get("b")
        if not isinstance(base, str) or not re.fullmatch(r"[A-Z0-9_]{1,25}", base):
            continue
        for tag in row.get("tags") or []:
            if isinstance(tag, str) and tag.strip() and len(tag) <= 60:
                tags[tag].add(base)
    if len(tags) < 8:
        raise ValueError("币安分类标签字段缺失")
    return [
        group("binance-" + tag.lower() + ("-industry" if kind == "industry" else ""), name, "加密", kind,
              "币安市场标签" if kind == "concept" else "由币安市场标签归类", BINANCE_PAGE, tags[tag])
        for tag in sorted(tags) for names in [COIN_TAGS.get(tag, (tag, None))]
        for kind, name in zip(("concept", "industry"), names) if name
    ]


def futures_boards(ice=False):
    by_kind = [
        ("concept", "布伦特原油", "BRENT"),
        ("industry", "能源 · 布伦特", "BRENT"),
    ] if ice else [
        ("concept", "原油与天然气", "WTI NG"), ("concept", "贵金属", "GOLD"),
        ("concept", "工业金属", "COPPER"), ("concept", "美股指数", "ES NQ"),
        ("industry", "能源 · 芝商所", "WTI NG"), ("industry", "金属", "GOLD COPPER"),
        ("industry", "股指", "ES NQ"),
    ]
    return [
        group(("ice-" if ice else "cme-") + kind + "-" + codes.split()[0].lower(), name, "期货", kind,
              "洲际交易所 · 品种" if ice else "芝商所 · 品种", ICE if ice else CME, codes.split())
        for kind, name, codes in by_kind
    ]


def sources(assets):
    from public_boards import futu_catalog, ths_catalog
    runtime = assets / "zh-runtime"
    result = {
        "A股": {"cni": cn_industries, "ths_concepts": ths_catalog, "ths_industries": partial(ths_catalog, "industry")},
        "港股": {"futu_hk_concepts": partial(futu_catalog, "港股", "concept"), "futu_hk_industries": partial(futu_catalog, "港股", "industry")},
        "美股": {"iwv": us_industries, "nasdaq_industries": nasdaq_industries},
        "加密": {"binance": coin_boards},
        "期货": {"cme": futures_boards, "ice": partial(futures_boards, True)},
    }
    result["美股"].update(futu_us_concepts=partial(futu_catalog, "美股", "concept"), futu_us_industries=partial(futu_catalog, "美股", "industry"))
    result["A股"].update(futu_cn_concepts=partial(futu_catalog, "A股", "concept"), futu_cn_industries=partial(futu_catalog, "A股", "industry"))
    for market, themes in (("A股", THEMES_A), ("港股", THEMES_HK)):
        for code, (name, expected) in themes.items():
            result[market]["csi-" + code] = partial(csi_board, market, code, name, expected, runtime)
    for code, (name, expected) in HK_INDUSTRIES.items():
        result["港股"]["csi-" + code] = partial(csi_board, "港股", code, name, expected, runtime, "industry")
    for ticker, (name, path) in US_THEMES.items():
        result["美股"]["ishares-" + ticker.lower()] = partial(ishares_theme, ticker, name, path)
    return result
