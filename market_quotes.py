import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from zoneinfo import ZoneInfo

from providers import download, number, percent, positive, quote


ZONES = {"A股": "Asia/Shanghai", "港股": "Asia/Hong_Kong", "美股": "America/New_York"}


def public_symbol(item):
    market = item.get("directoryMarket") or item.get("market")
    code = item.get("ticker") or item.get("id", "")
    if item.get("kind") not in {"正股", "ETF", "REIT"}:
        return None
    if market == "A股" and re.fullmatch(r"\d{6}\.(?:SS|SZ|BJ)", code):
        return {"SS": "sh", "SZ": "sz", "BJ": "bj"}[code[-2:]] + code[:6]
    if market == "港股" and re.fullmatch(r"\d{1,5}\.HK", code):
        return "hk" + code.split(".")[0].zfill(5)
    if market == "美股" and re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", code):
        return "us" + code
    return None


def parse_public_quotes(body, mapping, now=None):
    now = time.time() if now is None else now
    text = body.decode("gb18030")
    rows = []
    for key, raw in re.findall(r'\bv_([A-Za-z0-9_.-]+)="([^"\r\n]*)"', text):
        item = mapping.get(key)
        fields = raw.split("~")
        if not item or len(fields) < 36:
            continue
        market = item.get("directoryMarket") or item["market"]
        price, previous = positive(fields[3]), positive(fields[4])
        if price is None or previous is None:
            continue
        formats = ("%Y%m%d%H%M%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S")
        local = None
        for pattern in formats:
            try:
                local = datetime.strptime(fields[30], pattern).replace(tzinfo=ZoneInfo(ZONES[market]))
                break
            except ValueError:
                pass
        if local is None or not 0 < local.timestamp() <= now + 30:
            continue
        day = percent(price, previous)
        reported = number(fields[32])
        if reported is not None and abs(reported - day) > .04:
            continue
        end = local.replace(hour=15 if market == "A股" else 16, minute=0, second=0).timestamp()
        rows.append(quote(item, price, local.timestamp(), "腾讯财经 · 参考行情", "reference", prev=previous,
                          session="public:" + market + ":" + local.date().isoformat(), end=end,
                          quoteTimeKind="来源更新时间"))
    return rows


def public_stock_quotes(items):
    mapping = {key: item for item in items if (key := public_symbol(item))}
    symbols = list(mapping)
    if not symbols:
        return [], 0
    def read(keys):
        body = download("https://qt.gtimg.cn/q=" + ",".join(keys), timeout=12,
                        headers={"Referer": "https://gu.qq.com/"})
        return parse_public_quotes(body, mapping)
    rows, errors = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for future in as_completed([pool.submit(read, symbols[i:i + 300]) for i in range(0, len(symbols), 300)]):
            try:
                rows.extend(future.result())
            except (OSError, ValueError) as error:
                errors.append(error)
    if not rows and errors:
        raise errors[0]
    return rows, len(mapping)
