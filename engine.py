import bisect
import hashlib
import json
import secrets
import sqlite3
import threading
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from boards import BoardBook
from catalog import ANCHORS, DEFAULT_RULES, INSTRUMENTS, MACRO, OFFICIAL_FEEDS, SECTORS, impact_for
from derivatives import OptionDirectory
from news_analysis import ANALYSIS_VERSION, STAR_POLICY, canonical_link, fact_for, rank_event
from news_chinese import ChineseNews
from providers import classify_title, number, percent, positive, safe_link
from releases import reference_period, release_codes
from paper import PaperBook
from symbols import MARKETS, MarketDirectory, include_instruments, supported


WINDOWS = {"1m": 60, "5m": 300, "15m": 900}
LIVE_TTL = 22
REFERENCE_TTL = 35 * 60
HISTORY_SECONDS = 8 * 3600
MACRO_BY_ID = {item[0]: item for item in MACRO}
QUALITY = {"live": 3, "reference": 2, "daily": 1, "demo": 0}


def event_id(*fields):
    return hashlib.sha256("\n".join(str(value) for value in fields).encode()).hexdigest()[:24]


def stamp_in_range(stamp, now):
    return stamp and 0 < stamp <= now + 30


def news_order(row):
    stamp = row.get("published") or 0
    return -stamp, row["id"]


def market_move(points, row, seconds, unit):
    if not points or row["session"] is None:
        return None
    target = row["time"] - seconds
    index = bisect.bisect_right(points, (target, float("inf"))) - 1
    if index < 0:
        return None
    stamp, previous, session = points[index]
    tolerance = 75 if row["quality"] == "reference" else min(30, max(8, seconds * 0.1))
    if target - stamp > tolerance or session != row["session"]:
        return None
    return round(row["price"] - previous, 5) if unit == "点" else percent(row["price"], previous)


def default_settings():
    return {
        "watch": ANCHORS[:],
        "sound": True, "lead": 15, "fallback": 120,
        "rules": [
            dict(id=f"base-{index}", code=code, window=window, unit=unit, threshold=threshold,
                 level=level, direction="both", cooldown=10, enabled=True,
                 reference=code not in {"BTC", "ETH"})
            for index, (code, window, unit, threshold, level) in enumerate(DEFAULT_RULES)
        ],
        "expectations": {},
    }


def watch_groups(settings):
    return settings.get("watchGroups") or [{"id": "default", "name": "默认自选", "codes": list(settings["watch"])}]


def set_watch_groups(settings, groups):
    settings["watchGroups"] = groups
    settings["watch"] = list(dict.fromkeys(code for group in groups for code in group["codes"]))


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, body TEXT NOT NULL)")
        self.db.commit()

    def load(self, name, default):
        with self.lock:
            row = self.db.execute("SELECT body FROM state WHERE name=?", (name,)).fetchone()
            return json.loads(row[0]) if row else default

    def save(self, entries):
        with self.lock, self.db:
            self.db.executemany(
                "INSERT INTO state VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET body=excluded.body",
                [(name, json.dumps(value, ensure_ascii=False, allow_nan=False)) for name, value in entries.items()],
            )


