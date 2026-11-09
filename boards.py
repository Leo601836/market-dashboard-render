import json
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time as clock, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from board_sources import futures_boards, group, sources, us_code
from catalog import SECTORS
from providers import number
from public_boards import load_members


HOLIDAYS = {
    "A股": {"2026": "01-01 01-02 02-16 02-17 02-18 02-19 02-20 02-23 04-06 05-01 05-04 05-05 06-19 09-25 10-01 10-02 10-05 10-06 10-07"},
    "港股": {
        "2026": "01-01 02-17 02-18 02-19 04-03 04-06 04-07 05-01 05-25 06-19 07-01 10-01 10-19 12-25",
        "2027": "01-01 02-08 02-09 03-26 03-29 04-05 05-13 06-09 07-01 09-16 10-01 10-08 12-27",
    },
    "美股": {
        "2026": "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25",
        "2027": "01-01 01-18 02-15 03-26 05-31 06-18 07-05 09-06 11-25 12-24",
        "2028": "01-01 01-17 02-21 04-14 05-29 06-19 07-04 09-04 11-23 12-25",
    },
}
ZONES = {"A股": "Asia/Shanghai", "港股": "Asia/Hong_Kong", "美股": "America/New_York",
         "加密": "UTC", "期货": "America/Chicago", "ice": "Europe/London", "期权": "UTC"}
SCHEDULES = {
    "A股": "交易日 09:30（北京时间）", "港股": "交易日 09:30（香港时间）",
    "美股": "交易日 09:30（纽约时间）", "加密": "每天 00:00（协调世界时）",
    "期货": "按芝商所、洲际交易所常规时段", "期权": "跟随标的所在市场",
}


@lru_cache(maxsize=None)
def zone(market):
    return UTC if ZONES[market] == "UTC" else ZoneInfo(ZONES[market])


def is_session(market, day):
    year, day_string = day.isoformat().split("-", 1)
    return day.weekday() < 5 and day_string not in HOLIDAYS.get(market, {}).get(year, "").split()


def session_day(market, now, source=None):
    if market == "加密":
        return datetime.fromtimestamp(now, UTC).date().isoformat()
    location = "ice" if source == "ice" else market
    local = datetime.fromtimestamp(now, zone(location))
    day = local.date()
    if market == "期货":
        if source == "ice":
            if day.weekday() == 6 and local.time() >= clock(23):
                day += timedelta(days=1)
            elif day.weekday() in {1, 2, 3, 4} and local.time() < clock(1):
                day -= timedelta(days=1)
        elif day.weekday() in {6, 0, 1, 2, 3} and local.time() >= clock(17):
            day += timedelta(days=1)
    elif local.time() < clock(9, 30):
        day -= timedelta(days=1)
    while not is_session(market, day):
        day -= timedelta(days=1)
    return day.isoformat()


def token(item):
    if item.get("baseAsset") or item.get("underlying"):
        return item.get("baseAsset") or item["underlying"]
    if "/" in item["name"]:
        return item["name"].split("/", 1)[0]
    if item.get("provider") == "okx":
        return (item.get("product") or "").split("-", 1)[0]
    if item["id"] in {"BTC", "ETH", "SOL", "BTC-PERP", "ETH-PERP", "SOL-PERP"}:
        return item["id"].split("-", 1)[0]
    return ""


def membership_key(item, source_id):
    market = item["directoryMarket"]
    if source_id.startswith("demo-"):
        return item["id"]
    if market == "加密":
        return token(item)
    if market == "期货":
        return item["id"]
    if item["kind"] != "正股":
        return ""
    if market == "美股":
        return us_code(item.get("ticker") or item.get("code"))
    if source_id.startswith("cni-"):
        return item["id"].split(".", 1)[0]
    return item["id"]


def limited_quotes(rows, window, latest, now, demo):
    if not rows:
        return []
    output = []
    for code, row in rows:
        if not row:
            continue
        if row["quality"] == "demo" and not demo:
            continue
        if window == "5m":
            value = (row.get("moves") or {}).get("5m")
            if value is None or now - row.get("time", 0) > (22 if row["quality"] == "live" else 180):
                continue
        else:
            stamp = row.get("time")
            if not stamp or stamp < latest:
                continue
            value = row.get("fiveDay") if window == "fiveDay" else row.get("day")
        value = number(value)
        if value is not None:
            output.append((code, value))
    return sorted(output, key=lambda row: row[1], reverse=True)


