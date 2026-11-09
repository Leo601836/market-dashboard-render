import csv
import io
import json
import os
import re
import sqlite3
import threading
from tempfile import NamedTemporaryFile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from boards import session_day, zone
from providers import download, number, positive, quote
from symbols import listing


OPTION_DIRECTORY = "https://www.nasdaqtrader.com/dynamic/SymDir/options.txt"
HK_QUOTE = "https://qt.gtimg.cn/q="
TRADIER_QUOTES = "https://api.tradier.com/v1/markets/quotes"
OPTION_FIELDS = {"Root Symbol", "Underlying Symbol", "Options Type", "Expiration Date", "Explicit Strike Price", "Pending"}


def option_rows(content, today):
    rows = csv.DictReader(io.StringIO(content.decode("utf-8-sig", "replace")), delimiter="|")
    if not OPTION_FIELDS.issubset(rows.fieldnames or []):
        raise ValueError("美股期权官方文件列名变化")
    for row in rows:
        root = row["Root Symbol"] or ""
        underlying = row["Underlying Symbol"] or ""
        right = row["Options Type"]
        if row["Pending"] != "N" or not re.fullmatch(r"[A-Z0-9]{1,6}", root) or right not in {"C", "P"}:
            continue
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9./^-]{0,11}", underlying):
            continue
        try:
            month, day, year = map(int, row["Expiration Date"].split("/"))
            expiry = date(year, month, day)
            strike = Decimal(row["Explicit Strike Price"]) * 1000
        except (ValueError, InvalidOperation, AttributeError, TypeError):
            continue
        if expiry < today or not strike.is_finite() or not 0 < strike <= 99_999_999 or strike != strike.to_integral_value():
            continue
        identifier = root + expiry.strftime("%y%m%d") + right + f"{int(strike):08d}"
        yield identifier, underlying, expiry.isoformat(), int(strike), right


def option_item(record):
    identifier, underlying, expiry, strike, right = record
    label = "看涨" if right == "C" else "看跌"
    return listing(identifier, f"{underlying} {expiry} {strike / 1000:g} {label}", "美股", "期权", "USD", identifier,
                   label, "美国期权市场", code=identifier, underlying=underlying, expirationDate=expiry,
                   strike=strike / 1000, right=right, provider="yahoo", listSource="纳斯达克期权市场目录")