class Dashboard:
    def __init__(self, path, mode="live", chinese=None):
        self.mode = mode
        self.lock = threading.RLock()
        self.store = Store(path)
        self.chinese = chinese if chinese is not None else ChineseNews()
        self.directory = MarketDirectory(self.store)
        self.option_directory = OptionDirectory(":memory:" if str(path) == ":memory:" else Path(path).parent / "us-options.sqlite3")
        self.directory.options = self.option_directory
        root = Path(__file__).resolve().parent / "data"
        self.boards = BoardBook(self.store, self.chinese.assets or root, root / "boards-bootstrap.json", demo=mode == "demo")
        self.boardUpdate = 0
        self.epoch = secrets.token_hex(6)
        self.revision = 1
        self.instruments = {item["id"]: item for item in INSTRUMENTS}
        self.tracked = include_instruments(self.store.load("tracked", {}))
        self.instruments.update(include_instruments(self.store.load("custom", {})))
        self.instruments.update(self.tracked)
        self.sectors = [{"market": market, "name": name, "members": codes.split()} for market, name, codes in SECTORS]
        self.quotes = {code: row for code, row in self.store.load("quotes", {}).items() if code in self.instruments}
        self.macro = self.store.load("macro", {})
        self.macro_history = self.store.load("macro_history", {})
        for code, row in self.macro.items():
            self.macro_history.setdefault(event_id(code, row.get("period"), row.get("published")), row)
        self.event_bases = self.store.load("event_bases", {})
        try:
            self.official_facts = json.loads((root / "news-evidence-bootstrap.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.official_facts = {}
        stored_news = self.store.load("news", {})
        self.news = {
            key: self.prepare_news(row)
            for key, row in stored_news.items()
        }
        self.news_links = {canonical_link(row["link"]): key for key, row in self.news.items() if row.get("link")}
        self.calendar = self.store.load("calendar", {})
        self.release_pending = self.store.load("release_pending", {})
        self.options = {key: kept for key, rows in self.store.load("options", {}).items() if
                        (kept := [row for row in rows if supported(row)])}
        self.alerts = self.store.load("alerts", {})
        self.settings = default_settings() | self.store.load("settings", {})
        self.settings["watch"] = [code for code in self.settings["watch"] if code in self.instruments]
        self.settings["rules"] = [rule for rule in self.settings["rules"] if rule["code"] in self.instruments]
        self.drawings = self.store.load("drawings", {})
        self.paper = PaperBook(self.store)
        self.rule_state = self.store.load("rule_state", {})
        self.seen_sources = set(self.store.load("seen_sources", []))
        self.sources = {}
        self.channels = {}
        self.histories = defaultdict(list)
        self.dirty = {"news"} if self.news != stored_news else set()
        self.sections = dict.fromkeys(("instruments", "quotes", "macro", "news", "calendar",
                                       "options", "alerts", "settings", "sources", "channels", "boardUpdate"), 1)
        for row in sorted(self.news.values(), key=news_order):
            self.chinese.schedule(row)

    def changed(self, section, persist=True):
        self.revision += 1
        self.sections[section] = self.revision
        if persist:
            self.dirty.add(section)

    def prepare_news(self, row):
        if row.get("observedOnly"):
            row = {**row, "observedAt": row.get("observedAt") or row.get("metric", {}).get("observed") or row.get("published"),
                   "published": None, "prediction": {**row["prediction"], "published": None, "timing": "观察值补录"} if row.get("prediction") else None,
                   "evidence": [{**fact, "time": None} for fact in row.get("evidence", [])]}
        elif row.get("published") is not None:
            stamp = number(row["published"])
            if not stamp_in_range(stamp, time.time()):
                row = {**row, "sourceTime": row["published"], "published": None, "timeIssue": "来源发布时间未通过核验",
                       "prediction": {**row["prediction"], "published": None} if row.get("prediction") else None,
                       "evidence": [{**fact, "time": None} for fact in row.get("evidence", [])]}
        link = row.get("link") or ""
        facts = row.get("officialFacts") or self.official_facts.get(link)
        if row.get("analysisVersion") != ANALYSIS_VERSION or (facts and not row.get("officialFacts")):
            if row.get("type") == "news":
                row = {**row, "topic": classify_title(row.get("title", ""), row.get("topic", "综合"))[0]}
            return rank_event({**row, "officialFacts": facts})
        return row

    def flush(self):
        with self.lock:
            if self.dirty:
                self.store.save({key: getattr(self, key) for key in self.dirty})
                self.dirty.clear()

    def source(self, key, name, state, count=None, message=None, interval=None, now=None):
        with self.lock:
            now = time.time() if now is None else now
            old = self.sources.get(key, {})
            current = {
                "name": name, "state": state, "count": count, "message": message,
                "lastSuccess": now if state in {"ok", "partial"} else old.get("lastSuccess"),
                "interval": interval,
            }
            if old != current:
                self.sources[key] = current
                self.changed("sources", persist=False)

    def frame(self, since=0, epoch=None, now=None):
        with self.lock:
            now = time.time() if now is None else now
            if epoch != self.epoch or since > self.revision:
                since = 0
            payload = {key: getattr(self, key) for key, version in self.sections.items() if version > since}
            ordered_news = sorted((row for row in self.news.values() if not row.get("observedOnly")), key=news_order)
            if "news" in payload:
                payload["news"] = [self.news_summary(row) for row in ordered_news[:180]]
            if ordered_news or "news" in payload:
                payload["headlines"] = [self.news_summary(row) for row in ordered_news[:6]]
            if "calendar" in payload:
                payload["calendar"] = [self.chinese.presentation(row) for row in
                                       sorted(self.calendar.values(), key=lambda row: row["scheduled"])]
            if "alerts" in payload:
                alerts = sorted((row for row in self.alerts.values() if self.alert_in_scope(row)),
                                key=lambda row: -row["published"])[:160]
                payload["alerts"] = [self.alert_view(row) for row in alerts]
            if "macro" in payload:
                payload["macro"] = self.macro_view()
            if not since:
                payload["sectors"] = self.sectors
            return json.dumps({
                "epoch": self.epoch, "rev": self.revision, "time": now, "mode": self.mode, "data": payload,
            }, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()

    def macro_view(self):
        result = {}
        for code, name, _, _, unit, topic, threshold in MACRO:
            metric = self.macro.get(code, {})
            period = metric.get("period")
            forecast = self.forecast_for(code, metric.get("published"))
            expected = self.settings["expectations"].get(code, {}).get(period, forecast.get("expected", metric.get("expected"))) if period else metric.get("expected")
            result[code] = {
                "id": code, "name": name, "unit": unit, "topic": topic, "threshold": threshold,
                **metric, "expected": expected, "expectedSource": forecast.get("expectedSource") or metric.get("expectedSource"),
            }
        return result

    def forecast_for(self, code, scheduled):
        candidates = [row for row in self.calendar.values() if scheduled and code in release_codes(row) and
                      abs(row["scheduled"] - scheduled) < 60 and row.get("expected") is not None]
        return max(candidates, key=lambda row: row.get("expectedAt", 0), default={})

    def news_summary(self, row):
        result = {key: row[key] for key in ("id", "title", "topic", "source", "sourceKind", "stars", "level",
                                          "type", "market", "published", "observedAt", "observedOnly", "summary", "link") if key in row}
        result["conclusion"] = row.get("prediction", {}).get("conclusion") or row.get("analysis", {}).get("bias")
        result["strength"] = row.get("analysis", {}).get("strength")
        result["assessment"] = row.get("analysis", {}).get("assessment")
        result["prediction"] = row.get("prediction")
        result["gradeRule"] = row.get("gradeRule")
        result["reactions"] = self.event_reactions(row)
        result["actualText"] = self.actual_text(result["reactions"])
        return self.chinese.presentation(result)

    def news_page(self, stars, topic, kind, query, page, size):
        with self.lock:
            all_rows = sorted((row for row in self.news.values() if bool(row.get("observedOnly")) == (kind == "observation")),
                              key=(lambda row: (-(row.get("observedAt") or 0), row["id"])) if kind == "observation" else news_order)
            topics = sorted({row.get("topic") or "综合" for row in all_rows})
            matches = [
                row for row in all_rows
                if (not stars or row.get("stars") == stars) and (not topic or row.get("topic") == topic)
                and (not kind or kind == "observation" or row.get("sourceKind") == kind)
                and (not query or self.matches_news(row, query))
            ]
            end = size * page
            translated, queued = self.chinese.progress()
            return {"rows": [self.news_summary(row) for row in matches[end - size:end]], "total": len(matches),
                    "grades": {str(stars): sum(row.get("stars") == stars for row in all_rows) for stars in range(1, 6)},
                    "grading": STAR_POLICY, "time": time.time(), "sort": "published_desc", "observations": sum(bool(row.get("observedOnly")) for row in self.news.values()),
                    "topics": topics, "translation": {"cached": translated, "pending": queued,
                                                      "available": not self.chinese.unavailable, **self.chinese.diagnostics()}}

    def matches_news(self, row, query):
        fields = [row.get(key) or "" for key in ("title", "source", "topic", "summary")]
        localized = [self.chinese.text(value, pending="", enqueue=False) for value in fields]
        return query in " ".join(fields + localized).casefold()

    def symbols_page(self, market, group, query, page, size, watch_only, board="", segment="", watch_group=""):
        options = self.option_directory.page(group, query, page, size) if market == "期权" and not watch_only and not board and self.option_directory.count else None
        with self.lock:
            self.boards.rebuild(self.directory.index)
            members = self.boards.filter_ids(board) if board else None
            if watch_only:
                quotes = self.quotes
            else:
                quotes = self.boards.merged_quotes(self.quotes)
            selection = next((entry["codes"] for entry in watch_groups(self.settings) if entry["id"] == watch_group), self.settings["watch"])
            result = self.directory.search(self.instruments, quotes, selection, market, group, query,
                                           page, size, watch_only, members=members, label_match=self.matches_classification, segment=segment)
            result["totals"]["期权"] += self.option_directory.count
            if options and (options[2] or not result["matched"]):
                rows, groups, count = options
                watch = set(selection)
                result.update(groups=groups, matched=count, rows=[
                    {**row, "watched": row["id"] in watch, "quote": quotes.get(row["id"])} for row in rows
                ])
            for item in result["rows"]:
                item.update(self.classifications(item))
                item["watchAlias"] = self.settings.get("watchAliases", {}).get(item["id"], "")
            return result

    def classifications(self, item):
        return {key: [{**label, "name": self.chinese.label(label["name"])} for label in labels]
                for key, labels in self.boards.for_item(item).items()}

    def matches_classification(self, item, query):
        return self.boards.matches(item, query) or any(query in self.chinese.label(tag["name"]).casefold()
            for labels in self.boards.for_item(item).values() for tag in labels)

    def board_page(self, market, kind, window, now=None):
        with self.lock:
            self.boards.rebuild(self.directory.index)
            result = self.boards.page(market, kind, window, self.quotes, time.time() if now is None else now)
            for row in result["rows"]:
                row["originalName"] = row["name"]
                row["name"] = self.chinese.label(row["name"])
            return result

    def board_members_page(self, identifier, window, page, size):
        with self.lock:
            index = self.directory.index
            self.boards.rebuild(index)
            board = self.boards.items.get(identifier)
            if board is None:
                return None
            self.boards.requested[identifier] = time.time()
            members = board["priced"] if board["market"] == "加密" else board["actual"]
            ordered = sorted(members, key=lambda code: index[code]["code"])
            end = size * page
            rows = []
            for code in ordered[end - size:end]:
                item = index[code]
                current = self.current_quote(code)
                change = (current.get("moves") or {}).get("5m") if current and window == "5m" else current.get(window) if current else None
                rows.append({**item, "quote": current, "change": change})
            return {"rows": rows, "total": len(ordered), "page": page, "size": size,
                    **self.boards.membership_view(board, time.time()),
                    "declaredCount": board.get("declaredCount"),
                    "market": board["market"]}

    def current_quote(self, identifier):
        active = self.quotes.get(identifier)
        viewed = self.boards.board_quotes.get(identifier)
        if not active or (viewed and viewed["time"] > active["time"]):
            return viewed
        return active

    def board_changed(self):
        self.boardUpdate += 1
        self.changed("boardUpdate", persist=False)

    def activate(self, code):
        if not isinstance(code, str):
            return None
        if code in self.instruments:
            return self.instruments[code]
        item = self.directory.lookup(code, self.instruments)
        if item is None:
            return None
        if len(self.tracked) >= 180:
            raise ValueError("新增监控标的已达 180 个")
        self.tracked[code] = item
        self.instruments[code] = item
        self.store.save({"tracked": self.tracked})
        self.changed("instruments", persist=False)
        return item

    def alert_in_scope(self, row):
        if row["type"] == "news":
            return self.news.get(row.get("target"), {}).get("stars", 0) >= 3
        if row["type"] == "calendar":
            return self.calendar.get(row.get("target"), {}).get("stars", 4) >= 3
        return row["type"] != "quote" or row.get("target") in self.instruments

    def alert_view(self, row):
        delivered = [item.get("time", 0) for item in row.get("delivery", {}).values() if item.get("status") == "已提交"]
        row = {**row, "noticeTime": max([row["published"], *delivered])}
        if row["type"] not in {"news", "calendar"}:
            return row
        event = self.news.get(row.get("target")) if row["type"] == "news" else None
        return {**row, "stars": event.get("stars") if event else self.calendar.get(row.get("target"), {}).get("stars"),
                "title": self.chinese.text(row["title"], 0, "重要消息，中文标题正在准备"),
                "summary": self.chinese.text(event["reason"] if event else row["summary"], 0)}

    def edit_drawing(self, code, data):
        with self.lock:
            if not isinstance(code, str) or not self.directory.lookup(code, self.instruments):
                raise ValueError("标的不存在")
            shapes = self.drawings.setdefault(code, [])
            action = data.get("action")
            selected = next((shape for shape in shapes if shape["id"] == data.get("shapeId")), None)
            if action in {"update", "remove", "lock"} and not selected:
                raise ValueError("划线不存在")
            if selected and selected.get("locked") and action in {"update", "remove"}:
                raise ValueError("请先解锁划线")
            if action in {"add", "update"}:
                shape = data.get("shape")
                if not isinstance(shape, dict):
                    raise ValueError("划线数据无效")
                kind = shape.get("kind")
                points = shape.get("points")
                expected = {"horizontal": 1, "vertical": 1, "trend": 2, "ray": 2, "rect": 2, "fib": 2, "measure": 2}.get(kind)
                if not expected or not isinstance(points, list) or len(points) != expected:
                    raise ValueError("划线类型或点数无效")
                parsed = []
                for point in points:
                    if not isinstance(point, list) or len(point) != 2:
                        raise ValueError("坐标无效")
                    stamp, price = positive(point[0]), number(point[1])
                    if stamp is None or stamp > 4102444800 or price is None or abs(price) > 1e12:
                        raise ValueError("坐标无效")
                    parsed.append([int(stamp), price])
                if expected == 2 and parsed[0] == parsed[1]:
                    raise ValueError("请在两个不同的位置设置绘图端点")
                if action == "add" and len(shapes) >= 120:
                    raise ValueError("此标的划线已达 120 条")
                if action == "update":
                    selected.update(kind=kind, points=parsed)
                else:
                    shapes.append({"id": secrets.token_hex(7), "kind": kind, "points": parsed})
            elif action == "lock":
                if not isinstance(data.get("locked"), bool):
                    raise ValueError("锁定状态无效")
                selected["locked"] = data["locked"]
            elif action == "remove":
                shapes[:] = [shape for shape in shapes if shape["id"] != data.get("shapeId")]
            else:
                raise ValueError("操作不存在")
            self.store.save({"drawings": self.drawings})
            return list(shapes)

    def quote_allowed(self, old, row, now):
        if old is None:
            return True
        if old["source"] == row["source"]:
            return row["time"] >= old["time"]
        if row["quality"] == "daily":
            if row["id"] in {"CSI300", "SSE"} and row["source"] == "中证指数公司":
                return row["time"] > old["time"]
            return old["quality"] == "daily" and row["time"] >= old["time"] or now - old["time"] > 4 * 86400
        if old["quality"] == "daily":
            return row["time"] >= old["time"]
        if QUALITY[row["quality"]] < QUALITY[old["quality"]] and now - old["time"] < LIVE_TTL:
            return False
        return row["time"] >= old["time"]

    def add_quotes(self, rows, histories=None, now=None):
        now = time.time() if now is None else now
        histories = histories or {}
        count = 0
        with self.lock:
            for row in rows:
                code = row["id"]
                if code not in self.instruments or not stamp_in_range(row["time"], now):
                    continue
                old = self.quotes.get(code)
                if not self.quote_allowed(old, row, now):
                    continue
                if (code in {"CSI300", "SSE"} and row.get("fiveDay") is None and old
                        and old.get("fiveDay") is not None and old["fiveDay"] > -100
                        and int((row["time"] + 28800) // 86400) == int((old["time"] + 28800) // 86400)):
                    base = old["price"] / (1 + old["fiveDay"] / 100)
                    row = {**row, "fiveDay": percent(row["price"], base)}
                if row["quality"] != "daily":
                    current = self.histories[code]
                    if old and old["source"] != row["source"]:
                        current = []
                    additions = histories.get(code, [])
                    last = (row["time"], row["price"], row["session"])
                    if additions:
                        by_time = {point[0]: point for point in current}
                        by_time.update((point[0], point) for point in additions if point[0] <= row["time"])
                        by_time[last[0]] = last
                        self.histories[code] = [by_time[key] for key in sorted(by_time) if key >= now - HISTORY_SECONDS]
                    elif row["time"] >= now - HISTORY_SECONDS:
                        if current and current[-1][0] == last[0]:
                            current[-1] = last
                        else:
                            current.append(last)
                        cutoff = bisect.bisect_left(current, (now - HISTORY_SECONDS,))
                        self.histories[code] = current[cutoff:] if cutoff else current
                result = {**row, "moves": {
                    window: self.move(code, row, seconds, "%") for window, seconds in WINDOWS.items()
                }}
                if old != result:
                    self.quotes[code] = result
                    self.changed("quotes")
                    if old is None or row["time"] > old["time"] or row["source"] != old["source"]:
                        self.check_rules(row, now)
                count += 1
            for event in self.news.values():
                if event.get("stars", 0) >= 3 and 0 <= now - (event.get("published") or 0) <= 120:
                    self.event_reactions(event)
        return count

    def move(self, code, row, seconds, unit):
        return market_move(self.histories.get(code), row, seconds, unit)

    def check_rules(self, row, now):
        quality, code = row["quality"], row["id"]
        limit = LIVE_TTL if quality == "live" else REFERENCE_TTL
        if quality not in {"live", "reference"} or now - row["time"] > limit:
            return
        if row.get("sessionEnd") and now > row["sessionEnd"] + 90:
            return
        if self.instruments[code]["kind"] == "期货" and not row.get("contract"):
            return
        if self.instruments[code]["kind"] == "期权":
            bid, ask = row.get("bid"), row.get("ask")
            if not bid or not ask or (ask - bid) / ask > 0.35:
                return
        for rule in self.settings["rules"]:
            if rule["code"] != code or not rule["enabled"]:
                continue
            if quality == "reference" and not rule["reference"]:
                continue
            unit, window = rule["unit"], rule["window"]
            if window == "day":
                value = row["day"] if unit == "%" else (
                    row["price"] - row["previous"] if row["previous"] is not None else None
                )
            else:
                value = self.move(code, row, WINDOWS[window], unit)
            if value is None:
                continue
            direction = rule["direction"]
            strength = abs(value) if direction == "both" else value if direction == "up" else -value
            prior = self.rule_state.get(rule["id"], {})
            if strength < rule["threshold"] * 0.85 and prior.get("active"):
                self.rule_state[rule["id"]] = {**prior, "active": False}
                continue
            if strength + 1e-9 < rule["threshold"] or prior.get("active") or now - prior.get("time", 0) < rule["cooldown"] * 60:
                continue
            self.rule_state[rule["id"]] = {"active": True, "time": now}
            label = row["baseline"] if window == "day" else window[:-1] + " 分钟"
            level = rule["level"] if quality == "live" else "P1"
            metric = "点" if unit == "点" else "%"
            title = f"{self.instruments[code]['name']} {label} {value:+.2f}{metric}"
            tag = "参考行情。 " if quality == "reference" else ""
            self.alert(
                event_id("quote", rule["id"], row["source"], row["time"]), level, title,
                f"{tag}触发阈值 {rule['threshold']:g}{metric}。来源为 {row['source']}。",
                now, "quote", code, source_time=row["time"],
            )

    def alert(self, identifier, level, title, summary, now, kind, target=None, source_time=None):
        if identifier in self.alerts:
            return
        self.alerts[identifier] = {
            "id": identifier, "level": level, "title": title, "summary": summary, "published": now,
            "type": kind, "target": target, "sourceTime": source_time, "acked": None, "delivery": {},
            "test": kind == "test",
        }
        if len(self.alerts) > 240:
            oldest = min(self.alerts, key=lambda item: self.alerts[item]["published"])
            del self.alerts[oldest]
        self.changed("alerts")
        self.store.save({"alerts": self.alerts, "rule_state": self.rule_state})

    def test_alert(self, now):
        with self.lock:
            self.alert(
                secrets.token_hex(10), "P0", "本地强预警测试",
                "这条测试走网页与电脑声音通道。任意页面确认后同步状态。", now, "test",
            )

    def acknowledge(self, identifier, now):
        with self.lock:
            row = self.alerts.get(identifier)
            if not row:
                return False
            if not row["acked"]:
                row["acked"] = now
                self.changed("alerts")
                self.store.save({"alerts": self.alerts})
            return True

    def add_news(self, source, rows, now=None, trusted=True, notify=True):
        now = time.time() if now is None else now
        with self.lock:
            initial = source not in self.seen_sources
            for item in rows:
                if not item.get("title") or not safe_link(item.get("link")):
                    continue
                stamp = item.get("published")
                if stamp is not None:
                    parsed = number(stamp)
                    item = {**item, "published": parsed} if stamp_in_range(parsed, now) else {
                        **item, "sourceTime": stamp, "published": None, "timeIssue": "来源发布时间未通过核验"}
                item = {"observedAt": now, **item}
                if source in OFFICIAL_FEEDS:
                    item = {**item, "sourceKind": "official"}
                elif not trusted and item.get("sourceKind") == "official":
                    item = {**item, "sourceKind": "media"}
                link = canonical_link(item["link"])
                old_id = self.news_links.get(link)
                facts = item.get("officialFacts") or self.official_facts.get(item["link"])
                if source == "bea" and facts and facts.get("kind") == "pce":
                    period = facts["period"]
                    expected = self.settings["expectations"].get("PCE", {}).get(period)
                    item = {**item, "officialFacts": facts, "metric": {
                        "id": "PCE", "period": period, "name": "美国核心个人消费支出物价指数环比",
                        "unit": "%", "value": facts["value"], "previous": facts["previous"], "expected": expected,
                        "source": item["source"], "link": item["link"],
                    }}
                published = item.get("published")
                timely = bool(not initial and notify and published and -30 <= now - published <= 900)
                if old_id in self.news:
                    old = self.news[old_id]
                    fact = fact_for(item)
                    evidence = old.get("evidence", [])
                    same_source = (item.get("source") == old.get("source"))
                    official_upgrade = item.get("sourceKind") == "official" and old.get("sourceKind") != "official"
                    clarified_time = item.get("publicationKind") is not None and old.get("publicationKind") is None
                    revised = official_upgrade or same_source and ((published or 0) >= (old.get("published") or 0) or clarified_time) and any(
                        item.get(key) != old.get(key) for key in ("title", "summary", "published", "topic", "officialFacts", "metric", "publicationKind", "updated")
                    )
                    if revised:
                        evidence = [fact] + [entry for entry in evidence if entry["source"] != fact["source"]][:4]
                        revised_event = rank_event({**old, **item, "id": old_id, "evidence": evidence})
                        self.news[old_id] = revised_event
                        self.chinese.schedule(revised_event)
                        self.changed("news")
                        if timely and revised_event["stars"] >= 3 and revised_event["stars"] > old.get("stars", 1):
                            self.alert(event_id("upgrade", old_id, revised_event["stars"]), revised_event["level"],
                                       revised_event["title"], revised_event["reason"], now, "news", old_id, published)
                    elif fact["source"] not in {entry["source"] for entry in evidence} and len(evidence) < 5:
                        old["evidence"] = [*evidence, fact]
                        self.chinese.schedule(old)
                        self.changed("news")
                    continue
                identifier = event_id("news", link)
                event = rank_event({**item, "id": identifier, "analysedAt": now})
                self.news[identifier] = event
                self.event_reactions(event)
                self.chinese.schedule(event)
                self.news_links[link] = identifier
                self.changed("news")
                if timely and event["stars"] >= 3:
                    self.alert(event_id("alert", identifier), event["level"], item["title"], event["reason"], now,
                               "news", identifier, published)
            if len(self.news) > 2200:
                newest = sorted(self.news.values(), key=lambda row: -(row.get("published") or 0))[:2000]
                self.news = {row["id"]: row for row in newest}
                self.news_links = {canonical_link(row["link"]): row["id"] for row in newest if row.get("link")}
            if rows and initial:
                self.seen_sources.add(source)
                self.store.save({"seen_sources": sorted(self.seen_sources), "news": self.news})

    def add_calendar(self, rows, now=None):
        now = time.time() if now is None else now
        with self.lock:
            for row in rows:
                if not number(row.get("scheduled")) or not 0 < row["scheduled"] < 4102444800:
                    continue
                identifier = event_id("calendar", row["title"], row["scheduled"])
                entry = {**self.calendar.get(identifier, {}), **row, "id": identifier,
                         "codes": list(release_codes(row)), "stars": row.get("stars", 5 if release_codes(row) else 3)}
                if self.calendar.get(identifier) != entry:
                    self.calendar[identifier] = entry
                    self.changed("calendar")

    def calendar_alerts(self, now):
        with self.lock:
            lead = self.settings["lead"] * 60
            if not lead:
                return
            for row in self.calendar.values():
                gap = row["scheduled"] - now
                if 0 < gap <= lead and row.get("precision") == "time" and row.get("stars", 4) >= 3:
                    self.alert(
                        event_id("lead", row["id"]), "P1", row["title"] + " 即将公布",
                        "进入日历关注窗口。打开详情查看发布来源和市场关注路径。",
                        now, "calendar", row["id"], row["scheduled"],
                    )

    def add_macro(self, rows, now=None):
        now = time.time() if now is None else now
        with self.lock:
            for row in rows:
                code = row["id"]
                if code not in MACRO_BY_ID or number(row.get("value")) is None:
                    continue
                old = self.macro.get(code)
                if old and (row["period"] < old["period"] or all(old.get(key) == value for key, value in row.items()) or (
                    row["period"] == old["period"] and old.get("published") and not row.get("published")
                )):
                    continue
                if old and row.get("previous") is None:
                    interval = (datetime.fromisoformat(row["period"]) - datetime.fromisoformat(old["period"])).days
                    consecutive = 28 <= interval <= 31 and code not in {"GDP", "CN_GDP", "OILSTOCK"}
                    distinct_release = row.get("published") and row.get("published") != old.get("published")
                    if interval == 0:
                        previous = old.get("value") if distinct_release else old.get("previous")
                    else:
                        previous = old.get("value") if consecutive else None
                    row = {**row, "previous": previous}
                if old and all(old.get(key) == value for key, value in row.items()):
                    continue
                row = {**row, "observed": now}
                forecast = self.forecast_for(code, row.get("published"))
                if forecast:
                    row.update(expected=forecast["expected"], expectedSource=forecast.get("expectedSource"))
                self.macro_history[event_id(code, row["period"], row.get("published"))] = row
                self.dirty.add("macro_history")
                self.macro[code] = row
                self.changed("macro")
                if old and (row["period"], row["value"], row.get("published")) == (old["period"], old["value"], old.get("published")):
                    continue
                _, name, _, _, unit, topic, _ = MACRO_BY_ID[code]
                expected = self.settings["expectations"].get(code, {}).get(row["period"], row.get("expected"))
                surprise = round(row["value"] - expected, 8) if expected is not None else None
                published = row.get("published")
                fresh = bool(published and -30 <= now - published <= 1800)
                if not old and not fresh:
                    continue
                formal_release = bool(published and old and published != old.get("published"))
                revision = bool(old and row["period"] == old["period"] and not formal_release)
                identifier = event_id("macro", code, row["period"], row["value"], published or "observed")
                reason = "同一期观察值修订" if revision else "新一期金融数据已更新"
                if surprise is not None:
                    reason += f"，与同口径预期相差 {surprise:+g}"
                if not published:
                    reason += "。显示程序检出时间"
                market = "中国" if code.startswith("CN_") else "欧洲" if code == "ECB_RATE" else "日本" if code == "BOJ_RATE" else "美国"
                if identifier not in self.news:
                    self.news[identifier] = rank_event({
                        "id": identifier, "type": "release", "title": name + (" · 修订" if revision else " · 更新"),
                        "topic": topic, "market": market, "published": published, "observedAt": now, "isRevision": revision,
                        "observedOnly": not published, "source": row["source"], "link": row["link"],
                        "reason": reason, "summary": f"{row['period']} 实际值 {row['value']:g} {unit}",
                        "metric": {**row, "name": name, "expected": expected, "surprise": surprise},
                        "analysis": impact_for(topic, market, surprise=surprise, metric=code),
                        "analysedAt": now,
                    })
                    self.changed("news")
                    event = self.news[identifier]
                    self.chinese.schedule(event)
                    if published and event["stars"] >= 3 and (not revision or fresh):
                        level = event["level"] if fresh else "P1"
                        summary = event["reason"] + (" 延迟检出，按 P1 提醒。" if not fresh and event["level"] == "P0" else "")
                        self.alert(event_id("alert", identifier), level, event["title"], summary,
                                   now, "news", identifier, published)

    def add_options(self, key, rows):
        with self.lock:
            if self.options.get(key) != rows:
                self.options[key] = rows
                self.changed("options")

    def settings_update(self, action, data):
        with self.lock:
            if action == "watch":
                code = data.get("code")
                if not isinstance(code, str) or not self.activate(code):
                    raise ValueError("标的不存在")
                groups = watch_groups(self.settings)
                group_id = data.get("groupId")
                group = next((entry for entry in groups if entry["id"] == group_id), groups[0] if not group_id else None)
                if group is None:
                    raise ValueError("自选组不存在")
                enabled = data.get("enabled")
                if enabled is None:
                    enabled = code not in group["codes"]
                if not isinstance(enabled, bool):
                    raise ValueError("自选状态无效")
                if enabled:
                    if code not in group["codes"]:
                        group["codes"].append(code)
                elif code in group["codes"]:
                    group["codes"].remove(code)
                set_watch_groups(self.settings, groups)
            elif action in {"watch_group_create", "watch_group_rename"}:
                name = data.get("name")
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 30:
                    raise ValueError("自选组名称须为 1 至 30 字")
                groups = watch_groups(self.settings)
                group_id = data.get("groupId")
                name = name.strip()
                if any(entry["name"] == name and entry["id"] != group_id for entry in groups):
                    raise ValueError("已有同名自选组")
                if action == "watch_group_create":
                    if len(groups) >= 20:
                        raise ValueError("最多可建 20 个自选组")
                    groups.append({"id": secrets.token_hex(7), "name": name, "codes": []})
                else:
                    group = next((entry for entry in groups if entry["id"] == group_id), None)
                    if group is None:
                        raise ValueError("自选组不存在")
                    group["name"] = name
                set_watch_groups(self.settings, groups)
            elif action == "watch_edit":
                code = data.get("code")
                watch = self.settings["watch"]
                if code not in watch:
                    raise ValueError("此标的未加入自选")
                alias = data.get("alias")
                if alias is not None:
                    if not isinstance(alias, str) or len(alias.strip()) > 40:
                        raise ValueError("自选名称最多 40 字")
                    aliases = self.settings.setdefault("watchAliases", {})
                    if alias.strip():
                        aliases[code] = alias.strip()
                    else:
                        aliases.pop(code, None)
                if data.get("top") is True:
                    watch.remove(code)
                    watch.insert(0, code)
            elif action == "preferences":
                lead, fallback = number(data.get("lead")), number(data.get("fallback"))
                if lead is None or fallback is None or not 0 <= lead <= 120 or not 0 <= fallback <= 3600:
                    raise ValueError("日历提前量需在 0–120 分钟，备用通道等待需在 0–3600 秒")
                self.settings.update(sound=bool(data.get("sound")), lead=int(lead), fallback=int(fallback))
            elif action == "rule":
                self.rule_update(data)
            elif action == "rule_delete":
                rule_id = data.get("id")
                self.settings["rules"] = [rule for rule in self.settings["rules"] if rule["id"] != rule_id]
                self.rule_state.pop(rule_id, None)
            elif action == "expectation":
                self.expectation_update(data)
                self.changed("macro")
            else:
                raise ValueError("操作不存在")
            self.changed("settings")
            self.store.save({"settings": self.settings, "rule_state": self.rule_state})

    def rule_update(self, data):
        code, window, unit = (data.get(key) for key in ("code", "window", "unit"))
        level, direction = data.get("level"), data.get("direction")
        threshold, cooldown = positive(data.get("threshold")), positive(data.get("cooldown"))
        if (not isinstance(code, str) or not self.directory.lookup(code, self.instruments) or window not in {"day", *WINDOWS}
                or unit not in {"%", "点"} or level not in {"P0", "P1"} or direction not in {"both", "up", "down"}
                or not threshold or threshold > 100000 or not cooldown or cooldown > 1440):
            raise ValueError("请检查规则标的、阈值和冷却时间")
        self.activate(code)
        existing_id = data.get("id")
        index = next((i for i, item in enumerate(self.settings["rules"]) if item["id"] == existing_id), None)
        if index is None and len(self.settings["rules"]) >= 100:
            raise ValueError("最多可保存 100 条规则")
        rule = dict(id=existing_id if index is not None else secrets.token_hex(7), code=code, window=window,
                    unit=unit, level=level, direction=direction, threshold=threshold, cooldown=cooldown,
                    enabled=bool(data.get("enabled", True)), reference=bool(data.get("reference", False)))
        if index is None:
            self.settings["rules"].append(rule)
        else:
            if self.settings["rules"][index] != rule:
                self.rule_state.pop(rule["id"], None)
            self.settings["rules"][index] = rule

    def expectation_update(self, data):
        code, period = data.get("code"), data.get("period")
        if code not in MACRO_BY_ID or not isinstance(period, str):
            raise ValueError("请选择数据指标和参考期")
        try:
            normalized = datetime.fromisoformat(period).date().isoformat()
        except ValueError as error:
            raise ValueError("参考期使用 YYYY-MM-DD，月度数据用该月第一天") from error
        expected = self.settings["expectations"].setdefault(code, {})
        if data.get("value") in (None, ""):
            expected.pop(normalized, None)
        else:
            value = number(data["value"])
            if value is None or abs(value) > 1e9:
                raise ValueError("请填写有限数值")
            expected[normalized] = value

    def detail(self, kind, identifier):
        with self.lock:
            if kind == "quote":
                item = self.directory.lookup(identifier, self.instruments)
                if not item:
                    return None
                points = self.histories.get(identifier) or []
                if len(points) > 200:
                    points = points[::(len(points) + 199) // 200] + [points[-1]]
                self.boards.rebuild(self.directory.index)
                return {"type": kind, **item, **self.classifications(item),
                        "quote": self.current_quote(identifier), "points": points}
            if kind == "metric":
                row = self.macro_view().get(identifier)
                if not row:
                    return None
                market = "中国" if identifier.startswith("CN_") else "欧洲" if identifier == "ECB_RATE" else "日本" if identifier == "BOJ_RATE" else "美国"
                actual, expected = row.get("value"), row.get("expected")
                surprise = actual - expected if actual is not None and expected is not None else None
                ranked = rank_event({"type": "release", "topic": row["topic"], "sourceKind": "official", "metric": row})
                return self.news_detail({"type": kind, "title": row["name"], "metric": row, "market": market,
                                         "topic": row["topic"], "source": row.get("source"), "link": row.get("link"),
                                         "analysis": ranked["analysis"], "reason": ranked["reason"]})
            if kind not in {"news", "calendar"}:
                return None
            row = getattr(self, kind).get(identifier)
            if not row:
                return None
            reactions = self.event_reactions(row) if kind == "news" else []
            return self.news_detail({**row, "reactions": reactions, "actualText": self.actual_text(reactions)})

    def news_detail(self, row):
        localized = self.chinese.presentation(row, detailed=True)
        localized["analysis"]["assetNames"] = [
            self.chinese.text(self.instruments.get(code, {}).get("name", code), 1)
            for code in row["analysis"]["assets"]
        ]
        return localized

    def reaction_bases(self, identifier, kind, stamp, legacy=None):
        if not identifier or not stamp:
            return {}
        key = f"{identifier}:{kind}:{stamp}"
        if key not in self.event_bases:
            compatible = {}
            for code, value in self.event_bases.get(legacy, {}).items() if legacy else []:
                point = value.get("point") if isinstance(value, dict) else value
                if isinstance(point, (list, tuple)) and len(point) == 3 and number(point[0]) is not None and 0 <= stamp - point[0] <= 95:
                    compatible[code] = value
            self.event_bases[key] = compatible
            if compatible:
                self.dirty.add("event_bases")
        return self.event_bases[key]

    def event_reactions(self, row):
        prediction = row.get("prediction") or {}
        targets = prediction.get("targets") or row.get("analysis", {}).get("targets") or []
        stamp = None if row.get("observedOnly") else prediction.get("published") or row.get("published")
        created = prediction.get("created") or stamp
        effective = max(stamp, created) if stamp and created else None
        identifier = row.get("id")
        bases = self.reaction_bases(identifier, "published", stamp, identifier)
        legacy_prediction = identifier + ":prediction" if identifier and not row.get("predictionHistory") else None
        validation_bases = self.reaction_bases(identifier, "prediction", effective, legacy_prediction)
        output = []
        for target in targets:
            result = self.reaction(target["id"], stamp, bases)
            result["prediction"] = target["direction"]
            validation = self.reaction(target["id"], effective, validation_bases)
            result.update(predictionNow=validation["now"], predictionTime=created, predictionBaseTime=validation.get("baseTime"),
                          timing=prediction.get("timing", "即时分析"))
            move = validation["now"]
            result["outcome"] = "等待有效行情"
            if prediction.get("timing") == "历史补评":
                result["outcome"] = "历史补评，仅展示实际行情"
            elif move is not None:
                actual = "偏涨" if move > .03 else "偏跌" if move < -.03 else "平盘"
                if actual == target["direction"]:
                    result["outcome"] = "方向一致"
                elif actual == "平盘":
                    result["outcome"] = "暂近平盘"
                else:
                    result["outcome"] = "超出平盘预测" if target["direction"] == "平盘" else "方向相反"
            output.append(result)
        return output

    @staticmethod
    def actual_text(rows):
        output = []
        for row in rows:
            if row["now"] is None:
                output.append(row["name"] + " 等待发布时点行情")
                continue
            clock = time.strftime("%H:%M:%S", time.gmtime(row["quoteTime"] + 28800))
            output.append(f"{row['name']} {row['now']:+.2f}%（{row['outcome']}，{row.get('status', '')}，{clock}）")
        return " · ".join(output) or "暂无直接关联资产"

    def release_tasks(self, now, started):
        with self.lock:
            previous = set(self.release_pending)
            for identifier, event in self.calendar.items():
                if (event.get("precision") == "time" and release_codes(event) and
                        started - 86400 <= event["scheduled"] <= now):
                    self.release_pending.setdefault(identifier, event["scheduled"])
            rows = self.release_page("all", size=max(1, len(self.release_pending)), now=now,
                                     identifiers=set(self.release_pending))["rows"]
            for row in rows:
                if row["complete"]:
                    self.release_pending.pop(row["id"], None)
            if set(self.release_pending) != previous:
                self.dirty.add("release_pending")
            return [row for row in rows if not row["complete"]]

    def release_page(self, scope="upcoming", query="", page=1, size=30, now=None, identifiers=None):
        now = time.time() if now is None else now
        with self.lock:
            rows = []
            for event in self.calendar.values():
                if identifiers is not None and event["id"] not in identifiers:
                    continue
                scheduled = event["scheduled"]
                if scope == "upcoming" and not now - 86400 <= scheduled <= now + 7 * 86400:
                    continue
                if scope == "past" and scheduled > now or scope == "future" and scheduled < now:
                    continue
                if scope == "today" and int((scheduled + 28800) // 86400) != int((now + 28800) // 86400):
                    continue
                if query and query.casefold() not in (event["title"] + " " + event["source"]).casefold():
                    continue
                metrics = []
                for code in release_codes(event):
                    specification = MACRO_BY_ID.get(code)
                    if not specification:
                        continue
                    period = event.get("referencePeriod") or reference_period(code, scheduled)
                    candidates = [row for row in self.macro_history.values() if row.get("id") == code and
                                  (row.get("published") and abs(row["published"] - scheduled) <= 2 * 3600 or
                                   period and row.get("period") == period and scheduled <= row.get("observed", 0) and
                                   not row.get("published"))]
                    actual = max(candidates, key=lambda row: row.get("observed", 0), default={})
                    expected = self.settings["expectations"].get(code, {}).get(period, event.get("expected") if len(release_codes(event)) == 1 else None)
                    forecast = self.forecast_for(code, scheduled)
                    if expected is None:
                        expected = forecast.get("expected")
                    if expected is None:
                        expected = actual.get("expected")
                    prior = actual.get("previous", event.get("previous", forecast.get("previous")))
                    if prior is None:
                        prior = event.get("previous") if event.get("previous") is not None else forecast.get("previous")
                    if prior is None:
                        prior = next((row.get("value") for row in sorted(self.macro_history.values(), key=lambda row: row.get("period", ""), reverse=True)
                                      if row.get("id") == code and period and row.get("period", "") < period), None)
                    view = {"id": code, "name": specification[1], "unit": specification[4], **actual,
                            "value": actual.get("value"), "expected": expected, "previous": prior,
                            "expectedSource": "本机录入" if period in self.settings["expectations"].get(code, {}) else forecast.get("expectedSource") or event.get("expectedSource") or actual.get("expectedSource")}
                    if actual:
                        ranked = rank_event({"type": "release", "topic": event["topic"], "sourceKind": "official", "metric": view})
                        view["conclusion"] = ranked["analysis"]["bias"]
                    metrics.append(view)
                complete = bool(metrics) and all(metric["value"] is not None for metric in metrics)
                status = ("已公布" if all(metric.get("published") for metric in metrics) else "已取得观察值，公布时刻待核实") if complete else "待公布" if now < scheduled else "正在获取公布值" if release_codes(event) else "已到公布时间"
                rows.append({**self.chinese.presentation(event), "metrics": metrics, "status": status,
                             "complete": complete, "countdown": max(0, int(scheduled - now)), "time": now})
            if scope == "upcoming":
                combined = [row for row in rows if len(row.get("codes", [])) > 1]
                rows = [row for row in rows if not (len(row.get("codes", [])) == 1 and any(
                    abs(other["scheduled"] - row["scheduled"]) < 60 and set(row["codes"]).issubset(other.get("codes", []))
                    for other in combined))]
                rows.sort(key=lambda row: (row["complete"], abs(row["scheduled"] - now)))
            else:
                rows.sort(key=lambda row: row["scheduled"], reverse=scope == "past")
            end = size * page
            return {"rows": rows[end - size:end], "total": len(rows), "time": now}

    def reaction(self, code, stamp, bases=None):
        points = self.histories.get(code) or []
        item = self.instruments.get(code)
        name = item["name"] if item else code
        result = {"id": code, "name": name, "m5": None, "m30": None, "day": None, "now": None,
                  "quoteTime": None, "source": None, "baseTime": None}
        quote = self.quotes.get(code)
        if not stamp or not quote or quote["quality"] == "daily":
            return result
        before = bisect.bisect_right(points, (stamp, float("inf"))) - 1
        saved = (bases or {}).get(code)
        if saved:
            base_time, base, session = saved["point"] if isinstance(saved, dict) else saved
            if isinstance(saved, dict) and saved.get("contract") and quote.get("contract") and saved["contract"] != quote["contract"]:
                result["status"] = "合约变更，等待可比基准"
                return result
        elif before >= 0 and stamp - points[before][0] <= 95:
            base_time, base, session = points[before]
            if bases is not None:
                bases[code] = {"point": [base_time, base, session], "source": quote["source"], "contract": quote.get("contract")}
                self.dirty.add("event_bases")
        else:
            return result
        result.update(quoteTime=quote["time"], source=quote["source"], baseTime=base_time, basePrice=base,
                      quality=quote["quality"], latest=quote["price"])
        age = time.time() - quote["time"]
        status = "演示" if quote["quality"] == "demo" else "实时源" if quote["quality"] == "live" else "参考行情"
        if quote.get("sessionEnd") and time.time() > quote["sessionEnd"] + 90:
            status = "已收盘"
        elif age > (LIVE_TTL if quote["quality"] == "live" else REFERENCE_TTL):
            status = "行情停更"
        result["status"] = status
        if quote["time"] >= stamp:
            result["now"] = percent(quote["price"], base)
        for key, window in (("m5", 300), ("m30", 1800)):
            target = stamp + window
            after = bisect.bisect_left(points, (target,))
            if after < len(points) and points[after][0] - target <= 95 and points[after][2] == session:
                result[key] = percent(points[after][1], base)
        if quote["session"] == session and quote["time"] >= stamp:
            result["day"] = quote["day"]
            result["baseline"] = quote["baseline"]
        return result

    def close(self):
        with self.lock:
            self.store.save({"rule_state": self.rule_state})
            self.flush()
            self.chinese.close()
            self.option_directory.db.close()
            self.store.db.close()
