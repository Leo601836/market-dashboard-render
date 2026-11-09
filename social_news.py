import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime

from providers import classify_title, parse_timestamp


DEFAULT_HANDLES = ("elonmusk", "realDonaldTrump", "federalreserve", "USTreasury", "SECGov", "cz_binance", "binance", "coinbase")


def monitored_handles():
    raw = os.getenv("DASHBOARD_X_HANDLES")
    parts = re.split(r"[\s,;]+", raw) if raw else DEFAULT_HANDLES
    values = {}
    for value in parts:
        value = value.strip("@")
        if re.fullmatch(r"[A-Za-z0-9_]{1,15}", value):
            values.setdefault(value.lower(), value)
    return list(values.values())[:18]


def get_x_json(params, token):
    url = "https://api.x.com/2/tweets/search/recent?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": "LocalMarketDashboard/2.0"})
    request.add_unredirected_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(request, timeout=12) as response:
        body = response.read(2 * 1024 * 1024 + 1)
    if len(body) > 2 * 1024 * 1024:
        raise ValueError("X 响应过大")
    return json.loads(body)


def parse_posts(body, allowed):
    people = {item["id"]: item.get("username", "") for item in body.get("includes", {}).get("users", [])}
    rows = []
    for post in body.get("data") or []:
        code, author = post.get("id", ""), people.get(post.get("author_id"), "")
        if not code.isdigit() or author.lower() not in allowed:
            continue
        text = " ".join((post.get("text") or "").split())
        if not text:
            continue
        topic, _, _ = classify_title(text, "社交")
        rows.append({
            "type": "news", "title": "@" + author + " · " + text[:205], "source": "X @" + author,
            "link": "https://x.com/" + author + "/status/" + code, "published": parse_timestamp(post.get("created_at")),
            "topic": topic, "market": "", "summary": text[:700], "sourceKind": "social", "postId": code,
        })
    return rows


class SocialNews:
    def __init__(self):
        self.handles = monitored_handles()
        self.token = os.getenv("DASHBOARD_X_BEARER_TOKEN", "").strip()
        self.state = {}

    def read(self):
        if not self.token or not self.handles:
            return [], self.state, None
        allowed = {handle.lower() for handle in self.handles}
        pending = self.state.get("pending")
        now = time.time()
        iso = lambda stamp: datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        bounds = pending["bounds"] if pending else {"end_time": iso(now - 15)}
        if not pending:
            if self.state.get("id"):
                bounds["since_id"] = self.state["id"]
            else:
                bounds["start_time"] = self.state.get("after") or iso(now - 86400)
        params = {
            "query": "(" + " OR ".join("from:" + handle for handle in self.handles) + ") -is:retweet",
            "max_results": "100", "tweet.fields": "created_at,author_id",
            "expansions": "author_id", "user.fields": "username",
            **bounds,
        }
        if pending:
            params["next_token"] = pending["token"]
        rows = []
        top = pending.get("top") if pending else self.state.get("id")
        for _ in range(4):
            try:
                body = get_x_json(params, self.token)
            except urllib.error.HTTPError as error:
                if pending and error.code == 400:
                    return rows, {key: value for key, value in self.state.items() if key != "pending"}, "分页失效，下一轮重读未完成区间"
                raise
            if body.get("errors") and not body.get("data"):
                raise ValueError("X 返回读取错误")
            rows.extend(parse_posts(body, allowed))
            seen = [item["id"] for item in body.get("data") or [] if str(item.get("id", "")).isdigit()]
            if top:
                seen.append(top)
            top = max(seen, key=int) if seen else None
            token = body.get("meta", {}).get("next_token")
            if not token:
                return rows, {"id": top, "after": bounds["end_time"]}, None
            params["next_token"] = token
        return rows, {**self.state, "pending": {"bounds": bounds, "token": token, "top": top}}, "有后续分页，下一轮继续采集"
