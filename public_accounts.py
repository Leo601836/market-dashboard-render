import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from engine import Dashboard, default_settings
from paper import PaperBook


class AccountStore:
    def __init__(self, accounts, uid, generation):
        self.accounts, self.uid, self.generation = accounts, uid, generation

    def valid(self):
        with self.accounts.lock:
            return bool(self.accounts.db.execute("SELECT 1 FROM users WHERE uid=? AND generation=?", (self.uid, self.generation)).fetchone())

    def load(self, name, default):
        with self.accounts.lock:
            if not self.valid():
                raise ValueError("账号已退出或已删除，请重新登录")
            row = self.accounts.db.execute("SELECT body FROM private_state WHERE uid=? AND name=?", (self.uid, name)).fetchone()
        return json.loads(row[0]) if row else default

    def save(self, entries):
        with self.accounts.lock, self.accounts.db:
            if not self.valid():
                raise ValueError("账号已退出或已删除，请重新登录")
            self.accounts.db.executemany(
                "INSERT INTO private_state VALUES(?,?,?) ON CONFLICT(uid,name) DO UPDATE SET body=excluded.body WHERE body<>excluded.body",
                [(self.uid, name, json.dumps(value, ensure_ascii=False, allow_nan=False)) for name, value in entries.items()])


class WeChatIdentity:
    def __init__(self, app_id, secret):
        self.app_id, self.secret = app_id, secret

    def exchange(self, code):
        query = urlencode({"appid": self.app_id, "secret": self.secret, "js_code": code, "grant_type": "authorization_code"})
        try:
            with urlopen("https://api.weixin.qq.com/sns/jscode2session?" + query, timeout=8) as response:
                body = json.loads(response.read(16384))
        except Exception:
            raise ValueError("微信登录暂时不可用，请重试") from None
        if not isinstance(body, dict) or body.get("errcode") or not isinstance(body.get("openid"), str) or not body["openid"]:
            raise ValueError("微信登录凭证无效或已使用，请重新登录")
        return body["openid"]


