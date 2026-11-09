def instrument(code, name, market, kind, currency, ticker=None):
    return dict(id=code, name=name, market=market, kind=kind, currency=currency, ticker=ticker)


INSTRUMENTS = [
    instrument("WTI", "WTI 原油近月", "期货", "期货", "USD", "CL=F"),
    instrument("BRENT", "布伦特原油近月", "期货", "期货", "USD", "BZ=F"),
    instrument("GOLD", "COMEX 黄金近月", "期货", "期货", "USD", "GC=F"),
    instrument("COPPER", "COMEX 铜近月", "期货", "期货", "USD", "HG=F"),
    instrument("NG", "天然气近月", "期货", "期货", "USD", "NG=F"),
    instrument("ES", "标普 500 指数期货近月", "期货", "期货", "USD", "ES=F"),
    instrument("NQ", "纳指 100 期货近月", "期货", "期货", "USD", "NQ=F"),
    instrument("VIX", "VIX 波动率指数", "美股", "指数", "点", "^VIX"),
    instrument("US2Y", "美国 2 年期国债收益率", "美股", "利率", "%"),
    instrument("US10Y", "美国 10 年期国债收益率", "美股", "利率", "%"),
    instrument("DXY", "美元指数", "美股", "指数", "点", "DX-Y.NYB"),
    instrument("SPX", "标普 500", "美股", "指数", "点", "^GSPC"),
    instrument("IXIC", "纳斯达克综合", "美股", "指数", "点", "^IXIC"),
    instrument("DJI", "道琼斯工业指数", "美股", "指数", "点", "^DJI"),
    instrument("SPY", "标普 500 ETF", "美股", "ETF", "USD", "SPY"),
    instrument("QQQ", "纳指 100 ETF", "美股", "ETF", "USD", "QQQ"),
    instrument("HSI", "恒生指数", "港股", "指数", "点", "^HSI"),
    instrument("HSCE", "恒生中国企业指数", "港股", "指数", "点", "^HSCE"),
    instrument("SSE", "上证指数", "A股", "指数", "点", "000001.SS"),
    instrument("CSI300", "沪深 300", "A股", "指数", "点", "000300.SS"),
    instrument("SZSE", "深证成指", "A股", "指数", "点", "399001.SZ"),
    instrument("BTC", "比特币现货", "加密", "现货", "USDT"),
    instrument("ETH", "以太坊现货", "加密", "现货", "USDT"),
    instrument("SOL", "Solana 现货", "加密", "现货", "USDT"),
    instrument("BTC-PERP", "比特币永续", "加密", "永续", "USDT"),
    instrument("ETH-PERP", "以太坊永续", "加密", "永续", "USDT"),
    instrument("SOL-PERP", "Solana 永续", "加密", "永续", "USDT"),
]

STOCKS = {
    "美股": ("USD", {
        "AAPL": "苹果", "MSFT": "微软", "NVDA": "英伟达", "AVGO": "博通",
        "XOM": "埃克森美孚", "CVX": "雪佛龙", "COP": "康菲石油",
        "JPM": "摩根大通", "BAC": "美国银行", "GS": "高盛",
        "AMZN": "亚马逊", "TSLA": "特斯拉", "META": "Meta", "GOOGL": "谷歌",
    }),
    "港股": ("HKD", {
        "0700.HK": "腾讯控股", "9988.HK": "阿里巴巴", "3690.HK": "美团", "9618.HK": "京东",
        "0005.HK": "汇丰控股", "1299.HK": "友邦保险", "0939.HK": "建设银行",
        "0883.HK": "中国海洋石油", "0857.HK": "中国石油股份", "0386.HK": "中国石油化工股份",
    }),
    "A股": ("CNY", {
        "688981.SS": "中芯国际", "002371.SZ": "北方华创", "600584.SS": "长电科技",
        "300750.SZ": "宁德时代", "002594.SZ": "比亚迪", "601012.SS": "隆基绿能",
        "600519.SS": "贵州茅台", "000858.SZ": "五粮液", "000568.SZ": "泸州老窖",
        "601398.SS": "工商银行", "600036.SS": "招商银行", "601288.SS": "农业银行",
    }),
}
for market, (currency, stocks) in STOCKS.items():
    INSTRUMENTS.extend(instrument(code, name, market, "正股", currency, code) for code, name in stocks.items())