class BoardBook:
    def __init__(self, store, assets, bootstrap=None, demo=False):
        self.store = store
        self.config = sources(assets)
        self.demo = demo
        self.data = {}
        if not demo and bootstrap and bootstrap.is_file():
            try:
                self.data = json.loads(bootstrap.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        for newer, established in (("cni4", "cni"), ("binance_all", "binance")):
            entry = self.data.get(newer)
            if entry and entry.get("time", 0) > self.data.get(established, {}).get("time", 0):
                self.data[established] = entry
        for market, configs in self.config.items():
            for key, entry in store.load("boards_" + market, {}).items():
                if entry.get("time", 0) >= self.data.get(key, {}).get("time", 0):
                    self.data[key] = entry
        self.attempted = {}
        self.failures = {}
        self.items = {}
        self.tags = defaultdict(lambda: {"concept": [], "industry": []})
        self.board_quotes = {}
        self.benchmarks = {}
        self.symbol_market = {}
        self.underlyings = {}
        self.mapped_index = None
        self.memberships = store.load("board_memberships", {})
        self.member_attempts = {}
        self.requested = {}

    def due(self, market, now):
        return {
            key: (day, load) for key, load in self.config[market].items()
            if ((day := session_day(market, now, key)) != self.data.get(key, {}).get("day") or
                not (self.data.get(key, {}).get("boards") or [{}])[0].get("catalogComplete", True))
            and now - self.attempted.get((key, day), 0) >= 300
        }

    def fetch(self, due):
        if not due:
            return {}
        def run(load):
            try:
                boards = load()
                if not boards:
                    raise ValueError("成分表无有效记录")
                return boards, None
            except Exception as error:
                return None, type(error).__name__
        with ThreadPoolExecutor(max_workers=min(len(due), 4)) as pool:
            return dict(zip(due, pool.map(run, (load for _, load in due.values()))))

    def apply(self, market, due, results, now):
        self.attempted = {key: stamp for key, stamp in self.attempted.items() if now - stamp < 172800}
        for key, (boards, error) in results.items():
            day, _ = due[key]
            self.attempted[key, day] = now
            if boards is not None:
                old = {row["id"]: row for row in self.data.get(key, {}).get("boards", [])}
                previous = self.data.get(key, {}).get("boards") or []
                if previous and previous[0].get("catalogComplete", True) and not boards[0].get("catalogComplete", True):
                    boards, error = None, "本次目录未取齐，保留上次完整目录"
                if boards is not None and any(row.get("asOf") and row["asOf"] < (old.get(row["id"], {}).get("asOf") or "") for row in boards):
                    boards, error = None, "来源返回较旧的成分表"
            if error:
                self.failures[key] = error
                continue
            self.data[key] = {"market": market, "boards": boards, "time": now, "day": day}
            self.failures.pop(key, None)
        self.store.save({"boards_" + market: {key: self.data[key] for key in self.config[market] if key in self.data}})
        self.mapped_index = None

    def rebuild(self, index):
        if self.mapped_index is index:
            return
        groups = [
            {**row, "checked": entry["time"], "session": entry.get("day")}
            for key, entry in self.data.items()
            if key in self.config.get(entry["market"], {})
            for row in entry["boards"]
        ]
        existing = {row["id"] for row in groups}
        for row in futures_boards() + futures_boards(True):
            if row["id"] not in existing:
                groups.append(row)
        if self.demo:
            groups.extend(
                group(f"demo-{kind}-{i}", name, market, kind, "演示分类", None, codes.split())
                for i, (market, name, codes) in enumerate(SECTORS) for kind in ("concept", "industry")
            )
        keys = defaultdict(lambda: defaultdict(list))
        coin_labels = {code for row in groups if row["market"] == "加密" for code in row["members"]}
        spot_bases = {token(item) for item in index.values() if item["directoryMarket"] == "加密" and item["kind"] == "现货"}
        self.contract_underlyings = {}
        for item in index.values():
            market = item["directoryMarket"]
            code = membership_key(item, "")
            if market == "加密" and item["kind"] != "现货" and code not in coin_labels | spot_bases:
                multiplier = re.fullmatch(r"(10{2,6})([A-Z][A-Z0-9_]*)", code)
                if multiplier and multiplier[2] in spot_bases and multiplier[2] in coin_labels:
                    code = multiplier[2]
                    self.contract_underlyings[item["id"]] = code
            keys[market, "normal"][code].append(item)
            if item["kind"] == "正股" and market == "A股":
                keys[market, "cni"][membership_key(item, "cni-")].append(item)
            if self.demo:
                keys[market, "demo"][item["id"]].append(item)
        self.items = {}
        self.tags.clear()
        self.symbol_market = {item["id"]: item["directoryMarket"] for item in index.values()}
        self.underlyings = {us_code(item.get("ticker")): item["id"] for item in index.values()
                            if item["directoryMarket"] == "美股" and item.get("ticker")}
        for row in groups:
            snapshot = self.memberships.get(row["id"])
            unverified = bool(snapshot and row.get("loader", {}).get("provider") == "ths" and snapshot.get("parserVersion", 0) < 2)
            if snapshot:
                row = {**row, **{key: snapshot[key] for key in ("members", "declaredCount", "complete", "message") if key in snapshot},
                       "membershipChecked": snapshot["time"], "membershipDay": snapshot.get("day")}
            if unverified:
                row = {**row, "members": [], "complete": False, "needsVerification": True, "message": "旧成分解析待重新核对"}
            market, identifier = row["market"], row["id"]
            level = re.search(r"-l([234])-", identifier) if identifier.startswith("cni-") else None
            row["level"] = int(level[1]) if level else 1 if identifier.startswith(("cni-", "nasdaq-sector-")) else 2 if identifier.startswith("nasdaq-industry-") else None
            row["sourceKey"] = identifier.split("-", 1)[0]
            style = "cni" if identifier.startswith("cni-") else "demo" if identifier.startswith("demo-") else "normal"
            lookup = keys[market, style]
            representative, members = [], set()
            label = {key: row.get(key) for key in ("id", "name", "source", "link", "asOf", "checked", "membershipChecked", "membershipDay")}
            for code in row["members"]:
                matches = lookup.get(code, [])
                for item in matches:
                    instrument = item["id"]
                    members.add(instrument)
                    detail = row["details"].get(code)
                    tag = {**label, "detail": detail, "inherited": market == "加密" and item["kind"] != "现货",
                           "underlyingAsset": self.contract_underlyings.get(instrument)}
                    self.tags[instrument][row["kind"]].append(tag)
                preferred = self.representative(matches, market)
                if preferred:
                    representative.append(preferred["id"])
            self.items[identifier] = {**row, "actual": members, "priced": representative}
        self.mapped_index = index

    def member_due(self, now, limit=3):
        candidates = [row for row in self.items.values() if row.get("loader") and
                      (self.memberships.get(row["id"], {}).get("day") != session_day(row["market"], now) or
                       not self.memberships.get(row["id"], {}).get("complete") or row.get("needsVerification")) and
                      now - self.member_attempts.get(row["id"], 0) >= 300]
        candidates.sort(key=lambda row: (-self.requested.get(row["id"], 0), self.member_attempts.get(row["id"], 0), row["market"], row["name"]))
        selected, markets = [], set()
        for row in candidates:
            if row["market"] not in markets:
                selected.append(row)
                markets.add(row["market"])
            if len(selected) >= limit:
                return selected
        for row in candidates:
            if row not in selected:
                selected.append(row)
            if len(selected) >= limit:
                break
        return selected

    @staticmethod
    def fetch_members(rows):
        def run(row):
            try:
                return row["id"], load_members(row), None
            except Exception as error:
                return row["id"], None, type(error).__name__
        with ThreadPoolExecutor(max_workers=min(3, len(rows))) as pool:
            return list(pool.map(run, rows))

    def apply_members(self, results, now):
        changed = False
        for identifier, result, error in results:
            self.member_attempts[identifier] = now
            row = self.items.get(identifier)
            if not row:
                continue
            if error:
                self.failures[identifier] = error
                continue
            previous = self.memberships.get(identifier)
            if row.get("needsVerification"):
                previous = None
            if previous and previous.get("complete") and not result.get("complete"):
                self.failures[identifier] = "本次仅返回部分成分，保留上次完整结果"
                continue
            self.memberships[identifier] = {**result, "time": now, "day": session_day(row["market"], now)}
            self.failures.pop(identifier, None)
            changed = True
        if changed:
            self.store.save({"board_memberships": self.memberships})
            self.mapped_index = None
        return changed

    @staticmethod
    def representative(matches, market):
        if not matches:
            return None
        if market != "加密":
            return matches[0]
        spot = [item for item in matches if item["kind"] == "现货"]
        return min(spot, key=lambda item: (item["currency"] != "USDT", item["id"].startswith("BN-")), default=None)

    def for_item(self, item):
        underlying = self.underlyings.get(us_code(item.get("underlying"))) if item["directoryMarket"] == "期权" else None
        tags = self.tags.get(underlying or item["id"], {})
        if underlying:
            tags = {key: [{**tag, "inherited": True} for tag in entries] for key, entries in tags.items()}
        industry = tags.get("industry", [])
        if not industry and item.get("industry"):
            industry = [{"name": item["industry"], "source": item.get("listSource") or "证券目录"}]
        return {"concepts": tags.get("concept", []), "industries": industry}

    def matches(self, item, query):
        tags = self.tags.get(item["id"])
        return bool(tags and any(query in (tag["name"] + " " + (tag["detail"] or "")).casefold()
                                 for labels in tags.values() for tag in labels))

    def filter_ids(self, identifier):
        row = self.items.get(identifier)
        return row["actual"] if row else set()

    def market_status(self, market, now):
        selected = "美股" if market == "期权" else market
        configs = self.config[selected]
        snapshots = [self.data[key] for key in configs if key in self.data]
        complete = sum(self.data.get(key, {}).get("day") == session_day(selected, now, key) for key in configs)
        catalog_missing = 0
        for snapshot in snapshots:
            first = (snapshot.get("boards") or [{}])[0]
            catalog_missing += max(0, (first.get("catalogExpected") or 0) - (first.get("catalogAvailable") or 0))
        return {"market": market, "schedule": SCHEDULES[market], "lastCheck": max((row["time"] for row in snapshots), default=None),
                "updated": complete, "sources": len(configs), "errors": sum(key in self.failures for key in configs),
                "catalogMissing": catalog_missing,
                "memberPending": sum(row["market"] == selected and row.get("loader") is not None and
                                     (not row.get("complete") or row.get("membershipDay") != session_day(selected, now)) for row in self.items.values()),
                "calendar": str(datetime.fromtimestamp(now, zone(selected)).year) in HOLIDAYS[selected]
                if selected in HOLIDAYS else None}

    def page(self, market, kind, window, quotes, now):
        markets = [market] if market else list(SCHEDULES)
        all_quotes = self.merged_quotes(quotes)
        newest = {}
        for code, row in all_quotes.items():
            listing = self.symbol_market.get(code)
            if listing in ZONES:
                newest[listing] = max(newest.get(listing, 0), row.get("time") or 0)
        oldest = {}
        for listing, stamp in newest.items():
            if listing in {"加密", "期货", "期权"}:
                    oldest[listing] = now - (600 if listing == "加密" else 24 * 3600)
            elif stamp:
                    day = datetime.fromisoformat(session_day(listing, now))
                    oldest[listing] = day.replace(tzinfo=zone(listing)).timestamp()
        rows = []
        for board in self.items.values():
            if kind != board["kind"]:
                continue
            listing = board["market"]
            if listing in markets:
                rows.append(self.summary(board, listing, window, all_quotes, oldest.get(listing, 0), now))
        rows.sort(key=lambda row: (row["change"] is None, -(row["change"] or 0), row["market"], row["name"]))
        return {"rows": rows, "status": [self.market_status(key, now) for key in markets]}

    def merged_quotes(self, quotes):
        return {**self.board_quotes, **{
            code: row for code, row in quotes.items()
            if row["time"] >= self.board_quotes.get(code, {}).get("time", 0)
        }}

    def membership_view(self, board, now):
        market = board["market"]
        complete = board.get("complete", not board.get("loader"))
        day = board.get("membershipDay") or board.get("session")
        current = day == session_day(market, now) if day else self.demo or market == "期货"
        return {"membershipComplete": complete, "membershipCurrent": current, "membershipDay": day,
                "membershipChecked": board.get("membershipChecked") or board.get("checked"),
                "membershipStatus": "上次完整成分，本交易日待核对" if complete and not current else board.get("message") or ("等待成分载入" if board.get("loader") else "成分已取得")}

    def summary(self, board, market, window, quotes, oldest, now):
        members = board["priced"]
        values = limited_quotes(((code, quotes.get(code)) for code in members), window, oldest, now, self.demo)
        quote_times = [quotes[code]["time"] for code, _ in values]
        average = round(sum(value for _, value in values) / len(values), 3) if values else None
        reference = self.benchmarks.get(board.get("indexCode")) if window == "day" else None
        benchmark = reference if reference and reference.get("date") == session_day(market, now) else None
        membership = self.membership_view(board, now)
        universe = len(board["members"])
        coverage = min(1, len(values) / universe) if universe else 0
        eligible = membership["membershipComplete"] and membership["membershipCurrent"] and coverage >= .8
        basis = "官方指数" if benchmark else f"成分等权（覆盖 {coverage:.0%}）" if eligible else "部分样本，仅供查看" if values else "历史指数待更新" if reference else "待行情"
        return {
            **{key: board.get(key) for key in ("name", "source", "link", "asOf", "checked")},
            "id": board["id"], "market": market, "sourceKey": board["sourceKey"], "level": board["level"],
            "count": universe, "declaredCount": board.get("declaredCount"), "listed": len(board["actual"]),
            "knownMembers": universe, **membership,
            "quoted": len(values), "average": average, "benchmark": benchmark, "referenceIndex": reference if not benchmark else None, "coverage": coverage,
            "quoteTime": min(quote_times, default=None), "quoteLatestTime": max(quote_times, default=None),
            "rankingBasis": basis, "ranked": bool(benchmark) or eligible,
            "change": benchmark["value"] if benchmark else average if eligible else None,
            "up": sum(value > 0 for _, value in values), "down": sum(value < 0 for _, value in values),
            "best": values[0][0] if values else None, "worst": values[-1][0] if values else None,
        }