class Accounts:
    def __init__(self, path, identity, identity_key, ttl=7 * 86400):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS users(uid TEXT PRIMARY KEY, openid TEXT NOT NULL, created REAL NOT NULL, generation TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY, uid TEXT NOT NULL, expires REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS sessions_user ON sessions(uid);
            CREATE TABLE IF NOT EXISTS private_state(uid TEXT NOT NULL, name TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(uid,name));
        """)
        if "generation" not in {row[1] for row in self.db.execute("PRAGMA table_info(users)")}:
            self.db.execute("ALTER TABLE users ADD COLUMN generation TEXT")
            for row in self.db.execute("SELECT uid FROM users").fetchall():
                self.db.execute("UPDATE users SET generation=? WHERE uid=?", (secrets.token_hex(16), row[0]))
            self.db.commit()
        self.identity, self.identity_key, self.ttl = identity, identity_key.encode(), ttl
        self.users = {}

    def login(self, code, now=None):
        if not isinstance(code, str) or not 8 <= len(code) <= 256 or not code.isascii() or any(c.isspace() for c in code):
            raise ValueError("微信登录凭证格式无效")
        openid = self.identity.exchange(code)
        uid = hmac.new(self.identity_key, openid.encode(), hashlib.sha256).hexdigest()
        token, now = secrets.token_urlsafe(32), time.time() if now is None else now
        expires = now + self.ttl
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO users(uid,openid,created,generation) VALUES(?,?,?,?)", (uid, openid, now, secrets.token_hex(16)))
            self.db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            prior = self.db.execute("SELECT hash FROM sessions WHERE uid=? ORDER BY expires DESC", (uid,)).fetchall()
            self.db.executemany("DELETE FROM sessions WHERE hash=?", prior[4:])
            self.db.execute("INSERT INTO sessions VALUES(?,?,?)", (self.token_hash(token), uid, expires))
        return {"token": token, "expiresAt": expires}

    @staticmethod
    def token_hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def authenticate(self, authorization, now=None):
        if not isinstance(authorization, str) or not authorization.startswith("Bearer ") or len(authorization) > 100:
            return None
        with self.lock:
            row = self.db.execute("SELECT uid FROM sessions WHERE hash=? AND expires>?", (
                self.token_hash(authorization[7:]), time.time() if now is None else now)).fetchone()
        return row[0] if row else None

    def logout(self, authorization):
        with self.lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE hash=?", (self.token_hash(authorization[7:]),))

    def user(self, uid, shared):
        with shared.lock, self.lock:
            row = self.db.execute("SELECT generation FROM users WHERE uid=?", (uid,)).fetchone()
            if not row:
                raise ValueError("账号已删除，请重新登录")
            if uid not in self.users or self.users[uid].store.generation != row[0]:
                self.users[uid] = UserDashboard(shared, AccountStore(self, uid, row[0]))
            return self.users[uid]

    def identifiers(self):
        with self.lock:
            return [row[0] for row in self.db.execute("SELECT uid FROM users")]

    def delete(self, uid):
        with self.lock, self.db:
            for table in ("sessions", "private_state", "users"):
                self.db.execute("DELETE FROM " + table + " WHERE uid=?", (uid,))
            self.users.pop(uid, None)

    def export(self, uid, generation=None):
        with self.lock:
            if generation is not None and not self.db.execute("SELECT 1 FROM users WHERE uid=? AND generation=?", (uid, generation)).fetchone():
                raise ValueError("账号已删除，请重新登录")
            return {name: json.loads(body) for name, body in self.db.execute("SELECT name,body FROM private_state WHERE uid=?", (uid,))}

    def close(self):
        self.db.close()


class UserDashboard:
    settings_update = Dashboard.settings_update
    rule_update = Dashboard.rule_update
    expectation_update = Dashboard.expectation_update
    edit_drawing = Dashboard.edit_drawing
    alert = Dashboard.alert
    calendar_alerts = Dashboard.calendar_alerts
    check_rules = Dashboard.check_rules
    macro_view = Dashboard.macro_view
    detail = Dashboard.detail
    release_page = Dashboard.release_page
    symbols_page = Dashboard.symbols_page

    def __init__(self, shared, store):
        self.shared, self.store = shared, store
        self.settings = store.load("settings", default_settings())
        self.drawings = store.load("drawings", {})
        self.alerts = store.load("alerts", {})
        self.rule_state = store.load("rule_state", {})
        self.acknowledged = store.load("acknowledged", {})
        self.paper = PaperBook(store)

    def __getattr__(self, name):
        return getattr(self.shared, name)

    def changed(self, section, persist=True):
        pass

    def activate(self, code):
        if code not in self.settings["watch"] and len(self.settings["watch"]) >= 100:
            raise ValueError("每个账号最多自选 100 个标的")
        return self.shared.activate(code)

    def acknowledge(self, identifier, now):
        with self.lock:
            if not Dashboard.acknowledge(self, identifier, now):
                return False
            self.acknowledged[identifier] = now
            self.acknowledged = {key: stamp for key, stamp in self.acknowledged.items() if now - stamp < 14 * 86400}
            self.store.save({"acknowledged": self.acknowledged})
            return True

    def sync(self, now=None):
        now = time.time() if now is None else now
        with self.lock:
            for row in self.shared.alerts.values():
                if row["type"] != "news" or not self.shared.alert_in_scope(row) or row["id"] in self.alerts:
                    continue
                self.alerts[row["id"]] = {**self.shared.alert_view(row), "acked": self.acknowledged.get(row["id"]), "delivery": {}}
            self.calendar_alerts(now)
            for code in {rule["code"] for rule in self.settings["rules"] if rule["enabled"]}:
                row = self.current_quote(code)
                if row:
                    self.check_rules(row, now)
            if len(self.alerts) > 240:
                self.alerts = dict(sorted(self.alerts.items(), key=lambda pair: -pair[1]["published"])[:240])
            self.store.save({"alerts": self.alerts, "rule_state": self.rule_state})

    def frame(self, since=0, epoch=None, now=None):
        with self.lock:
            personal_epoch = self.shared.epoch + "-" + self.store.uid[:12] + "-" + self.store.generation[:8]
            frame = json.loads(self.shared.frame(since if epoch == personal_epoch else 0, self.shared.epoch, now))
            frame["epoch"] = personal_epoch
            frame["data"].update(settings=self.settings, alerts=[self.shared.alert_view(row) for row in sorted(
                self.alerts.values(), key=lambda row: -row["published"])[:160]], channels={
                    "phone": {"name": "手机前台声音与震动", "state": "ready"},
                    "wechat": {"name": "微信后台订阅消息", "state": "off", "message": "待配置正式账号和订阅模板"}},
                macro=self.macro_view())
            push = getattr(self, "push_status", {})
            frame["data"]["channels"]["wechat"] = {"name": "微信后台订阅消息", "state": "ready" if push.get("configured") else "off",
                "message": push.get("message", "待配置正式模板"), "credits": push.get("credits", 0)}
            sources = frame["data"].get("sources")
            if sources is not None:
                frame["data"]["sources"] = {key: {field: row.get(field) for field in ("name", "state", "count", "lastSuccess", "interval")} for key, row in sources.items()}
            frame["account"] = {"personal": True}
            return json.dumps(frame, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