SECTORS = [
    ("美股", "科技", "AAPL MSFT NVDA AVGO"),
    ("美股", "能源", "XOM CVX COP"),
    ("美股", "金融", "JPM BAC GS"),
    ("美股", "互联网与消费", "AMZN TSLA META GOOGL"),
    ("港股", "互联网", "0700.HK 9988.HK 3690.HK 9618.HK"),
    ("港股", "金融", "0005.HK 1299.HK 0939.HK"),
    ("港股", "石油", "0883.HK 0857.HK 0386.HK"),
    ("A股", "半导体", "688981.SS 002371.SZ 600584.SS"),
    ("A股", "新能源", "300750.SZ 002594.SZ 601012.SS"),
    ("A股", "白酒", "600519.SS 000858.SZ 000568.SZ"),
    ("A股", "银行", "601398.SS 600036.SS 601288.SS"),
    ("加密", "主流币现货", "BTC ETH SOL"),
]

ANCHORS = ["WTI", "BRENT", "GOLD", "VIX", "US2Y", "US10Y", "DXY", "SPX", "HSI", "CSI300", "BTC"]

FEEDS = [
    ("fed", "美联储 · 货币政策", "https://www.federalreserve.gov/feeds/press_monetary.xml", "利率"),
    ("bls", "美国劳工统计局", "https://www.bls.gov/feed/bls_latest.rss", "经济数据"),
    ("bea", "美国经济分析局", "https://apps.bea.gov/rss/rss.xml", "经济数据"),
    ("ecb", "欧洲央行", "https://www.ecb.europa.eu/rss/press.html", "利率"),
    ("boe", "英国央行", "https://www.bankofengland.co.uk/rss/news", "利率"),
    ("eia", "美国能源信息署", "https://www.eia.gov/rss/todayinenergy.xml", "原油"),
    ("sec", "美国证券交易委员会", "https://www.sec.gov/news/pressreleases.rss", "监管"),
    ("white_house", "美国白宫", "https://www.whitehouse.gov/briefings-statements/feed/", "政策"),
    ("hkgov", "香港政府新闻处", "https://www.info.gov.hk/gia/rss/general_zh.xml", "政府公报"),
    ("bbc", "BBC 全球要闻", "https://feeds.bbci.co.uk/news/rss.xml", "综合"),
    ("bbc_world", "BBC 国际", "https://feeds.bbci.co.uk/news/world/rss.xml", "国际"),
    ("bbc_business", "BBC 商业", "https://feeds.bbci.co.uk/news/business/rss.xml", "商业"),
    ("bbc_technology", "BBC 科技", "https://feeds.bbci.co.uk/news/technology/rss.xml", "科技"),
    ("bbc_science", "BBC 科学与环境", "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "科学与环境"),
    ("bbc_health", "BBC 健康", "https://feeds.bbci.co.uk/news/health/rss.xml", "健康"),
    ("bbc_sport", "BBC 体育", "https://feeds.bbci.co.uk/sport/rss.xml", "体育"),
    ("guardian", "卫报国际版", "https://www.theguardian.com/international/rss", "综合"),
    ("npr", "NPR 要闻", "https://feeds.npr.org/1001/rss.xml", "综合"),
    ("cnbc", "CNBC 商业与市场", "https://www.cnbc.com/id/100003114/device/rss/rss.html", "商业"),
    ("coindesk", "CoinDesk 加密资讯", "https://www.coindesk.com/arc/outboundfeeds/rss/", "加密"),
    ("rthk_local", "香港电台本地新闻", "https://rthk.hk/rthk/news/rss/c_expressnews_clocal.xml", "社会"),
    ("rthk_finance", "香港电台财经新闻", "https://rthk.hk/rthk/news/rss/c_expressnews_cfinance.xml", "商业"),
    ("rthk_world", "香港电台国际新闻", "https://rthk.hk/rthk/news/rss/c_expressnews_cinternational.xml", "国际"),
]
OFFICIAL_FEEDS = {"fed", "bls", "bea", "ecb", "boe", "eia", "sec", "white_house", "hkgov", "binance_news"}

MACRO = [
    ("FED_RATE", "美联储政策利率上限", "DFEDTARU", "raw", "%", "利率", 0.25),
    ("CPI", "美国 CPI 环比", "CPIAUCSL", "mom", "%", "通胀", 0.2),
    ("CORECPI", "美国核心 CPI 环比", "CPILFESL", "mom", "%", "通胀", 0.2),
    ("PCE", "美国核心 PCE 环比", "PCEPILFE", "mom", "%", "通胀", 0.2),
    ("NFP", "美国非农就业变动", "PAYEMS", "diff", "万人", "就业", 8),
    ("UNRATE", "美国失业率", "UNRATE", "raw", "%", "就业", 0.3),
    ("FEDFUNDS", "美国有效联邦基金利率（月均）", "FEDFUNDS", "raw", "%", "利率", None),
    ("GDP", "美国实际 GDP 环比折年率", "A191RL1Q225SBEA", "raw", "%", "增长", 1),
    ("OILSTOCK", "美国商业原油库存周变动", "WCESTUS1", "diff", "万桶", "原油", 300),
    ("CN_CPI", "中国 CPI 同比", None, "raw", "%", "通胀", 0.5),
    ("CN_PMI", "中国制造业 PMI", None, "raw", "点", "增长", 1),
    ("CN_GDP", "中国 GDP 同比", None, "raw", "%", "增长", 1),
    ("CN_LPR", "中国 1 年期 LPR", None, "raw", "%", "利率", 0.1),
    ("ECB_RATE", "欧洲央行存款机制利率", None, "raw", "%", "利率", 0.25),
    ("BOJ_RATE", "日本央行政策利率", None, "raw", "%", "利率", 0.25),
]

FRED_MARKETS = {
    "US2Y": "DGS2", "US10Y": "DGS10", "VIX": "VIXCLS", "SPX": "SP500",
    "DJI": "DJIA", "IXIC": "NASDAQCOM",
}

DEFAULT_RULES = [
    ("WTI", "5m", "%", 1.5, "P0"), ("BRENT", "5m", "%", 1.5, "P0"),
    ("GOLD", "5m", "%", 0.8, "P0"), ("VIX", "15m", "点", 3, "P0"),
    ("BTC", "5m", "%", 2, "P0"), ("ETH", "5m", "%", 2.5, "P0"),
    ("SPX", "5m", "%", 0.8, "P1"), ("HSI", "5m", "%", 1.2, "P1"),
    ("CSI300", "5m", "%", 1.2, "P1"),
]

IMPACT = {
    "通胀": (
        "若通胀高于市场预期，利率路径可能上修。重点看短端利率和本币是否同向走高。",
        "实际利率抬升时，黄金与成长股可能承压。若数据偏软，传导方向可能反转。",
        "区分核心与总量、环比与同比。供给冲击、此前仓位和同时发布的数据会改变反应。",
        ["US2Y", "US10Y", "DXY", "GOLD", "SPX", "VIX"],
    ),
    "就业": (
        "就业强于预期可能同时支撑增长判断并推迟宽松。弱于预期则要区分温和降温和衰退风险。",
        "观察美债短端、美元与股指的组合。股指和利率同涨常对应增长重估，股指跌而利率涨更符合利率压力。",
        "检查工资、失业率、参与率和非农修订。它们可能给出不同方向。",
        ["US2Y", "DXY", "SPX", "GOLD", "VIX"],
    ),
    "利率": (
        "决议和前瞻指引会改变政策利率路径预期。市场反应取决于公布内容与事前定价的差异。",
        "若短端收益率和相关货币同步走高，通常指向偏紧的政策重估。成长股和黄金对实际利率变化较敏感。",
        "结合声明措辞、记者会与后续讲话。声明发布后的首轮行情可能在记者会期间反转。",
        ["US2Y", "US10Y", "DXY", "GOLD", "SPX", "VIX"],
    ),
    "原油": (
        "意外减产、运输受阻或库存超预期下降，会提高短期供应偏紧的可能。意外累库可能指向需求偏弱或供给偏强。",
        "先看 WTI、布伦特及近月相对远月的表现，再看能源板块和通胀相关资产。",
        "库存、成品油需求、炼厂开工和战略储备要分别核对。价格也会受到美元和需求预期影响。",
        ["WTI", "BRENT", "XOM", "CVX", "DXY"],
    ),
    "增长": (
        "增长指标偏强可能提升需求与盈利预期，也可能推高利率。先判断本次变化来自需求、供给还是统计修订。",
        "观察周期板块、铜、原油和股指。债券收益率上行可作为增长或利率路径重估的线索。",
        "核对公布口径与市场预期是否一致，并留意与上一期和其他地区的差异。",
        ["COPPER", "WTI", "US10Y", "SPX", "CSI300", "HSI"],
    ),
    "地缘": (
        "如果事件影响运输、能源产出或制裁范围，供应风险溢价可能上升。",
        "观察油价、黄金、美元与 VIX。若重要资产同步变化，可用于判断冲击是否扩散。",
        "核对正式声明、发生时间与影响范围。市场也可能因消息已提前计价而回落。",
        ["WTI", "BRENT", "GOLD", "VIX", "SPX"],
    ),
    "经济数据": (
        "先核对指标口径、实际值和市场预期，再判断它主要改变增长、通胀还是政策利率预期。",
        "用股指、利率、汇率和黄金的实际反馈交叉检查。单一资产变动的解释力有限。",
        "同一时点的其他数据、流动性和仓位可能共同影响表现。",
        ["US2Y", "DXY", "SPX", "GOLD"],
    ),
}


def impact_for(topic, market=None, *, surprise=None, title="", metric=None):
    path, watch, caveat, assets = IMPACT.get(topic, IMPACT["经济数据"])
    if market == "中国":
        path = "先判断数据主要改变中国的增长、价格还是信用预期，再对照政策预期与境内外市场反馈。"
        watch = "优先观察沪深 300、恒生指数和铜价，结合消费与周期行业的分化。"
        assets = ["CSI300", "HSI", "COPPER"]
    elif market in {"欧洲", "英国"}:
        watch = "优先用美元、黄金和美股风险指标检查是否有跨市场传导。"
        assets = ["DXY", "GOLD", "SPX", "VIX"]
    elif market == "日本":
        watch = "先看政策重估是否传导到美股波动率和黄金。"
        assets = ["SPX", "VIX", "GOLD"]
    bias = ""
    if surprise and market == "美国":
        above = surprise > 0
        if topic == "通胀":
            bias = ("数据偏热，短端美债收益率与美元有上行风险，黄金和成长股可能承压。"
                    if above else "数据偏软，短端利率和美元有下行风险，黄金与成长股可能受益。")
        elif topic == "原油":
            bias = ("商业原油库存高于同口径预期，近月油价初步面临压力。"
                    if above else "商业原油库存低于同口径预期，近月油价初步获得支撑。")
        elif topic == "就业":
            strong = not above if metric == "UNRATE" else above
            bias = ("就业读数偏强，优先检查市场是否推迟宽松。股指方向取决于增长与贴现率哪个变化更大。"
                    if strong else "就业读数偏弱，利率可能回落。若股指同时下跌，需要考虑增长预期转弱。")
    elif topic == "地缘" and any(word in title.casefold() for word in ("disruption", "中断", "停航")):
        bias = "短线偏向能源供应风险上行，关注受影响运量、持续时间和替代路线。"
    elif topic == "利率":
        text = title.casefold()
        if "lowers the target" in text or "下调政策利率" in text:
            bias = "政策方向偏宽松，先比较降息幅度和指引是否超出此前定价。"
        if "raises the target" in text or "上调政策利率" in text:
            bias = "政策方向偏紧，关注短端利率和本币是否确认重新定价。"
    return {
        "path": path, "watch": watch, "caveat": caveat, "assets": assets,
        "bias": bias or "先观察关注资产的实际反馈，结合预期差和同期事件判断方向。",
        "confidence": "情景初评 · 需要行情和来源验证", "horizon": "发布后 5–30 分钟 / 当日",
    }
