import re
from datetime import date

from catalog import impact_for
from engine import MACRO_BY_ID
from providers import classify_title, number, percent, positive, quote, safe_link
from symbols import supported


def field(data, key, limit, required=False):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"字段 {key} 无效")
    return value.strip()


def rows(body, key, limit):
    values = body.get(key, [])
    if not isinstance(values, list) or len(values) > limit or any(not isinstance(item, dict) for item in values):
        raise ValueError(f"{key} 数组无效")
    return values


def parse_bridge(body, instruments, now, directory=None):
    quotes, macro, news, options, new = [], [], [], [], {}
    for row in rows(body, "quotes", 200):
        code = field(row, "id", 40, True)
        if not re.fullmatch(r"[A-Za-z0-9.^=_-]{1,40}", code):
            raise ValueError("标的代码格式无效")
        existing = new.get(code) or instruments.get(code)
        item = existing or (directory.lookup(code, instruments) if directory else None) or {
            "id": code, "name": field(row, "name", 80, True), "market": field(row, "market", 25, True),
            "kind": field(row, "kind", 20, True), "currency": field(row, "currency", 10, True), "ticker": None,
        }
        if not supported(item):
            raise ValueError("此标的不在选定市场范围")
        price, stamp = positive(row.get("price")), positive(row.get("time"))
        quality = field(row, "quality", 12, True)
        source = field(row, "source", 55, True)
        session = field(row, "session", 45)
        end = positive(row.get("sessionEnd"))
        contract = field(row, "contract", 32)
        if price is None or stamp is None or not now - 31 * 86400 <= stamp <= now + 30 or quality not in {"live", "reference", "daily"}:
            raise ValueError("价格、Unix 秒或时效标记无效")
        if quality == "live" and not session:
            raise ValueError("实时行情须附同一交易时段标识")
        if item["kind"] == "期货" and quality == "live" and not contract:
            raise ValueError("实时期货须提供实际到期合约")
        price_row = quote(
            item, price, stamp, source, quality, prev=positive(row.get("previous")),
            previous_5d=positive(row.get("previous5d")), baseline=field(row, "baseline", 25) or "前收",
            session=(session + ":" + contract if contract else session) or None, end=end, contract=contract,
        )
        if item["kind"] == "期权":
            bid, ask = positive(row.get("bid")), positive(row.get("ask"))
            if bid is None or ask is None or ask < bid:
                raise ValueError("期权须提供有效双边报价")
            middle = (bid + ask) / 2
            price_row.update(price=middle, day=percent(middle, price_row["previous"]),
                             fiveDay=percent(middle, positive(row.get("previous5d"))),
                             bid=bid, ask=ask, iv=number(row.get("iv")), volume=number(row.get("volume")),
                             interest=number(row.get("interest")))
            options.append({**item, **price_row})
        if existing is None:
            new[code] = item
        quotes.append(price_row)

    for row in rows(body, "macro", 40):
        code = field(row, "id", 30, True)
        period = field(row, "period", 10, True)
        value = number(row.get("value"))
        if code not in MACRO_BY_ID or value is None or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", period):
            raise ValueError("指标、参考期或实际值无效")
        date.fromisoformat(period)
        published = positive(row.get("published"))
        if published and published > now + 30:
            raise ValueError("实际发布时间不能晚于当前时间")
        link = safe_link(row.get("link"))
        if not link:
            raise ValueError("金融数据须提供 HTTPS 来源")
        macro.append({
            "id": code, "period": period, "value": value, "unit": MACRO_BY_ID[code][4], "link": link,
            "published": published, "source": field(row, "source", 55, True),
            "previous": number(row.get("previous")),
        })

    for row in rows(body, "news", 50):
        title, market = field(row, "title", 230, True), field(row, "market", 25)
        link, published = safe_link(row.get("link")), positive(row.get("published"))
        if not link or not published or published > now + 30:
            raise ValueError("新闻须提供 HTTPS 原文与有效发布时间")
        topic, level, reason = classify_title(title, "经济数据")
        news.append({
            "type": "news", "title": title, "source": field(row, "source", 55, True), "link": link,
            "published": published, "market": market, "topic": topic, "level": level, "reason": reason,
            "summary": field(row, "summary", 650), "analysis": impact_for(topic, market, title=title),
        })
    return new, quotes, macro, news, options


def ingest(state, body, now):
    with state.lock:
        custom, quotes, macro, news, options = parse_bridge(body, state.instruments, now, state.directory)
        if custom:
            old = state.store.load("custom", {})
            if len(old.keys() | custom.keys()) > 500:
                raise ValueError("最多支持 500 个自定义标的")
            state.store.save({"custom": {**old, **custom}})
            state.instruments.update(custom)
            state.changed("instruments", persist=False)
        count = state.add_quotes(quotes, now=now)
        state.add_macro(macro, now)
        if news:
            state.add_news("authorized", news, now)
        if options:
            accepted = [
                {**state.instruments[code], **row}
                for code, row in state.quotes.items()
                if state.instruments[code]["kind"] == "期权" and row.get("bid") and row.get("ask")
            ]
            state.add_options("authorized", accepted)
        accepted_options = sum(
            1 for row in options
            if (current := state.quotes.get(row["id"])) and current["time"] == row["time"] and current["source"] == row["source"]
        )
        state.source("authorized", "自有授权数据", "ok", count + len(macro) + len(news), now=now)
        return {"quotes": count, "macro": len(macro), "news": len(news), "options": accepted_options}