class OptionDirectory:
    def __init__(self, path=":memory:"):
        self.lock = threading.RLock()
        self.path = ":memory:" if str(path) == ":memory:" else Path(path)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS series (
            id TEXT PRIMARY KEY, underlying TEXT, expiry TEXT, strike INTEGER, right TEXT
        )""")
        self.db.execute("CREATE INDEX IF NOT EXISTS option_underlying ON series(underlying, expiry, strike, right)")
        self.db.execute("CREATE TABLE IF NOT EXISTS option_meta (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self.count = self.db.execute("SELECT COUNT(*) FROM series").fetchone()[0]
        self.group_cache = None
        self.db.commit()

    def refresh(self):
        today = datetime.now(zone("美股")).date()
        with self.lock:
            row = self.db.execute("SELECT value FROM option_meta WHERE name='day'").fetchone()
            if row and row[0] >= session_day("美股", datetime.now().timestamp()) and self.count:
                return self.count
        content = download(OPTION_DIRECTORY, timeout=25, limit=128 * 1024 * 1024)
        minimum = max(1000, self.count // 2)
        if self.path == ":memory:":
            return self.replace(content, today, minimum)
        with NamedTemporaryFile(prefix="us-options-build-", suffix=".sqlite3", dir=self.path.parent, delete=False) as file:
            temporary = file.name
        staged = OptionDirectory(temporary)
        try:
            staged.db.execute("PRAGMA journal_mode=DELETE")
            staged.db.execute("PRAGMA synchronous=OFF")
            staged.db.execute("DROP INDEX option_underlying")
            staged.replace(content, today, minimum)
            staged.db.execute("CREATE INDEX option_underlying ON series(underlying, expiry, strike, right)")
            staged.db.close()
            with self.lock:
                self.db.close()
                try:
                    os.replace(temporary, self.path)
                finally:
                    self.db = sqlite3.connect(self.path, check_same_thread=False)
                    self.db.execute("PRAGMA journal_mode=WAL")
                self.count, self.group_cache = staged.count, None
            return staged.count
        finally:
            staged.db.close()
            if os.path.exists(temporary):
                os.unlink(temporary)

    def replace(self, content, today, minimum=1):
        with self.lock, self.db:
            self.db.execute("DELETE FROM series")
            self.db.executemany("INSERT OR IGNORE INTO series VALUES (?, ?, ?, ?, ?)", option_rows(content, today))
            count = self.db.execute("SELECT COUNT(*) FROM series").fetchone()[0]
            if count < minimum:
                raise ValueError("官方期权目录响应不完整，保留旧目录")
            self.db.execute("INSERT OR REPLACE INTO option_meta VALUES ('day', ?)", (today.isoformat(),))
        self.count = count
        self.group_cache = None
        return count

    def lookup(self, identifier):
        with self.lock:
            row = self.db.execute("SELECT * FROM series WHERE id=?", (identifier,)).fetchone()
        return option_item(row) if row else None

    def page(self, group, query, page, size):
        query = query.strip().upper()
        today = datetime.now(zone("美股")).date().isoformat()
        filters, args = ["expiry>=?"], [today]
        if re.fullmatch(r"[A-Z0-9][A-Z0-9./^-]{0,11}", query):
            filters.append("underlying=?")
            args.append(query)
        elif query:
            filters.append("id=?")
            args.append(query.replace(" ", ""))
        scope = " WHERE " + " AND ".join(filters) if filters else ""
        with self.lock:
            if not query and self.group_cache and self.group_cache[0] == today:
                groups = self.group_cache[1]
            else:
                groups = {{"C": "看涨", "P": "看跌"}[right]: count
                          for right, count in self.db.execute("SELECT right,COUNT(*) FROM series" + scope + " GROUP BY right", args)}
                if not query:
                    self.group_cache = (today, groups)
            if group in {"看涨", "看跌"}:
                filters.append("right=?")
                args.append("C" if group == "看涨" else "P")
            scope = " WHERE " + " AND ".join(filters) if filters else ""
            records = self.db.execute(
                "SELECT * FROM series" + scope + " ORDER BY underlying,expiry,strike,right,id LIMIT ? OFFSET ?",
                [*args, size, (page - 1) * size],
            ).fetchall()
        return [option_item(row) for row in records], groups, groups.get(group, 0) if group else sum(groups.values())


def hk_structured_quotes(items):
    products = {f"hk{item['code'].zfill(5)}": item for item in items}
    if not products:
        return []
    content = download(HK_QUOTE + ",".join(products), timeout=8,
                       headers={"Referer": "https://gu.qq.com/"}).decode("gb18030", "replace")
    rows = []
    for key, payload in re.findall(r'v_(hk\d{5})="([^"]+)"', content):
        fields = payload.split("~")
        item = products.get(key)
        if not item or len(fields) < 34 or fields[2].zfill(5) != key[2:]:
            continue
        price = positive(fields[3])
        try:
            stamp = datetime.strptime(fields[30], "%Y/%m/%d %H:%M:%S").replace(tzinfo=zone("港股")).timestamp()
        except ValueError:
            continue
        if price is not None:
            rows.append(quote(item, price, stamp, "腾讯港股参考", "reference", prev=positive(fields[4])))
    return rows


def tradier_options(items, token):
    products = {item["id"]: item for item in items}
    payload = json.loads(download(TRADIER_QUOTES, {"symbols": ",".join(products)}, timeout=6,
                                  headers={"Authorization": "Bearer " + token, "Accept": "application/json"}))
    rows = (payload.get("quotes") or {}).get("quote") or []
    if isinstance(rows, dict):
        rows = [rows]
    results = []
    for row in rows:
        item = products.get(row.get("symbol"))
        price, stamp = positive(row.get("last")), positive(row.get("trade_date"))
        if item and price is not None and stamp is not None:
            moment = datetime.fromtimestamp(stamp / 1000, zone("美股"))
            results.append(quote(item, price, stamp / 1000, "Tradier 授权期权行情", "live", prev=positive(row.get("prevclose")),
                                 session=moment.date().isoformat(), bid=number(row.get("bid")), ask=number(row.get("ask")),
                                 volume=number(row.get("volume")), interest=number(row.get("open_interest"))))
    return results
