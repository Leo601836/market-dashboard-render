import hashlib
import heapq
import json
import re
import sqlite3
import sys
import threading
import time
import unicodedata
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from finance_lexicon import PHRASES, curated
from translation_service import AzureTranslation


TITLE_PENDING = "中文标题正在准备"
TEXT_PENDING = "中文译文正在准备"
TEXT_UNAVAILABLE = "中文译文暂不可用，可查看原文出处。"
HAN = re.compile(r"[\u3400-\u9fff]")
URL = re.compile(r"(?:https?://|www\.)[^\s<>\u3400-\u9fff]+|(?<![A-Za-z0-9])(?:[a-z0-9-]+\.)+(?:gov\.hk|com|org|net|hk|cn|asia|io)(?:/[^\s<>\u3400-\u9fff]*)?", re.I)
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9_.&'’+-]*(?:\s+[A-Za-z][A-Za-z0-9_.&'’+-]*)*")
PERCENT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*[%％]")
LIVE_SUFFIX = re.compile(r"\s[–—-]\s.{1,42}\blive\s*$", re.I)
INPUT_TERMS = {
    "Tube drivers": "London Underground train drivers", "PM tells": "Prime Minister tells",
    "gaining traction": "becoming more widely used", "interest rate hike": "interest rate increase",
    "AI trade": "investment in artificial intelligence companies", "midterms": "US congressional midterm elections",
    "sell-off": "sharp market decline", "selloff": "sharp market decline", "rout": "sharp decline",
    "is out Friday": "will be released on Friday", "by State": "by US state", "by County": "by US county",
}
OUTPUT_TERMS = {
    "联邦储备系统": "美联储", "美国联邦储备委员会": "美联储", "联邦储备": "美联储",
    "消费者价格指数": "居民消费价格指数", "西德克萨斯中质原油": "西得克萨斯原油",
}
TERMS = {
    "Forex Factory": "外汇工厂", "Bureau of Economic Analysis": "美国经济分析局",
    "New York Stock Exchange": "纽约证券交易所", "S&P 500": "标普五百指数", "S&P": "标普",
    "Nasdaq": "纳斯达克", "NYSE": "纽约证券交易所", "ETF": "交易所交易基金",
    "Federal Reserve": "美联储", "Fed": "美联储", "FOMC": "联邦公开市场委员会",
    "PCE": "个人消费支出物价指数", "CPI": "居民消费价格指数", "PPI": "生产者价格指数",
    "PMI": "采购经理指数", "GDP": "国内生产总值", "JOLTS": "职位空缺调查",
    "LPR": "贷款市场报价利率", "NFP": "非农就业", "EIA": "美国能源信息署",
    "OPEC+": "欧佩克与伙伴产油国", "OPEC": "石油输出国组织", "WTI": "西得克萨斯原油",
    "VIX": "美股波动率指数", "COMEX": "纽约商品交易所", "DXY": "美元指数",
    "CNBC": "美国商业新闻频道", "BBC": "英国广播公司", "NPR": "美国全国公共广播电台",
    "CoinDesk": "加密资产资讯媒体", "Reuters": "路透社", "Bloomberg": "彭博社",
    "The Guardian": "卫报", "Guardian": "卫报", "SEC": "美国证券交易委员会", "ECB": "欧洲央行",
    "Bitcoin": "比特币", "BTC": "比特币", "ETH": "以太坊", "Ethereum": "以太坊", "Solana": "索拉纳",
    "USDT": "泰达币", "USDC": "美元币", "NVIDIA": "英伟达", "Tesla": "特斯拉", "Microsoft": "微软",
    "Apple": "苹果", "Meta": "元平台公司", "AI": "人工智能", "GPU": "图形处理器",
    "U.S.": "美国", "US": "美国", "UK": "英国", "EU": "欧盟", "Hong Kong": "香港",
    "Asia": "亚洲", "China": "中国", "Beijing": "北京", "Taiwan": "台湾",
    "IRS": "美国国税局", "USD": "美元", "EUR": "欧元", "JPY": "日元", "HKD": "港元",
    "CNN": "美国有线电视新闻网", "FAA": "美国联邦航空管理局", "WHO": "世界卫生组织",
    "NASA": "美国国家航空航天局", "OpenAI": "开放人工智能公司", "COVID-19": "新冠肺炎",
    "Moderna": "莫德纳", "CEO": "首席执行官", "CFO": "首席财务官", "NHS": "英国国民医疗服务体系",
    "Palantir": "帕兰蒂尔", "Donald Trump": "唐纳德·特朗普", "Trump": "特朗普",
    "U.K.": "英国", "Powell": "鲍威尔", "Starmer": "斯塔默", "Nvidia": "英伟达",
    "PBOC": "中国人民银行", "HKEX": "香港交易所", "BoE": "英国央行", "FRED": "美联储经济数据库",
    "AMD": "超威半导体", "FA Cup": "英格兰足总杯", "Manchester City": "曼城", "Arsenal": "阿森纳",
    "Labour": "工党", "National Party": "国家党", "Taylor Swift": "泰勒·斯威夫特",
    "SPAC": "特殊目的收购公司", "IPO": "首次公开募股", "EPS": "每股收益",
}
TERMS.update(PHRASES)
TERMS.update({
    "AI Agent": "人工智能代理", "AI": "人工智能", "ADR": "美国存托凭证", "IPO": "首次公开募股",
    "Anthropic": "克劳德模型开发商", "SpaceX": "太空探索技术公司", "TikTok": "字节跳动海外短视频平台",
    "MiMEP": "机电装备合成法", "Cybercab": "特斯拉无人驾驶出租车", "Cybertruck": "特斯拉电动皮卡",
    "UFC": "终极格斗冠军赛", "F1": "世界一级方程式锦标赛", "AFC": "亚洲足球联合会",
    "SONIA": "英镑隔夜平均利率指数", "CHAPS": "英国大额实时支付系统", "EIA-930": "美国能源信息署930号电力系统运行表",
    "Cheniere Energy": "切尼尔能源公司", "Western Asset Management": "西部资产管理公司",
    "Meyer Global Management": "迈耶全球管理公司", "BG Wealth Sharing Ltd": "比吉财富共享有限公司",
    "DSJ Exchange Pty Ltd": "迪斯杰交易有限公司（名称音译）", "Zoe Financial": "佐伊金融公司（名称音译）", "CMI Capital": "西艾姆艾资本公司（名称音译）",
    "OTC Link LLC": "场外交易链接有限责任公司", "Inline XBRL": "内嵌可扩展商业报告语言",
    "Kpler": "克普勒数据分析公司", "AI trade": "人工智能投资交易", "IT": "信息技术",
    "BitMart": "币市交易所", "Bitget": "币格交易所", "Coinbase": "科因贝斯加密资产交易平台",
    "Robinhood": "罗宾汉证券平台", "Circle": "美元币发行商", "Kalshi": "卡尔希预测市场",
    "CoreWeave": "科尔威夫云计算公司", "MEXC": "抹茶交易所", "Meta": "元平台公司",
    "Hyperliquid": "超级流动性去中心化交易平台", "Gate": "芝麻开门交易所", "Kraken": "海妖交易所",
    "Cheniere": "切尼尔", "U2": "摇滚乐队优兔", "Threads": "线索社交平台", "OnlyFans": "创作者付费订阅平台",
    "B2B": "企业对企业", "UNCITRAL": "联合国国际贸易法委员会", "CCL": "中原城市领先指数",
    "ATMXJ": "阿里腾讯美团小米京东组合", "Ueno": "上野", "Salón": "沙龙", "Salon": "沙龙",
    "ClearVue": "科利尔智能玻璃公司", "The Royal British Legion": "英国皇家退伍军人协会",
    "HODLer": "持币人", "Velodrome Finance": "维洛德罗姆协议（名称音译）", "Aerodrome": "艾罗德罗姆协议（名称音译）",
    "Stargate Finance": "星际之门协议", "LayerZero": "零层全链协议", "Avantis": "阿凡提斯协议（名称音译）",
    "MyShell": "麦壳人工智能平台（名称音译）", "Wise Monkey": "智慧猴项目", "ApeCoin": "猿币",
    "Chiliz": "奇利兹", "Pepper": "佩珀项目（名称音译）", "APENFT": "非同质化代币项目",
    "TRON": "波场", "BitTorrent OLD": "旧版比特流", "BitTorrent": "比特流", "WINkLink": "温克链",
    "JUST": "贾斯特项目（名称音译）", "Flare": "耀斑网络", "BNB": "币安币", "NFT": "非同质化代币",
})
TERMS["M+博物館"] = "视觉文化博物馆"
TERMS["M+博物馆"] = "视觉文化博物馆"
TERMS.update({"N/A": "不适用", "SK海力士": "海力士", "EBITDA": "息税折旧摊销前利润",
              "MINIMAX": "米尼麦克斯（名称音译）", "StartmeupHK": "创业香港", "22K": "22开"})
