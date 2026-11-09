import re
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from catalog import MACRO, impact_for


LEVEL = {1: "P2", 2: "P2", 3: "P2", 4: "P1", 5: "P0"}
ANALYSIS_VERSION = 7
STAR_POLICY = {
    1: "一般资讯，与关注市场缺少直接传导联系",
    2: "常规财经信息，新增政策、供需或盈利信号有限",
    3: "存在可解释的资产传导，或重要发言和待确认事件",
    4: "重大监管、行业或公司变化，或重要区域数据",
    5: "系统性政策决定、全球核心数据发布或重大供给冲击",
}
ASSET_NAMES = {
    "COPPER": "铜", "NG": "天然气",
    "WTI": "WTI", "BRENT": "布伦特原油", "GOLD": "黄金", "VIX": "VIX", "US2Y": "两年期美债收益率",
    "DXY": "美元指数", "SPX": "标普 500", "QQQ": "纳指 100 基金", "BTC": "比特币",
    "ETH": "以太坊", "HSI": "恒生指数", "CSI300": "沪深 300", "XOM": "埃克森美孚",
    "AAPL": "苹果", "MSFT": "微软", "NVDA": "英伟达", "TSLA": "特斯拉",
}
TENTATIVE = re.compile(r"\b(may|could|might|reportedly|rumou?rs?|considers?|expected to|set to|seeks to|proposal|if|denies|rules out|warns of|calls for)\b|传闻|据传|或将|拟议|可能|考虑|否认|呼吁", re.I)
NEGATED = re.compile(r"\b(?:no|not|never|denied|rules out|won['’]t|will not|would not|didn['’]t|doesn['’]t)\b.{0,40}\b(?:rates?|emergency|tariffs?|disruption|output|approved)\b|未确认|未批准|不加息|不降息|没有中断", re.I)
FORWARD_RATE = re.compile(r"\b(?:will|would|plans? to|signals? it may)\s+(?:cut|raise|lower)\b.{0,30}\brates?\b|计划降息|计划加息|将降息|将加息", re.I)
US_RATE_ACTION = re.compile(
    r"\b(?:the\s+)?(?:Fed(?:eral Reserve)?|FOMC|U\.S\. central bank)"
    r"(?:\s+(?:Board|Committee|officially|unexpectedly|unanimously|has|again)){0,4}"
    r"\s+(?:cuts?|raises?|raised|lowers?|lowered|hikes?|hiked|reduced|reduces)\b|美联储\s*(?:宣布)?(?:加息|降息|上调政策利率|下调政策利率)",
    re.I,
)
EMERGENCY = re.compile(r"\b(intermeeting|unscheduled rate|emergency rate|emergency liquidity|market-wide trading halt|index circuit breaker)\b|紧急降息|紧急加息|紧急流动性|全市场停牌", re.I)
MARKET_WORDS = re.compile(r"\b(stocks?|shares?|crypto|bitcoin|equities|markets?|fed|central bank|interest rate|inflation|earnings|tariff|economy|exports?|oil|sanctions?)\b|股市|美股|港股|a股|比特币|加密|期货|期权|原油|通胀|关税|财报|股价|央行|利率", re.I)
CORE_RELEASE = re.compile(r"\b(fomc statement|monetary policy decision|consumer price index|employment situation|petroleum status report|nonfarm payroll|personal income and outlays)\b|利率决议|原油库存公布|消费者价格指数|就业报告", re.I)
COMPANIES = {"TSLA": r"\btesla\b|特斯拉", "AAPL": r"\bapple\b|苹果公司", "MSFT": r"\bmicrosoft\b|微软",
             "NVDA": r"\bnvidia\b|英伟达"}
