import html
import json
import re
import sys
import threading

from board_sources import fetch, group, us_code

BROWSER_LOCK = threading.Lock()


def browser_pages(url, section, endpoint):
    from playwright.sync_api import sync_playwright

    with BROWSER_LOCK, sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True, channel="msedge" if sys.platform == "win32" else None)
        try:
            page = browser.new_page()
            page.set_default_timeout(18000)
            response = page.goto(url, wait_until="domcontentloaded", timeout=35000)
            if response is None:
                raise ValueError("公开页面未取得服务器响应")
            data = futu_state(response.text()).get(section)
            if not isinstance(data, dict):
                raise ValueError("公开页面未返回板块数据")
            rows = list(data.get("list") or [])
            pagination = data.get("pagination") or {}
            index = 1
            while index < pagination.get("pageCount", 1):
                with page.expect_response(lambda response: endpoint in response.url) as response:
                    page.locator(".base-pagination .item.next:not(.disabled)").click()
                body = response.value.json()
                if body.get("code") != 0 or not isinstance(body.get("data"), dict):
                    raise ValueError("公开页面正常翻页未取得数据")
                current = body["data"]
                if current.get("pagination", {}).get("page") != index:
                    raise ValueError("板块分页顺序变化")
                rows.extend(current.get("list") or [])
                pagination = current.get("pagination") or pagination
                page.wait_for_function("value => document.querySelector('.base-pagination .current')?.textContent.trim() === String(value)", arg=index + 1)
                index += 1
            identity = "plateCode" if section == "plate_list" else "stockId"
            if pagination.get("pageCount", 1) > 1 and len({row.get(identity) for row in rows}) < pagination.get("total", 0):
                with page.expect_response(lambda response: endpoint in response.url) as response:
                    page.locator(".base-pagination .item").filter(has_text=re.compile(r"^\s*1\s*$")).first.click()
                body = response.value.json()
                if body.get("code") == 0:
                    rows.extend(body["data"].get("list") or [])
                    pagination = body["data"].get("pagination") or pagination
            return rows, pagination.get("total")
        finally:
            browser.close()


def futu_state(content):
    matched = re.search(r"window\.__INITIAL_STATE__\s*=\s*", content)
    if not matched:
        raise ValueError("富途公开页面未返回分类数据")
    result, _ = json.JSONDecoder().raw_decode(content[matched.end():])
    return result


def futu_catalog(market, kind):
    slug = {"A股": "cn", "港股": "hk", "美股": "us"}[market]
    link = "https://www.futunn.com/quote/" + slug + ("/concepts" if kind == "concept" else "/sector-industry")
    values, total = browser_pages(link, "plate_list", "/get-plate-list")
    metadata = {row["plateCode"]: row for row in values}
    rows = {}
    for code, detail in metadata.items():
        identifier = "futu-" + slug + "-" + code.lower()
        if identifier in rows:
            continue
        name = detail.get("plateName")
        if not name:
            continue
        label = re.sub(r"[^A-Za-z0-9]+", "-", detail.get("plateEnName") or "sector").strip("-")
        url = "https://www.futunn.com/sectors/" + label + "-" + code
        row = group(identifier, name, market, kind, "富途 · 公开板块分类", url, [])
        row.update(loader={"provider": "futu", "url": url, "code": code},
                   declaredCount=sum(detail.get(key, 0) for key in ("priceRiseCount", "priceFallCount", "priceSameCount")) or None)
        rows[identifier] = row
    if not rows:
        raise ValueError("富途分类目录未返回有效板块")
    for row in rows.values():
        row.update(catalogExpected=total, catalogAvailable=len(rows), catalogComplete=not total or len(rows) >= total)
    return list(rows.values())


def ths_catalog(kind="concept"):
    section = "gn" if kind == "concept" else "thshy"
    link = "https://q.10jqka.com.cn/" + section + "/"
    content = fetch(link, limit=5000000).decode("gb18030", "replace")
    names = dict(re.findall(r'href=["\'](?:https?:)?//q\.10jqka\.com\.cn/' + section + r'/detail/code/(\d+)/?["\'][^>]*>([^<]+)</a>', content))
    if len(names) < 20:
        raise ValueError("同花顺公开分类目录未取齐")
    rows = []
    for code, name in names.items():
        url = link + "detail/code/" + code + "/"
        row = group("ths-" + section + "-" + code, html.unescape(name).strip(), "A股", kind, "同花顺 · 公开板块分类", url, [])
        row["loader"] = {"provider": "ths", "url": url, "code": code}
        rows.append(row)
    return rows


def load_members(board):
    loader = board["loader"]
    raw = fetch(loader["url"], limit=15000000)
    if loader["provider"] == "futu":
        data = futu_state(raw.decode("utf-8"))
        if data.get("stock_info", {}).get("stockCode") != loader["code"]:
            raise ValueError("返回的板块代码与请求不一致")
        values = data.get("plate_stock") or {}
        if (values.get("pagination") or {}).get("pageCount", 1) > 1:
            records, total = browser_pages(loader["url"], "plate_stock", "/get-plate-stock")
            values = {"list": records, "pagination": {"total": total}}
        members = set()
        for row in values.get("list") or []:
            if board["market"] == "A股" and row.get("marketLabel") in {"SH", "SZ", "BJ"} and re.fullmatch(r"\d{6}", row.get("stockCode", "")):
                members.add(row["stockCode"] + {"SH": ".SS", "SZ": ".SZ", "BJ": ".BJ"}[row["marketLabel"]])
            elif board["market"] == "港股" and row.get("marketLabel") == "HK" and re.fullmatch(r"\d{1,5}", row.get("stockCode", "")):
                members.add(str(int(row["stockCode"])).zfill(4) + ".HK")
            elif board["market"] == "美股" and row.get("marketLabel") == "US":
                members.add(us_code(row["stockCode"]))
        total = values.get("pagination", {}).get("total")
        if not members and total != 0:
            raise ValueError("公开成分页未返回有效证券")
        records_read = len({row.get("stockId") or row.get("stockCode") for row in values.get("list") or []})
        complete = total is not None and records_read >= total
        return {"members": sorted(members), "declaredCount": total, "complete": complete,
                "message": "成分已取得" if complete and len(members) >= total else
                           "来源成分已取齐，当前市场匹配 " + str(len(members)) + " 项" if complete else "公开页成分，后续分页待获取"}
    content = raw.decode("gb18030", "replace")
    tables = re.findall(r"<table\b[^>]*>.*?</table\s*>", content, re.S | re.I)
    selected = [table for table in tables if "代码" in table and "名称" in table]
    codes = {code for table in selected for code in re.findall(r'stockpage\.10jqka\.com\.cn/(\d{6})(?:/|["\'])', table)}
    if not codes:
        raise ValueError("同花顺成分页未返回证券代码")
    members = [code + (".SS" if code.startswith("6") else ".BJ" if code.startswith(("4", "8", "92")) else ".SZ") for code in codes]
    pagination = re.search(r'class=["\']page_info["\'][^>]*>\s*\d+\s*/\s*(\d+)', content)
    total = re.search(r"共\s*(\d+)\s*条", content)
    complete = bool(pagination and int(pagination[1]) == 1 or total and len(members) >= int(total[1]))
    return {"members": sorted(members), "declaredCount": int(total[1]) if total else len(members) if complete else None, "complete": complete, "parserVersion": 2,
            "message": "成分已取得" if complete else "公开首页成分，后续分页待获取"}