TERMS.update({"Finoverse": "菲诺维斯（名称音译）", "FPS": "转数快", "Scottish Borders": "苏格兰边境地区",
              "松山湖XbotPark机器人基地": "松山湖机器人基地", "松山湖XbotPark機器人基地": "松山湖机器人基地",
              "QS": "夸夸雷利·西蒙兹（名称音译）", "InnoHK": "创新香港研发平台",
              "Anna Joubin-Bret": "安娜·朱班-布雷特（姓名音译）",
              "The Royal British Legion (Hong Kong & China Branch)": "英国皇家退伍军人协会（香港及中国分会，译名）",
              "The Royal British Legion(Hong Kong & China Branch)": "英国皇家退伍军人协会（香港及中国分会，译名）",
              "Coherent": "科希伦（名称音译）", "DAX": "法兰克福股市", "CAC": "巴黎股市",
              "VAR": "视频助理裁判", "Clockenflap": "钟声音乐及艺术节（名称译写）", "HKSOS": "香港警队紧急救援应用程序"})
TERMS.update({"Felicity Cloake": "菲莉希蒂·克洛克", "Binance": "币安", "OKX": "欧易", "Yahoo Finance": "雅虎财经", "FRED": "圣路易斯联储经济数据库", "Tradier": "特雷迪尔券商（名称音译）"})
IDENTIFIERS = frozenset("EPIC QUICK VELODROME AERO STG ZRO AVNT BNB SHELL FLOKI MONKY CHZ 1000PEPPER NFT TRX BTTOLD BTTC JST WIN FLR XRP AAVE APE INJ IREN HDI CMORG SIMEX26 ROT226M 290E A28X".split())
IDENTIFIER_PATTERN = re.compile(r"([（(])([A-Z0-9]+)([）)])")
CODE_PATTERN = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(sorted(IDENTIFIERS, key=len, reverse=True)) + r")(?![A-Za-z0-9])")
HANDLES = {
    "elonmusk": "埃隆·马斯克", "realdonaldtrump": "唐纳德·特朗普", "federalreserve": "美联储",
    "ustreasury": "美国财政部", "secgov": "美国证券交易委员会", "cz_binance": "赵长鹏",
    "binance": "币安", "coinbase": "美国加密资产交易平台",
}
GLOSSARY = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(word) for word in sorted(TERMS, key=len, reverse=True)) + r")(?![A-Za-z0-9])", re.I)
TERM_MAP = {word.casefold(): value for word, value in TERMS.items()}