MACRO_THRESHOLDS = {item[0]: item[-1] for item in MACRO}
RISK_TARGETS = {
    "利率": ("US2Y", "QQQ", "GOLD"), "通胀": ("US2Y", "QQQ", "GOLD"),
    "就业": ("US2Y", "SPX"), "原油": ("WTI", "BRENT"),
    "地缘": ("VIX", "GOLD", "BRENT"), "加密": ("BTC", "ETH"),
    "增长": ("SPX", "CSI300"), "监管": ("VIX",),
}


def canonical_link(link):
    url = urlsplit(link)
    query = [(k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in {"cmp", "ref", "referrer", "guccounter", "ocid", "ncid", "ito"}]
    return urlunsplit((url.scheme, url.netloc.lower(), url.path.rstrip("/") or "/", urlencode(query), ""))


def origin(row):
    kind = row.get("sourceKind")
    if kind in {"official", "media", "social", "demo"}:
        return kind
    source = row.get("source", "")
    if row.get("type") == "release" or any(key in source for key in ("美联储", "欧洲央行", "英国央行", "统计局", "能源信息署", "经济分析局", "证监")):
        return "official"
    return "social" if source.startswith("X ") else "media"


def fact_for(row):
    return {
        "source": row.get("source") or "来源待核",
        "link": row.get("link") or "",
        "time": row.get("published"),
        "kind": origin(row),
        "text": row.get("title", "")[:250],
    }


def score(stars, strength, horizon, basis, pairs=(), no_direction=None, confidence=None):
    names = [dict(id=code, name=ASSET_NAMES.get(code, code), direction=direction) for code, direction in pairs]
    bias = "，".join(item["name"] + item["direction"] for item in names)
    if no_direction:
        bias = no_direction
    return dict(stars=stars, strength=strength, horizon=horizon, basis=basis, targets=names,
                conclusion=bias, confidence=confidence or ("中" if stars >= 4 else "低"),
                assessment="direction" if any(item["direction"] in {"偏涨", "偏跌", "平盘"} for item in names)
                else "risk" if stars >= 3 else "limited")


def rate_targets(up):
    return (("US2Y", "偏涨"), ("DXY", "偏涨"), ("GOLD", "偏跌"), ("QQQ", "偏跌")) if up else (
        ("US2Y", "偏跌"), ("DXY", "偏跌"), ("GOLD", "偏涨"), ("QQQ", "偏涨"))


def risk_result(stars, topic, basis, *, assets=None, horizon="公布后 30 分钟至当日", prefix=""):
    codes = assets if assets is not None else RISK_TARGETS.get(topic, ("SPX", "VIX"))
    directions = {"VIX": "偏涨", "GOLD": "偏涨", "BRENT": "偏涨", "WTI": "偏涨", "US2Y": "偏涨", "DXY": "偏涨"}
    if topic in {"利率", "通胀"}:
        directions["GOLD"] = "偏跌"
    return score(stars, "中" if stars >= 4 else "小", horizon, basis,
                 tuple((code, directions.get(code, "偏跌")) for code in codes), confidence="低") | {
                     "basis": basis + " 以事件不确定性抬升为基准情景，风险资产承压、避险溢价提高。预测信心低，等待新增事实验证。",
                 }


def official_result(row, kind):
    facts = row.get("officialFacts") or {}
    if kind != "official":
        return None
    if facts.get("kind") == "fed":
        action = facts["action"]
        label = {"hold": "维持", "raise": "上调至", "cut": "下调至"}[action]
        evidence = f"官方决议{label}联邦基金利率目标区间 {facts['low']:g}%–{facts['high']:g}%。"
        dissent = set(facts.get("dissent") or [])
        if action in {"raise", "cut"}:
            return score(5, "大", "公布后 30 分钟至当日",
                         evidence + "政策利率实际变动先作用于短端利率和美元，实际幅度取决于事前定价。",
                         rate_targets(action == "raise"))
        if len(dissent) == 1:
            up = dissent == {"raise"}
            side = "加息" if up else "降息"
            vote = facts.get("vote")
            count = f"{vote[1]} 张反对票，" if vote else ""
            return score(5, "大", "公布后 30 分钟至当日",
                         evidence + "声明记载" + count + f"已披露的反对意见偏向{side}，使短端利率预期偏{'紧' if up else '松'}。",
                         rate_targets(up), confidence="中")
        if not dissent and facts.get("inflationElevated"):
            return score(5, "大", "公布后 30 分钟至当日",
                         evidence + "声明仍指出通胀偏高，政策宽松受约束。该措辞可能已计价。",
                         rate_targets(True), confidence="低")
        return risk_result(5, "利率", evidence + "政策维持，基准情景为宽松预期受约束。",
                           prefix="政策利率维持，")
    if facts.get("kind") == "pce":
        actual, previous = facts["value"], facts.get("previous")
        total, total_previous = facts.get("total"), facts.get("totalPrevious")
        evidence = f"美国经济分析局公布核心个人消费支出物价指数环比 {actual:g}%。"
        if previous is not None:
            evidence += f"同一份报告所列前月为 {previous:g}%。"
        if total is not None and total_previous is not None:
            evidence += f"总量指标由 {total_previous:g}% 变为 {total:g}%。"
        if previous is not None and actual != previous:
            up = actual > previous
            return score(5, "大", "公布后 30 分钟至当日", evidence +
                         f"核心通胀{'加快' if up else '放缓'}，通过利率预期传导。这里比较前值，市场预期另行核对。",
                         rate_targets(up), confidence="低")
        if total is not None and total_previous is not None and total != total_previous:
            return score(5, "大", "公布后 30 分钟至当日", evidence +
                         "总量通胀提供边际信号，核心变化未确认同方向，判断信心较低。",
                         rate_targets(total > total_previous), confidence="低")
        return risk_result(5, "通胀", evidence + "通胀读数未显示明确降温，基准情景为宽松空间受约束。")
    return None


def macro_result(row, topic):
    metric = row.get("metric") or {}
    delta = metric.get("surprise")
    if delta is None and metric.get("value") is not None and metric.get("expected") is not None:
        delta = metric["value"] - metric["expected"]
    if not isinstance(delta, (int, float)) or metric.get("value") is None or metric.get("expected") is None:
        return None
    code = metric.get("id", "")
    threshold = MACRO_THRESHOLDS.get(code)
    core = code in {"CPI", "CORECPI", "PCE", "NFP", "UNRATE", "GDP", "FED_RATE"}
    material = core or threshold and abs(delta) + 1e-9 >= threshold and not row.get("observedOnly")
    stars = 5 if material and not row.get("isRevision") else 4
    scale = "大" if stars == 5 else "中"
    unit = metric.get("unit") or ""
    diff_unit = "个百分点" if unit == "%" else unit
    basis = f"实际 {metric['value']:g} {unit}，预期 {metric['expected']:g} {unit}，预期差 {delta:+g} {diff_unit}。"
    if code == "FEDFUNDS":
        pairs = rate_targets(delta > 0) if abs(delta) > 1e-9 else (("US2Y", "平盘"), ("DXY", "平盘"))
        return score(2, "小", "下一个交易时段", basis + "这是有效利率月均历史观察，新增政策信号有限。", pairs, confidence="低")
    if abs(delta) < 1e-9:
        return score(stars, "小", "公布后 30 分钟", basis + "数据符合预期，基准预测为短线平盘，直接新增冲击小。",
                     tuple((code, "平盘") for code in RISK_TARGETS.get(topic, ("SPX",))), confidence="中")
    if code in {"CPI", "CORECPI", "PCE"}:
        return score(stars, scale, "公布后 30 分钟至当日", basis + " 美国通胀通过利率预期传导。", rate_targets(delta > 0))
    if code == "OILSTOCK":
        direction = "偏跌" if delta > 0 else "偏涨"
        return score(stars, scale, "公布后 30 分钟至当日", basis + " 商业库存偏差影响近月供需判断。",
                     (("WTI", direction), ("BRENT", direction)))
    if code in {"NFP", "UNRATE"}:
        strong = delta > 0 if code == "NFP" else delta < 0
        pairs = (("US2Y", "偏涨"), ("DXY", "偏涨"), ("GOLD", "偏跌")) if strong else (
            ("US2Y", "偏跌"), ("DXY", "偏跌"), ("GOLD", "偏涨"))
        return score(stars, scale, "公布后 30 分钟至当日", basis + " 就业意外主要改变短端利率定价。", pairs)
    if code == "CN_PMI":
        direction = "偏涨" if delta > 0 else "偏跌"
        return score(stars, scale, "公布后首个交易日", basis + " 制造业景气偏差优先影响周期与中国权益预期。",
                     (("CSI300", direction), ("HSI", direction)))
    if code == "CN_LPR":
        direction = "偏涨" if delta < 0 else "偏跌"
        return score(stars, scale, "公布后首个交易日", basis + " 信贷成本预期变化首先传导至中国权益。",
                     (("CSI300", direction), ("HSI", direction)))
    if code == "FED_RATE":
        return score(5, "大", "公布后 30 分钟至当日", basis + "政策目标利率相对预期的偏差传导至短端利率。", rate_targets(delta > 0))
    if code in {"ECB_RATE", "BOJ_RATE"}:
        tighter = delta > 0
        return score(stars, scale, "公布后 30 分钟至当日", basis + "海外政策意外收紧或放松会改变全球融资与风险承担，采用跨市场基准情景。",
                     (("SPX", "偏跌" if tighter else "偏涨"), ("QQQ", "偏跌" if tighter else "偏涨"), ("VIX", "偏涨" if tighter else "偏跌")), confidence="低")
    if code == "CN_CPI":
        direction = "偏跌" if delta > 0 else "偏涨"
        return score(stars, scale, "公布后首个交易日", basis + "价格压力意外走高会压缩宽松空间。",
                     (("CSI300", direction), ("HSI", direction)), confidence="低")
    if code == "GDP":
        direction = "偏涨" if delta > 0 else "偏跌"
        return score(stars, scale, "公布后首个交易日", basis + "增长预期先作用于周期需求。",
                     (("COPPER", direction), ("WTI", direction)), confidence="低")
    if code == "CN_GDP":
        direction = "偏涨" if delta > 0 else "偏跌"
        return score(stars, scale, "公布后首个交易日", basis + "中国增长相对预期的偏差影响权益盈利与周期需求预期。",
                     (("CSI300", direction), ("HSI", direction), ("COPPER", direction)), confidence="低")
    return risk_result(stars, topic, basis + "增长、价格与政策路径可能同时改变。",
                       assets=("CSI300", "HSI") if code.startswith("CN_") else None)


def headline_result(row, topic, kind):
    title = row.get("title", "")
    context = (title + " " + (row.get("summary") or "")[:700]).strip()
    tentative = bool(TENTATIVE.search(title) or NEGATED.search(title) or FORWARD_RATE.search(title))
    official = kind == "official"
    emergency = EMERGENCY.search(title)
    restriction = re.search(
        r"\b(?:treasury|fincen|sec|regulators?)\b.{0,65}\b(?:moves? to cut off|cuts? off|bans?|blocks?|shuts? down)\b.{0,55}\b(?:crypto|cryptocurrency|digital.asset|bitcoin)\b.{0,25}\b(?:exchanges?|trading platforms?)\b|"
        r"(?:财政部|金融犯罪执法局|证监|监管).{0,30}(?:切断|封禁|禁止|关闭|限制).{0,25}(?:加密|虚拟资产).{0,12}(?:交易所|交易平台)", title, re.I)
    lifted = re.search(r"\b(?:lifts?|removes?|rescinds?|overturns?|reverses?|ends?|eases?|cancels?)\b.{0,35}\b(?:bans?|blocks?|restrictions?|prohibitions?|sanctions?)\b|"
                       r"\b(?:scraps?|abandons?|drops?)\b.{0,30}\b(?:plans?|proposals?)\b|(?:解除|撤销|取消|放松).{0,18}(?:禁令|封禁|限制|制裁)", title, re.I)
    if restriction and not lifted:
        denied = re.search(r"\b(?:denies?|denied|not|never|no|won['’]t|rules? out)\b.{0,65}\b(?:cut off|ban|block|shut|restrict)\b|否认|不会|不打算|并未|没有|不(?:再|曾)?(?:限制|禁止|切断|封禁|关闭)", title, re.I)
        if denied:
            return score(2, "小", "首个交易时段", "标题否认或排除新的限制行动，不能按已发生的监管收紧判断。",
                         no_direction="未确认新增监管收紧，预计直接冲击有限。", confidence="低")
        unconfirmed = tentative or kind == "social"
        basis = "标题涉及财政或监管机构限制加密交易所的业务或金融通道；渠道可达性下降和资金迁移风险，短线对加密风险偏好不利。"
        basis += "行动尚待确认，不视为已经生效。" if unconfirmed else "具体生效时间和适用范围须核对原始公告。"
        if not official:
            basis += "当前依据为来源转述，未独立证实违法指控。"
        return score(3 if unconfirmed else 4, "中", "消息后 30 分钟至首个交易时段", basis,
                     (("BTC", "偏跌"), ("ETH", "偏跌")), confidence="中" if official else "低")
    jobs = re.search(r"\b(?:U\.S\.|US|United States)(?:\s+economy)?\s+(added|adds|lost|shed)\s+([\d,]+)\s+jobs\b", title, re.I)
    if jobs and not tentative:
        actual = int(jobs[2].replace(",", "")) * (-1 if jobs[1].lower() in {"lost", "shed"} else 1)
        above = re.search(r"more\s+than\s+expected|blowing\s+past|exceed.{0,25}expect|beat.{0,25}(?:estimate|forecast)", title, re.I)
        below = re.search(r"less\s+than\s+expected|below.{0,25}(?:estimate|forecast)|miss.{0,25}(?:estimate|forecast)", title, re.I)
        if above or below:
            strong = bool(above) if actual >= 0 else not bool(above)
            return score(5 if official else 4, "大" if official else "中", "公布后 30 分钟至当日",
                         f"标题披露美国就业变动 {actual / 10000:g} 万人，并说明{'高于' if above else '低于'}预期。就业预期差优先传导至短端利率。" +
                         ("" if official else "该数字为媒体转述，仍需核对官方发布。"), rate_targets(strong), confidence="中" if official else "低")
    if emergency and official and not tentative:
        return score(5, "大", "公布后 30 分钟至当日", "官方标题明确出现“" + emergency[0] + "”。",
                     (("VIX", "偏涨"), ("SPX", "偏跌"), ("GOLD", "偏涨")))
    if row.get("type") == "release":
        metric = row.get("metric") or {}
        value = metric.get("value")
        basis = f"官方观察值 {value:g} {metric.get('unit', '')}。" if isinstance(value, (int, float)) else "官方数据有新观察值。"
        previous = metric.get("previous")
        code = metric.get("id")
        if code == "FEDFUNDS":
            pairs = rate_targets(value > previous) if isinstance(value, (int, float)) and isinstance(previous, (int, float)) and value != previous else (("US2Y", "平盘"), ("DXY", "平盘"))
            return score(2, "小", "下一个交易时段", basis + "该指标是历史月均有效利率，新增政策信号有限。", pairs, confidence="低")
        stars = 5 if code in {"CPI", "CORECPI", "PCE", "NFP", "UNRATE", "GDP", "FED_RATE"} and not row.get("isRevision") else 4
        if isinstance(value, (int, float)) and isinstance(previous, (int, float)) and value != previous:
            basis += f"与前值 {previous:g} 比较，差值 {value - previous:+g}。"
            if code in {"CPI", "CORECPI", "PCE"}:
                return score(stars, "大" if stars == 5 else "中", "公布后 30 分钟至当日", basis + "价格读数变化影响短端利率，未取得市场预期时仅比较前值。", rate_targets(value > previous), confidence="低")
            if code in {"NFP", "UNRATE"}:
                stronger = value > previous if code == "NFP" else value < previous
                return score(stars, "大" if stars == 5 else "中", "公布后 30 分钟至当日", basis + "就业边际变化影响利率路径，此处比较前值。", rate_targets(stronger), confidence="低")
            if code == "FED_RATE":
                return score(5, "大", "公布后 30 分钟至当日", basis + "政策目标利率实际变化先作用于短端利率，市场预期另行核对。", rate_targets(value > previous), confidence="低")
            if code in {"CN_LPR", "ECB_RATE", "BOJ_RATE"}:
                easing = value < previous
                targets = (("CSI300", "偏涨" if easing else "偏跌"), ("HSI", "偏涨" if easing else "偏跌")) if code == "CN_LPR" else (
                    ("SPX", "偏涨" if easing else "偏跌"), ("VIX", "偏跌" if easing else "偏涨"))
                return score(4, "中", "公布后首个交易时段", basis + "根据前次利率判断融资条件边际变化，市场预期另行核对。", targets, confidence="低")
            if code in {"GDP", "CN_GDP"}:
                direction = "偏涨" if value > previous else "偏跌"
                targets = (("CSI300", direction), ("HSI", direction)) if code == "CN_GDP" else (("COPPER", direction), ("WTI", direction))
                return score(stars, "中", "公布后首个交易时段", basis + "根据前值判断增长边际变化，尚未取得市场预期。", targets, confidence="低")
            if code in {"OILSTOCK", "CN_PMI"}:
                direction = "偏涨" if (value < previous if code == "OILSTOCK" else value > previous) else "偏跌"
                targets = ("WTI", "BRENT") if code == "OILSTOCK" else ("CSI300", "HSI")
                return score(4, "中", "公布后首个交易日", basis + "前值用于判断供需或景气变化。", tuple((item, direction) for item in targets), confidence="低")
        return risk_result(stars, topic, basis + "尚无同口径市场预期，采用该事件的基准情景。")
    if tentative:
        related = MARKET_WORDS.search(context) or topic in {"利率", "原油", "地缘", "监管", "通胀", "就业", "加密"} or re.search(r"\bopec\b|减产|增产", context, re.I)
        if not NEGATED.search(title):
            if re.search(r"cut.{0,25}rates?|降息", title, re.I):
                return score(3, "中", "消息后 1–3 小时", "标题涉及尚未确认的降息。以宽松预期上升为预测依据，信心低。", rate_targets(False), confidence="低")
            if re.search(r"rais.{0,25}rates?|加息", title, re.I):
                return score(3, "中", "消息后 1–3 小时", "标题涉及尚未确认的加息。以紧缩预期上升为预测依据，信心低。", rate_targets(True), confidence="低")
            if topic == "原油" and re.search(r"production cuts?|cuts? output|减产", title, re.I):
                return score(3, "中", "消息后 1–3 小时", "标题涉及尚未确认的减产，基准预测为供应预期收紧。", (("WTI", "偏涨"), ("BRENT", "偏涨")), confidence="低")
        if related:
            return risk_result(3, topic, "标题措辞表明行动或结果尚待确认。", horizon="首条消息后 1–3 小时")
        return score(1, "小", "当日", "消息仍待确认，暂未见对监控市场的直接联系。",
                     no_direction="未见对监控标的的直接冲击。")

    rules = [
        (r"\b(?:cut(?:s)? (?:interest |policy )?rates?|lowers? the target range)\b|下调政策利率|宣布降息",
         (("US2Y", "偏跌"), ("DXY", "偏跌"), ("GOLD", "偏涨")), "利率下降通过短端收益率和美元传导。"),
        (r"\b(?:rais(?:e|es|ed) (?:interest |policy )?rates?|raises? the target range)\b|上调政策利率|宣布加息",
         (("US2Y", "偏涨"), ("DXY", "偏涨"), ("GOLD", "偏跌")), "利率上升通过短端收益率和美元传导。"),
        (r"\b(?:oil|opec|crude|strait|hormuz)\b.{0,70}\b(?:production cuts?|supply disruption|halts? shipments?|blocked|cuts? output)\b|原油供应中断|油轮停航|确认减产|宣布减产",
         (("WTI", "偏涨"), ("BRENT", "偏涨")), "供给收缩或运输受阻会提高近月供应风险溢价。"),
        (r"\b(?:opec|oil|crude)\b.{0,70}\b(?:production increases?|increases? output|boosts? production)\b|宣布增产|确认增产",
         (("WTI", "偏跌"), ("BRENT", "偏跌")), "增产缓解近月供应紧张。"),
        (r"\b(?:sec|regulator)\b.{0,75}\bapproves?\b.{0,45}\b(?:bitcoin|spot btc)\b.{0,25}\betf\b|批准比特币现货etf",
         (("BTC", "偏涨"),), "批准扩大受监管渠道的可达性，短期通常改善需求预期。"),
        (r"\b(?:imposes?|raises?)\b.{0,45}\btariffs?\b|宣布加征关税|正式提高关税",
         (("SPX", "偏跌"), ("VIX", "偏涨")), "关税提高成本和政策不确定性。"),
        (r"\b(?:lifts?|removes?|cuts?)\b.{0,45}\btariffs?\b|宣布取消关税|正式下调关税",
         (("SPX", "偏涨"), ("VIX", "偏跌")), "关税下调缓和成本和政策风险。"),
        (r"\b(?:reopens?|reopened|resumes? traffic through)\b.{0,45}\b(?:strait of hormuz|major oil terminal)\b|霍尔木兹海峡恢复通航|油港正式恢复运营",
         (("WTI", "偏跌"), ("BRENT", "偏跌")), "恢复通航或油港运营缓和近月供给风险。"),
    ]
    for pattern, pairs, explanation in rules:
        matched = re.search(pattern, title, re.I)
        if matched:
            action = US_RATE_ACTION.search(title)
            fed_near_action = action and action.start() <= matched.start() <= action.end() + 10
            official_fed = official and "美联储" in (row.get("source") or "") and matched.start() == 0
            if pairs[0][0] == "US2Y" and not (fed_near_action or official_fed):
                return score(4, "中", "公布后 30 分钟至当日", "标题明确出现“" + matched[0] + "”。海外利率首先作用于当地资产。",
                             (("SPX", "偏跌"), ("VIX", "偏涨")) if pairs[0][1] == "偏涨" else (("SPX", "偏涨"), ("VIX", "偏跌")),
                             confidence="低") | {"basis": "标题明确出现“" + matched[0] + "”。以全球融资条件随海外政策同向收紧或放松为跨市场基准情景，信心低。"}
            stars = 5 if official and (pairs[0][0] == "US2Y" or re.search(r"supply disruption|blocked|供应中断|停航", matched[0], re.I)) else 4
            return score(stars, "大" if stars == 5 else "中", "消息后 30 分钟至当日",
                         "标题明确出现“" + matched[0] + "”。" + explanation, pairs)

    for ticker, pattern in COMPANIES.items():
        if re.search(pattern, title, re.I):
            beat = re.search(r"\b(?:beats?|tops?|exceeds?|misses?)\b.{0,30}\b(?:estimates?|expectations?|forecasts?)\b|超出预期|不及预期", title, re.I)
            if beat and re.search(r"\b(earnings|revenue|profit|eps|sales|guidance)\b|财报|净利|营收|业绩", title, re.I):
                direction = "偏跌" if "miss" in beat[0].lower() or "不及" in beat[0] else "偏涨"
                return score(4, "中", "首个交易时段", "标题明确给出公司数据相对预期的方向。", ((ticker, direction),))
            return risk_result(3, topic, "标题明确涉及该公司，尚无量化预期差。", assets=(ticker,), horizon="首个交易时段")
    if topic in {"通胀", "就业", "利率", "原油", "增长", "地缘", "监管"} and (
        MARKET_WORDS.search(title) or official or topic == "地缘"
    ):
        stars = 5 if official and CORE_RELEASE.search(title) else 3
        return risk_result(stars, topic, "原文未提供足够的可比数据或已完成行动。")
    if MARKET_WORDS.search(context):
        return score(2, "小", "首个交易时段", "存在市场相关词，但缺少明确的新行动、规模或可比较数据。",
                     no_direction="相关消息的新增冲击预计较小。")
    return score(1, "小", "当日", "当前内容没有明确关联到监控标的、政策行动或供需变化。",
                 no_direction="未见对监控标的的直接冲击。")


def rank_event(row):
    topic = row.get("topic") or "综合"
    kind = origin(row)
    result = macro_result(row, topic) or official_result(row, kind) or headline_result(row, topic, kind)
    if row.get("observedOnly"):
        result["stars"] = min(result["stars"], 2)
        result["basis"] += " 这是历史观察值补录，尚未核实原始公布时刻，不作为新发布新闻。"
    if kind == "social" and result["stars"] > 3:
        result["stars"] = 3
        result["basis"] += " 原帖主张尚待独立公告核验，来源约束为 3 星。"
    analysis = impact_for(topic, row.get("market"))
    evidence = [fact for fact in (row.get("evidence") or [fact_for(row)]) if not fact.get("derived")]
    if row.get("officialFacts") and kind == "official":
        evidence.append({**fact_for(row), "text": result["basis"], "derived": True})
    assets = list(dict.fromkeys([target["id"] for target in result["targets"]] + analysis["assets"]))
    if result["stars"] == 1:
        assets = []
        analysis.update(path="当前信息缺少直接影响盈利、政策或供需的事件。", watch="仅在后续出现可核对的市场联系时更新结论。",
                        caveat="结论针对当前披露内容和已监控市场。")
    analysis.update(assets=assets, bias=result["conclusion"], confidence=result["confidence"],
                    horizon=result["horizon"], strength=result["strength"], targets=result["targets"], assessment=result["assessment"])
    previous = row.get("prediction")
    history = list(row.get("predictionHistory") or [])
    revised = bool(previous and row.get("analysisVersion", ANALYSIS_VERSION) < ANALYSIS_VERSION and previous.get("conclusion") != result["conclusion"])
    if revised:
        history = [*history, previous][-5:]
    prediction = dict(previous if previous and not revised else {
        "conclusion": result["conclusion"], "targets": result["targets"], "horizon": result["horizon"],
        "confidence": result["confidence"], "created": time.time() if revised else row.get("analysedAt") or time.time(), "basis": result["basis"],
        "published": row.get("published"),
    })
    if not prediction.get("published"):
        prediction["published"] = row.get("published")
    if row.get("publicationKind") is not None and prediction.get("published") != row.get("published"):
        prediction["published"] = row.get("published")
    delay = prediction["created"] - (prediction.get("published") or prediction["created"])
    prediction["timing"] = "历史补评" if delay > 900 else "延迟分析" if delay > 120 else "即时分析"
    if row.get("observedOnly"):
        prediction["timing"] = "观察值补录"
    if revised:
        prediction["revisionReason"] = "规则与术语核验后校订，原判断保留供对照"
    return {**row, "sourceKind": kind, "stars": result["stars"], "level": LEVEL[result["stars"]],
            "reason": result["basis"], "gradeRule": STAR_POLICY[result["stars"]], "prediction": prediction,
            "analysis": analysis, "evidence": evidence, "analysisVersion": ANALYSIS_VERSION, "predictionHistory": history}
