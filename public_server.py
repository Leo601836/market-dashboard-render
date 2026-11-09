import argparse
import ipaddress
import json
import os
import re
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from app import Handler, ROOT, Server, Workers
from engine import Dashboard
from news_chinese import ChineseNews
from public_accounts import Accounts, WeChatIdentity
from wechat_push import WeChatPush


GET_PATHS = frozenset({"/api/health", "/api/frame", "/api/detail", "/api/quote", "/api/news", "/api/releases",
                       "/api/paper", "/api/symbols", "/api/boards", "/api/board-members", "/api/chart", "/api/drawings", "/api/account", "/api/subscription"})
POST_PATHS = frozenset({"/auth/login", "/auth/logout", "/api/settings", "/api/ack", "/api/drawings", "/api/paper",
                        "/api/refresh-news", "/api/account-delete", "/api/subscription"})


def configuration(environment=None):
    env = os.environ if environment is None else environment
    values = {key: env.get(key, "").strip() for key in ("WECHAT_APP_ID", "WECHAT_APP_SECRET", "DASHBOARD_PUBLIC_ORIGIN", "DASHBOARD_IDENTITY_KEY")}
    if not re.fullmatch(r"wx[a-f0-9]{16}", values["WECHAT_APP_ID"]) or values["WECHAT_APP_ID"] == "wx7350c637365d1ced":
        raise ValueError("请配置正式小程序 AppID")
    if len(values["WECHAT_APP_SECRET"]) < 24 or len(values["DASHBOARD_IDENTITY_KEY"]) < 32:
        raise ValueError("请配置微信服务端密钥和至少 32 字符的固定账号标识密钥")
    url = urlsplit(values["DASHBOARD_PUBLIC_ORIGIN"])
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.path not in {"", "/"} or url.query or url.fragment:
        raise ValueError("公开服务地址必须是有效的 HTTPS 域名")
    values["DASHBOARD_PUBLIC_ORIGIN"] = "https://" + url.netloc
    return values


def load_environment(path):
    if not path.is_file():
        return
    allowed = {"WECHAT_APP_ID", "WECHAT_APP_SECRET", "DASHBOARD_PUBLIC_ORIGIN", "DASHBOARD_IDENTITY_KEY", "WECHAT_SUBSCRIBE_TEMPLATE_ID", "WECHAT_SUBSCRIBE_FIELDS", "WECHAT_MINIPROGRAM_STATE",
               "DASHBOARD_AZURE_TRANSLATOR_KEY", "DASHBOARD_AZURE_TRANSLATOR_REGION", "DASHBOARD_TRADIER_TOKEN", "DASHBOARD_X_BEARER", "DASHBOARD_FEED_TOKEN", "DASHBOARD_TRUSTED_PROXY_IPS"}
    for line in path.read_text("utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or key.strip() not in allowed:
            raise ValueError("公开服务配置文件包含无法识别的配置项")
        value = value.strip()
        if len(value) > 4096 or "\x00" in value:
            raise ValueError("公开服务配置值无效")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


class UserServerView:
    def __init__(self, server, dashboard):
        self.original, self.dashboard = server, dashboard

    def __getattr__(self, name):
        return getattr(self.original, name)


class PublicHandler(Handler):
    def valid_host(self):
        return self.headers.get("Host", "") == urlsplit(self.server.public_origin).netloc

    def authorize(self):
        with self.server.dashboard.lock:
            uid = self.server.accounts.authenticate(self.headers.get("Authorization", ""))
            if not uid:
                self.result({"error": "请重新微信登录"}, 401)
                return False
            self.uid = uid
            dashboard = self.server.accounts.user(uid, self.server.dashboard)
            dashboard.push_status = self.server.push.status(dashboard)
            self.server = UserServerView(self.server, dashboard)
        return True

    def peer(self):
        try:
            if self.client_address[0] not in self.server.trusted_proxies:
                return self.client_address[0]
            return str(ipaddress.ip_address(self.headers.get("X-Real-IP", self.client_address[0])))
        except ValueError:
            return self.client_address[0]

    def current_account(self):
        return self.server.accounts.authenticate(self.headers.get("Authorization", "")) == self.uid and self.server.dashboard.store.valid()

    def do_GET(self):
        self.close_connection = True
        if not self.valid_host():
            self.result({"error": "请求来源无效"}, 403)
            return
        if urlsplit(self.path).path not in GET_PATHS:
            self.result({"error": "接口不存在"}, 404)
            return
        if not self.authorize():
            return
        if urlsplit(self.path).path == "/api/subscription":
            with self.server.dashboard.lock:
                if not self.current_account():
                    self.result({"error": "请重新微信登录"}, 401)
                    return
                self.result(self.server.push.status(self.server.dashboard))
            return
        if urlsplit(self.path).path == "/api/account":
            with self.server.dashboard.lock:
                if not self.current_account():
                    self.result({"error": "请重新微信登录"}, 401)
                    return
                self.result({"personal": True, "data": self.server.accounts.export(self.uid, self.server.dashboard.store.generation)})
            return
        super().do_GET()

    def do_POST(self):
        self.close_connection = True
        origin = self.headers.get("Origin")
        path = urlsplit(self.path).path
        if not self.valid_host() or origin and origin != self.server.public_origin:
            self.result({"error": "请求来源无效"}, 403)
            return
        if path not in POST_PATHS:
            self.result({"error": "接口不存在"}, 404)
            return
        if path != "/auth/login" and not self.authorize():
            return
        if not self.server.limited(self.uid if hasattr(self, "uid") else self.peer(), path):
            self.result({"error": "操作过于频繁，请稍后重试"}, 429)
            return
        if self.headers.get_content_type() != "application/json":
            self.result({"error": "需要 JSON 请求"}, 415)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                raise ValueError("请求大小无效")
            self.connection.settimeout(8)
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("请求须为 JSON 对象")
            if path == "/auth/login":
                self.result(self.server.accounts.login(body.get("code")))
            else:
                with self.server.dashboard.lock:
                    if not self.current_account():
                        self.result({"error": "请重新微信登录"}, 401)
                        return
                    if path == "/auth/logout":
                        self.server.accounts.logout(self.headers.get("Authorization", ""))
                        self.result({"ok": True})
                    elif path == "/api/account-delete":
                        if body.get("confirmation") != "删除我的账号数据":
                            raise ValueError("请确认删除自己的账号数据")
                        self.server.accounts.delete(self.uid)
                        self.result({"ok": True})
                    elif path == "/api/subscription":
                        self.result(self.server.push.consent(self.server.dashboard, body))
                    else:
                        self.post(path, body)
        except (ValueError, TypeError, UnicodeError) as error:
            self.result({"error": str(error)[:180]}, 400)
        except (BrokenPipeError, ConnectionError, TimeoutError):
            return


    def post(self, path, body):
        with self.server.dashboard.lock:
            if not self.current_account():
                self.result({"error": "请重新微信登录"}, 401)
                return
            super().post(path, body)


class PublicServer(Server):
    def __init__(self, port, dashboard, stop, accounts, public_origin, offline=False, board_quotes=None, refresh_news=None, bind="127.0.0.1"):
        self.accounts, self.public_origin = accounts, public_origin
        self.trusted_proxies = {str(ipaddress.ip_address(value.strip())) for value in os.getenv("DASHBOARD_TRUSTED_PROXY_IPS", "127.0.0.1,::1").split(",") if value.strip()}
        self.push = WeChatPush()
        self.push_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="wechat-push")
        self.push_tasks = {}
        self.limits, self.limit_lock = defaultdict(deque), threading.Lock()
        super().__init__(port, dashboard, stop, offline, board_quotes, refresh_news, host=bind)
        self.RequestHandlerClass = PublicHandler

    def limited(self, identity, path):
        now = time.monotonic()
        with self.limit_lock:
            if len(self.limits) > 10000:
                self.limits = defaultdict(deque, {key: values for key, values in self.limits.items() if values and now - values[-1] < 60})
            key = (identity, "login" if path == "/auth/login" else "refresh" if path == "/api/refresh-news" else "subscription" if path == "/api/subscription" else "write")
            values = self.limits[key]
            while values and now - values[0] >= 60:
                values.popleft()
            limit = 12 if key[1] == "login" else 3 if key[1] in {"refresh", "subscription"} else 90
            if len(values) >= limit:
                return False
            values.append(now)
            return True

    def monitor(self):
        while not self.stop.is_set():
            started = time.monotonic()
            for uid in self.accounts.identifiers():
                if self.stop.is_set():
                    break
                try:
                    user = self.accounts.user(uid, self.dashboard)
                    user.sync()
                    if self.push.configured and (uid not in self.push_tasks or self.push_tasks[uid].done()) and sum(not task.done() for task in self.push_tasks.values()) < 32:
                        with self.accounts.lock:
                            row = self.accounts.db.execute("SELECT openid FROM users WHERE uid=?", (uid,)).fetchone()
                        if row:
                            self.push_tasks[uid] = self.push_pool.submit(self.push.step, user, row[0])
                except ValueError:
                    continue
            self.stop.wait(max(.05, 1 - (time.monotonic() - started)))