@lru_cache(maxsize=14000)
def compact_text(value):
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"hxxps?://[^\s）)]+", "（警示链接请查看原文）", value, flags=re.I)
    value = re.sub(r"[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "（邮箱请查看原文）", value)
    value = re.sub(r"\b[A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)+\.\s*$", "（链接摘要截断）", value)
    value = URL.sub("", value).replace("▁", " ")
    value = re.sub(r"香港金融科技周\s*x\s*", "香港金融科技周暨", value, flags=re.I)
    value = re.sub(r"青年[节節]@HK", "青年节@香港", value)
    value = re.sub(r"([附录錄第])III(?=[类類類])", r"\1三", value)
    value = re.sub(r"([附录錄])II(?=[濒瀕类類])", r"\1二", value)
    value = re.sub(r"\((iii|ii|iv|i|v)\)", lambda m: "（" + {"i":"一", "ii":"二", "iii":"三", "iv":"四", "v":"五"}[m[1]] + "）", value)
    value = re.sub(r"[（(]IB\s*$", "（终端代码摘要截断）", value)
    value = re.sub(r"^\s*(?:X\s+)?@([A-Za-z0-9_]{1,30})(?:\s*[·：:]\s*)?",
                   lambda match: HANDLES.get(match[1].lower(), "社交账号") + " ", value, flags=re.I)
    return " ".join(value.split()).strip()


@lru_cache(maxsize=14000)
def glossary(value):
    if re.search(r"\bECB\b", value) and re.search(r"cricket|ashes|england.{0,10}wales|板球", value, re.I):
        value = re.sub(r"\bECB\b", "英格兰及威尔士板球委员会", value)
    if re.search(r"\bICE\b", value) and re.search(r"immigration|deport|police|移民|遣返", value, re.I):
        value = re.sub(r"\bICE\b", "美国移民及海关执法局", value)
    protected = []
    def protect(match):
        if match[2] not in IDENTIFIERS:
            return match[0]
        protected.append(match[0])
        return "\ue000" + chr(0xE100 + len(protected) - 1) + "\ue001"
    value = IDENTIFIER_PATTERN.sub(protect, value)
    def replace(match):
        word = match[0].casefold()
        if word in {"gate", "circle"} and not re.search(r"crypto|exchange|stablecoin|\bUSDC\b|交易|币|区块链", value, re.I):
            return match[0]
        if word == "ccl" and re.search(r"liquef|Corpus Christi|LNG|液化|天然气|科珀斯", value, re.I):
            return "科珀斯克里斯蒂液化项目"
        return TERM_MAP[word]
    value = GLOSSARY.sub(replace, value)
    for index, original in enumerate(protected):
        value = value.replace("\ue000" + chr(0xE100 + index) + "\ue001", original)
    return value


def has_latin(value):
    value = re.sub(r"(?<![A-Za-z0-9])(?:\d{2}G[BH]\d{7}|GBHK\s*[<＜]GO[>＞]|M3|T4|X9|H5N1|IBPGSBPINDEX|EB9484|MQ-9|AR-15)(?![A-Za-z0-9])", "规范代码", value)
    value = IDENTIFIER_PATTERN.sub(lambda match: "代码" if match[2] in IDENTIFIERS else match[0], value)
    value = CODE_PATTERN.sub("代码", value)
    value = re.sub(r"维生素\s*[A-EK]|(?<![A-Za-z0-9])\d{1,3}[a-z]-\d{1,3}(?![A-Za-z0-9])", "规范代号", value)
    return bool(LATIN.search(re.sub(r"(?<![A-Za-z0-9])[ABHK]\s*股", "股票", value)))


def display_value(value):
    value = glossary(compact_text(value))
    if not value:
        return ""
    if not has_latin(value):
        return value
    if not HAN.search(value):
        return ""
    protected = re.sub(r"\b([ABHK])\s*股", lambda m: {"A": "人民币普通股", "B": "境内上市外资股", "H": "香港上市内地股", "K": "股票"}[m[1]], value)
    result = LATIN.sub("外文专名", protected)
    return re.sub(r"(?:外文专名[\s、,，]*){2,}", "外文专名", result).strip()


def translation_key(raw):
    return hashlib.sha256(("argos19-finance-v4\x00" + raw).encode()).hexdigest()


def translation_input(raw):
    value = LIVE_SUFFIX.sub("", raw)
    for original, replacement in INPUT_TERMS.items():
        value = re.sub(r"\b" + re.escape(original) + r"\b", replacement, value, flags=re.I)
    return value


SCALES = {"k": 1000, "thousand": 1000, "m": 1000000, "million": 1000000,
          "b": 1000000000, "bn": 1000000000, "billion": 1000000000, "trillion": 1000000000000,
          "千": 1000, "万": 10000, "百万": 1000000, "千万": 10000000, "亿": 100000000, "十亿": 1000000000, "万亿": 1000000000000}
QUANTITIES = re.compile(r"(?<![A-Za-z0-9.])([+-]?\d[\d,]*(?:\.\d+)?)\s*(万亿|trillion|billion|million|thousand|千万|百万|十亿|亿|万|千|bn\b|[kmb]\b(?!\s*/))?", re.I)
NUMBER_WORDS = dict(zip("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split(), range(21)))
MONTH_WORDS = dict(zip("january february march april may june july august september october november december".split(), range(1, 13)))


def quantities(value):
    value = re.sub(r"([+-])\s*[$€£¥￥]\s*(?=\d)", r"\1", value)
    value = re.sub(r"(?<=\d)[ \u00a0](?=\d{3}(?:\D|$))", "", value)
    return {Decimal(match[1].replace(",", "")) * SCALES.get((match[2] or "").lower(), 1) for match in QUANTITIES.finditer(value)}


@lru_cache(maxsize=16000)
def checked_translation(raw, output):
    if compact_text(output) in {compact_text(TEXT_UNAVAILABLE), compact_text(TEXT_PENDING), compact_text(TITLE_PENDING)}:
        return TEXT_UNAVAILABLE
    cleaned = display_value(output)
    for original, replacement in OUTPUT_TERMS.items():
        cleaned = cleaned.replace(original, replacement)
    if not cleaned or not HAN.search(cleaned) or cleaned.endswith((",", "，", "、")):
        return TEXT_UNAVAILABLE
    if any(re.search(r"(?<![\d.])" + re.escape(value) + r"(?![\d.])", cleaned) is None for value in PERCENT.findall(raw)):
        return TEXT_UNAVAILABLE
    original, translated = quantities(raw), quantities(cleaned)
    words = set(re.findall(r"\b[a-z]+\b", raw.lower()))
    optional = {Decimal(number) for word, number in NUMBER_WORDS.items() if word in words}
    optional.update(Decimal(number) for word, number in MONTH_WORDS.items() if re.search(
        r"\b(?:" + word + "|" + word[:3] + r"\.?)\s+\d{1,4}\b|\b\d{1,2}\s+" + word + r"\b|\b(?:in|since|from|during|by|for|until|of)\s+" + word + r"\b", raw, re.I))
    if not original.issubset(translated) or not translated.issubset(original | optional):
        return TEXT_UNAVAILABLE
    if "外文专名" in cleaned:
        return TEXT_UNAVAILABLE
    return cleaned


REVIEW_NUMBER = re.compile(r"(?<![A-Za-z0-9.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![A-Za-z0-9.])")


def numeric_review_index(reviewed):
    index, ambiguous = {}, set()
    for raw, output in reviewed.items():
        numbers, translated = list(REVIEW_NUMBER.finditer(raw)), list(REVIEW_NUMBER.finditer(output))
        values = [Decimal(m[0].replace(",", "")) for m in numbers]
        if not numbers or len(set(values)) != len(values) or values != [Decimal(m[0].replace(",", "")) for m in translated]:
            continue
        if checked_translation(raw, output) == TEXT_UNAVAILABLE:
            continue
        key = tuple(REVIEW_NUMBER.split(raw))
        if key in index and tuple(REVIEW_NUMBER.split(index[key])) != tuple(REVIEW_NUMBER.split(output)):
            ambiguous.add(key)
        else:
            index[key] = output
    return {key: value for key, value in index.items() if key not in ambiguous}


class OfflineTranslation:
    def __init__(self, assets):
        assets = Path(assets)
        runtime = assets / "zh-runtime"
        model = assets / "zh-model"
        if not (model / "model" / "model.bin").is_file():
            raise FileNotFoundError("本地翻译模型缺失")
        if runtime.is_dir() and str(runtime) not in sys.path:
            sys.path.insert(0, str(runtime))
        import ctranslate2
        import sentencepiece

        self.tokenizer = sentencepiece.SentencePieceProcessor(model_proto=(model / "sentencepiece.model").read_bytes())
        model_files = {path.name: path.read_bytes() for path in (model / "model").iterdir() if path.is_file()}
        self.worker = ctranslate2.Translator("finance-en-zh", device="cpu", compute_type="int8",
                                           inter_threads=1, intra_threads=3, files=model_files)

    def translate(self, texts, beam_size=4):
        pieces, owners = [], []
        for owner, text in enumerate(texts):
            if len(self.tokenizer.encode(text)) <= 220:
                if text.strip():
                    pieces.append(text)
                    owners.append(owner)
                continue
            words, chunk = text.split(), []
            for word in words:
                candidate = " ".join([*chunk, word])
                if chunk and len(self.tokenizer.encode(candidate)) > 220:
                    pieces.append(" ".join(chunk)); owners.append(owner); chunk = []
                chunk.append(word)
            if chunk:
                pieces.append(" ".join(chunk)); owners.append(owner)
        if not pieces:
            return [""] * len(texts)
        rows = self.worker.translate_batch([self.tokenizer.encode(text, out_type=str) for text in pieces],
                                           beam_size=beam_size, max_input_length=0, max_decoding_length=768)
        outputs = [[] for _ in texts]
        for owner, row in zip(owners, rows):
            outputs[owner].append(self.tokenizer.decode(row.hypotheses[0]))
        return [" ".join(parts) for parts in outputs]


class ChineseNews:
    def __init__(self, assets=None, cache=None):
        self.assets = assets
        try:
            self.reviewed = json.loads((Path(__file__).resolve().parent / "data" / "news-zh-reviewed.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.reviewed = {}
        self.reviewed = {compact_text(raw): value for raw, value in self.reviewed.items()}
        self.numeric_index = numeric_review_index(self.reviewed)
        try:
            self.reviewed_summaries = json.loads((Path(__file__).resolve().parent / "data" / "news-zh-summaries-reviewed.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.reviewed_summaries = {}
        self.reviewed_summaries = {compact_text(raw): value for raw, value in self.reviewed_summaries.items()}
        self.review_check = 0
        self.review_stamps = None
        self.lock = threading.RLock()
        self.db = sqlite3.connect(cache or ":memory:", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS chinese (key TEXT PRIMARY KEY, body TEXT NOT NULL)")
        self.cache = dict(self.db.execute("SELECT key,body FROM chinese"))
        self.queue = []
        self.waiting = {}
        self.active = set()
        self.failed = set()
        self.attempts = {}
        self.retry_at = {}
        self.engine_retry_at = 0
        self.engine_failures = 0
        self.cloud = AzureTranslation()
        self.last_error = ""
        self.last_provider = "尚未运行"
        self.serial = 0
        self.worker = None
        self.unavailable = False
        self.simplify = None
        if assets:
            runtime = Path(assets) / "zh-runtime"
            if runtime.is_dir() and str(runtime) not in sys.path:
                sys.path.insert(0, str(runtime))
            try:
                from opencc import OpenCC
                self.simplify = OpenCC("t2s").convert
            except (ImportError, OSError, ValueError):
                pass

    @lru_cache(maxsize=16000)
    def clean_cn(self, value):
        return self.simplify(value) if self.simplify else value

    @lru_cache(maxsize=4096)
    def numeric_review(self, raw):
        template = self.numeric_index.get(tuple(REVIEW_NUMBER.split(raw)))
        if not template:
            return None
        numbers = [m[0] for m in REVIEW_NUMBER.finditer(raw)]
        if len(numbers) != len(REVIEW_NUMBER.findall(template)):
            return None
        values = iter(numbers)
        result = REVIEW_NUMBER.sub(lambda _: next(values), template)
        checked = checked_translation(raw, result)
        return None if checked == TEXT_UNAVAILABLE else checked

    def text(self, value, priority=2, pending=TEXT_PENDING, enqueue=True):
        self.refresh_reviewed()
        if not isinstance(value, str) or not value.strip():
            return ""
        raw = compact_text(value)
        if not raw:
            return ""
        verified = self.reviewed.get(raw) or self.reviewed_summaries.get(raw) or curated(raw) or self.numeric_review(raw)
        if verified:
            verified = self.clean_cn(glossary(verified))
            if not has_latin(verified):
                self.retire(raw)
                return verified
        prepared = glossary(raw)
        if not has_latin(prepared):
            return self.clean_cn(prepared)
        if not self.assets:
            visible = self.clean_cn(display_value(prepared))
            return visible if visible and "外文专名" not in visible else TEXT_UNAVAILABLE
        key = translation_key(raw)
        with self.lock:
            if key in self.cache:
                translated = self.clean_cn(checked_translation(raw, self.cache[key]))
                if translated != TEXT_UNAVAILABLE:
                    return translated
            if enqueue and key not in self.active and (key not in self.waiting or priority < self.waiting[key]):
                self.serial += 1
                self.waiting[key] = priority
                heapq.heappush(self.queue, (priority, self.serial, key, raw))
            if key in self.failed:
                return TEXT_UNAVAILABLE
        return pending

    def refresh_reviewed(self):
        now = time.monotonic()
        if now < self.review_check:
            return
        self.review_check = now + 5
        root = Path(__file__).resolve().parent / "data"
        paths = [root / "news-zh-reviewed.json", root / "news-zh-summaries-reviewed.json"]
        try:
            stamps = tuple(path.stat().st_mtime_ns for path in paths)
            if stamps == self.review_stamps:
                return
            title, summary = [{compact_text(raw): output for raw, output in json.loads(path.read_text("utf8")).items()} for path in paths]
            with self.lock:
                self.reviewed, self.reviewed_summaries = title, summary
                self.numeric_index = numeric_review_index(title)
                self.numeric_review.cache_clear()
                self.review_stamps = stamps
                for _, _, _, raw in self.queue:
                    approved = title.get(raw) or summary.get(raw)
                    if approved and not has_latin(glossary(approved)):
                        self.retire(raw)
                self.queue = [task for task in self.queue if self.waiting.get(task[2]) == task[0]]
                heapq.heapify(self.queue)
        except (OSError, ValueError, AttributeError):
            return

    def retire(self, raw):
        key = translation_key(raw)
        with self.lock:
            self.waiting.pop(key, None)
            self.failed.discard(key)
            self.retry_at.pop(key, None)
            self.attempts.pop(key, None)
            if not self.failed and not self.unavailable:
                self.last_error = ""

    @lru_cache(maxsize=16000)
    def label(self, value):
        raw = compact_text(value)
        return self.clean_cn(curated(raw) or glossary(raw))

    def schedule(self, row):
        priority = 0 if row.get("stars", 0) >= 4 else 1
        self.text(row.get("title"), priority - 2, TITLE_PENDING)
        self.text(row.get("reason"), priority + 1)
        self.text(row.get("source"), 2)
        for fact in row.get("evidence", []):
            self.text(fact.get("text"), priority)
            self.text(fact.get("source"), 2)

    def presentation(self, row, detailed=False):
        priority = 0 if row.get("stars", 0) >= 4 else 1
        view = dict(row)
        if row.get("prediction"):
            prediction = dict(row["prediction"])
            for field in ("conclusion", "basis", "horizon", "confidence"):
                if prediction.get(field):
                    prediction[field] = self.text(prediction[field], priority)
            prediction["targets"] = [{**target, "name": self.text(target["name"], priority)} for target in prediction.get("targets", [])]
            view["prediction"] = prediction
        if row.get("predictionHistory"):
            view["predictionHistory"] = [{**item, "conclusion": self.text(item.get("conclusion", ""), 1), "basis": self.text(item.get("basis", ""), 1)} for item in row["predictionHistory"]]
        for field in ("title", "summary", "topic", "source", "market"):
            if field in view:
                view[field] = self.text(row[field], priority - 2 if field == "title" else 0 if field == "summary" and detailed else 3 if field == "summary" else 2,
                                        TITLE_PENDING if field == "title" else TEXT_PENDING)
        if "title" in row:
            raw_title = compact_text(row["title"])
            view["translationStatus"] = "标题已校对" if raw_title in self.reviewed or curated(raw_title) else "原文中文" if not has_latin(raw_title) else "机器翻译"
            if raw_title not in self.reviewed and self.numeric_review(raw_title):
                view["translationStatus"] = "数值已同步"
            if view["title"] in {TEXT_UNAVAILABLE, TITLE_PENDING}:
                view["translationStatus"] = "自动翻译重试中" if translation_key(raw_title) in self.failed else "自动翻译中"
        if "conclusion" in view:
            view["conclusion"] = self.text(row["conclusion"], priority)
        if detailed:
            for field in ("reason",):
                if field in view:
                    view[field] = self.text(row[field], priority + 1)
            if row.get("analysis"):
                analysis = dict(row["analysis"])
                for field in ("path", "watch", "bias", "caveat", "confidence", "horizon", "strength"):
                    if field in analysis:
                        analysis[field] = self.text(analysis[field], priority)
                if "targets" in analysis:
                    analysis["targets"] = [{**target, "name": self.text(target["name"], priority)} for target in analysis["targets"]]
                view["analysis"] = analysis
            if row.get("metric"):
                view["metric"] = dict(row["metric"])
                for field in ("name", "source"):
                    if field in view["metric"]:
                        view["metric"][field] = self.text(view["metric"][field], priority)
            if row.get("evidence"):
                view["evidence"] = [{**fact, "source": self.text(fact["source"], 2), "text": self.text(fact["text"], priority)}
                                    for fact in row["evidence"]]
            if row.get("reactions"):
                view["reactions"] = [{**fact, "name": self.text(fact["name"], priority)} for fact in row["reactions"]]
        return view

    def run(self, limit=12):
        with self.lock:
            if not self.queue or not self.assets or time.monotonic() < self.engine_retry_at:
                return 0
            batch = []
            deferred = []
            remaining = len(self.queue)
            while self.queue and len(batch) < limit and remaining:
                remaining -= 1
                priority, serial, key, raw = heapq.heappop(self.queue)
                if self.waiting.get(key) != priority:
                    continue
                if time.monotonic() < self.retry_at.get(key, 0):
                    deferred.append((priority, serial, key, raw))
                    continue
                if batch and batch[0][2] < 0 <= priority:
                    deferred.append((priority, serial, key, raw))
                    break
                del self.waiting[key]
                self.active.add(key)
                batch.append((key, raw, priority))
            for task in deferred:
                heapq.heappush(self.queue, task)
        if not batch:
            return 0
        try:
            inputs = [translation_input(raw) for _, raw, _ in batch]
            outputs = None
            if self.cloud.configured:
                try:
                    outputs = self.cloud.translate(inputs)
                    self.last_provider = "微软官方云翻译"
                except RuntimeError:
                    self.last_error = "云翻译暂不可用，正在使用本地翻译"
            if outputs is None:
                if self.worker is None:
                    self.worker = OfflineTranslation(self.assets)
                outputs = self.worker.translate(inputs)
                self.last_provider = "本地离线翻译"
            if len(outputs) != len(batch):
                raise ValueError("翻译返回条数不匹配")
            rejected = [index for index, ((key, raw, _), output) in enumerate(zip(batch, outputs))
                        if self.attempts.get(key, 0) == 0 and checked_translation(raw, output) == TEXT_UNAVAILABLE]
            if rejected:
                if self.worker is None:
                    try:
                        self.worker = OfflineTranslation(self.assets)
                    except (ImportError, OSError, RuntimeError, ValueError):
                        pass
                if isinstance(self.worker, OfflineTranslation):
                    try:
                        alternatives = self.worker.translate([batch[index][1] for index in rejected], beam_size=1)
                        for index, alternative in zip(rejected, alternatives):
                            if checked_translation(batch[index][1], alternative) != TEXT_UNAVAILABLE:
                                outputs[index] = alternative
                    except (OSError, RuntimeError, ValueError):
                        pass
            values = []
            failed = []
            for (key, raw, priority), output in zip(batch, outputs):
                approved = self.reviewed.get(raw) or self.reviewed_summaries.get(raw)
                translated = self.clean_cn(glossary(approved)) if approved and not has_latin(glossary(approved)) else self.clean_cn(checked_translation(raw, output))
                if translated == TEXT_UNAVAILABLE:
                    failed.append((key, raw, priority))
                else:
                    values.append((key, translated))
            with self.lock, self.db:
                self.db.executemany("INSERT OR REPLACE INTO chinese(key,body) VALUES(?,?)", values)
                self.cache.update(values)
                self.unavailable = False
                self.engine_failures = 0
                self.engine_retry_at = 0
                self.last_error = "部分译文未通过校验，等待重译" if failed else ""
                for key, _ in values:
                    self.failed.discard(key); self.retry_at.pop(key, None); self.attempts.pop(key, None)
                self.requeue(failed)
            return len(values)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError):
            with self.lock:
                self.unavailable = True
                self.worker = None
                self.engine_failures += 1
                self.engine_retry_at = time.monotonic() + min(60, 2 ** min(6, self.engine_failures))
                self.last_error = "翻译服务暂时失败，保留队列并自动重试"
                self.requeue(batch)
            return 0
        finally:
            with self.lock:
                self.active.difference_update(key for key, _, _ in batch)

    def requeue(self, batch):
        for key, raw, priority in batch:
            attempt = self.attempts[key] = self.attempts.get(key, 0) + 1
            self.failed.add(key)
            self.retry_at[key] = time.monotonic() + min(300, 15 * 2 ** min(5, attempt - 1))
            if key not in self.waiting:
                self.serial += 1
                self.waiting[key] = priority
                heapq.heappush(self.queue, (priority, self.serial, key, raw))

    def diagnostics(self):
        with self.lock:
            return {"provider": self.last_provider, "retrying": len(self.failed), "message": self.last_error,
                    "cloudConfigured": self.cloud.configured, "automaticRetry": True}

    def progress(self):
        with self.lock:
            return len(self.cache), len(self.waiting) + len(self.active)

    def close(self):
        with self.lock:
            self.db.close()
