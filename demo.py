import math

from catalog import INSTRUMENTS, impact_for
from news_analysis import rank_event
from providers import calendar_entry, quote


def demo_quotes(state, now, start):
    base_prices = {
        "WTI": 77.4, "BRENT": 81.3, "GOLD": 2462.4, "VIX": 18.41, "US2Y": 4.02,
        "US10Y": 4.18, "DXY": 104.3, "SPX": 5802, "HSI": 20318, "CSI300": 3917, "BTC": 71330,
    }
    rows, history = [], {}
    for index, item in enumerate(INSTRUMENTS):
        code = item["id"]
        base = base_prices.get(code, 25 + index * 3.78)
        session = "demo"
        price = base * (1 + math.sin(index + (now - start) / 50) * .009)
        rows.append(quote(item, round(price, 5), now, "模拟回放", "demo",
                          prev=base / (1 + math.sin(index / 3) / 85),
                          previous_5d=base / (1 + math.sin(index / 6) / 30), session=session))
        if now == start:
            history[code] = [
                (start - 60 * step, base * (1 + math.sin(index - step / 7) * .006), session)
                for step in range(60, 0, -1)
            ]
    return state.add_quotes(rows, history, now)


def seed_demo(state, now):
    source = "演示 · 虚构数据"
    state.add_macro([
        {"id": "CORECPI", "value": 0.4, "previous": 0.2, "period": "2026-10-01", "source": source,
         "link": "", "published": now - 1900, "series": [["2026-07-01", .2], ["2026-08-01", .3], ["2026-09-01", .2], ["2026-10-01", .4]]},
        {"id": "NFP", "value": 18.9, "previous": 15.1, "period": "2026-10-01", "source": source, "link": ""},
        {"id": "CN_PMI", "value": 50.3, "previous": 49.8, "period": "2026-10-01", "source": source, "link": ""},
        {"id": "OILSTOCK", "value": -340, "previous": 220, "period": "2026-10-30", "source": source, "link": ""},
    ], now)
    state.settings["expectations"] = {"CORECPI": {"2026-10-01": 0.2}}
    for index, (title, topic, level) in enumerate([
        ("美国核心 CPI 超预期", "通胀", "P0"),
        ("产油地区确认原油供应中断", "原油", "P1"),
        ("社区活动今日开幕", "综合", "P2"),
    ]):
        identifier = f"demo-{index}"
        state.news[identifier] = {
            "id": identifier, "title": title, "type": "news", "source": source, "topic": topic,
            "market": "美国", "level": level, "published": now - 1900 - 60 * index,
            "reason": "回放示例，用于查看评级和分析", "summary": "样例事件与行情用于展示界面和交互。",
            "sourceKind": "demo",
            "analysis": impact_for(topic, "美国", surprise=0.2 if index == 0 else None, title=title),
        }
        if index == 0:
            state.news[identifier]["metric"] = {
                **state.macro["CORECPI"], "name": "美国核心 CPI 环比", "unit": "%", "expected": .2, "surprise": .2,
            }
        state.news[identifier] = rank_event(state.news[identifier])
    state.add_calendar([
        calendar_entry("美国 PCE 发布演示", "通胀", "美国", now + 3600, "", source),
        calendar_entry("美联储利率决议演示", "利率", "美国", now + 24 * 3600, "", source),
    ], now)
    state.add_options("demo", [{
        "id": "SPY-DEMO", "name": "SPY 示例看涨期权", "market": "美股", "kind": "期权",
        "currency": "USD", "price": 4.21, "bid": 4.19, "ask": 4.23, "iv": 19.3,
        "volume": 341, "interest": 1191, "time": now, "source": source, "quality": "demo",
    }])
    state.instruments["SPY-DEMO"] = {"id": "SPY-DEMO", "name": "SPY 示例看涨期权", "market": "美股",
                                    "kind": "期权", "currency": "USD", "ticker": None}
    count = demo_quotes(state, now, now)
    state.source("demo", "模拟回放", "ok", count, interval=1, now=now)