def main():
    parser = argparse.ArgumentParser(description="公开版微信账号服务，须置于 HTTPS 反向代理后")
    parser.add_argument("--port", type=int, default=8792)
    parser.add_argument("--data", type=Path, default=ROOT / "data/public")
    parser.add_argument("--env", type=Path, default=ROOT / "public.env")
    parser.add_argument("--bind", choices=("127.0.0.1", "0.0.0.0"), default="127.0.0.1")
    args = parser.parse_args()
    try:
        load_environment(args.env)
        config = configuration()
    except ValueError as error:
        raise SystemExit(str(error)) from None
    args.data.mkdir(parents=True, exist_ok=True)
    accounts = Accounts(args.data / "accounts.sqlite3", WeChatIdentity(config["WECHAT_APP_ID"], config["WECHAT_APP_SECRET"]), config["DASHBOARD_IDENTITY_KEY"])
    state = Dashboard(args.data / "market.sqlite3", chinese=ChineseNews(ROOT / "data", args.data / "news-zh.sqlite3"))
    workers = Workers(state, False)
    workers.notifications.step = lambda now: None
    server = PublicServer(args.port, state, workers.stop, accounts, config["DASHBOARD_PUBLIC_ORIGIN"],
                          board_quotes=workers.request_board_quotes, refresh_news=workers.refresh_news, bind=args.bind)
    workers.start()
    monitor = threading.Thread(target=server.monitor, daemon=True, name="personal-alerts")
    monitor.start()
    print("公开版服务已启动，仅监听本机 " + str(args.port) + "；请通过配置的 HTTPS 域名访问。", flush=True)
    try:
        with server:
            server.serve_forever(poll_interval=.25)
    except KeyboardInterrupt:
        pass
    finally:
        workers.stop.set()
        monitor.join(5)
        server.push_pool.shutdown(wait=True, cancel_futures=True)
        workers.release_pool.shutdown(wait=False, cancel_futures=True)
        state.flush()
        accounts.close()


if __name__ == "__main__":
    main()
