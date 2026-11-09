import json
import os
import re
import threading
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
from urllib.request import Request, urlopen

from news_chinese import TEXT_PENDING, TEXT_UNAVAILABLE, TITLE_PENDING


class WeChatPush:
    def __init__(self, environment=None):
        env = os.environ if environment is None else environment
        self.appid, self.secret = env.get("WECHAT_APP_ID", ""), env.get("WECHAT_APP_SECRET", "")
        self.template = env.get("WECHAT_SUBSCRIBE_TEMPLATE_ID", "")
        self.target_state = env.get("WECHAT_MINIPROGRAM_STATE", "formal")
        try:
            self.fields = json.loads(env.get("WECHAT_SUBSCRIBE_FIELDS", "{}"))
        except ValueError:
            self.fields = {}
        valid = isinstance(self.fields, dict) and self.fields and all(
            re.fullmatch(r"(?:thing|phrase|time)\d{1,2}", key) and value in {"title", "priority", "time", "summary"}
            and (not key.startswith("time") or value == "time") for key, value in self.fields.items())
        self.configured = bool(self.appid and self.secret and self.template and valid and self.target_state in {"formal", "trial", "developer"})
        self.lock, self.token, self.expires = threading.Lock(), "", 0

    @staticmethod
    def http(url, body=None):
        request = Request(url, data=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=8) as response:
                result = json.loads(response.read(65536))
            if not isinstance(result, dict):
                raise ValueError()
            return result
        except Exception:
            raise RuntimeError("微信服务响应未确认") from None

    def access_token(self):
        with self.lock:
            if self.token and time.time() < self.expires:
                return self.token
            result = self.http("https://api.weixin.qq.com/cgi-bin/token?grant_type=client_credential&appid=" + quote(self.appid) + "&secret=" + quote(self.secret))
            if not isinstance(result.get("access_token"), str) or result.get("errcode"):
                raise RuntimeError("微信服务凭证未就绪")
            self.token, self.expires = result["access_token"], time.time() + max(60, int(result.get("expires_in", 7200)) - 120)
            return self.token

    def payload(self, user, openid, event):
        localized = user.shared.alert_view(event)
        stamp = datetime.fromtimestamp(event["published"], timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
        values = {"title": localized["title"], "summary": localized["summary"], "time": stamp,
                  "priority": "最高" if event["level"] == "P0" else "重要"}
        data = {key: {"value": str(values[value])[:5 if key.startswith("phrase") else 20 if key.startswith("thing") else 19]} for key, value in self.fields.items()}
        if any(values[value] in {TEXT_PENDING, TEXT_UNAVAILABLE, TITLE_PENDING} for value in self.fields.values()):
            return None
        kind = event["type"]
        page = "pages/chart/index?id=" + quote(str(event.get("target") or "")) if kind == "quote" else "pages/dashboard/index?kind=" + quote(kind) + "&id=" + quote(str(event.get("target") or ""))
        return {"touser": openid, "template_id": self.template, "page": page, "miniprogram_state": self.target_state, "lang": "zh_CN", "data": data}

    def status(self, user):
        state = user.store.load("subscription", {})
        return {"configured": self.configured, "templateId": self.template if self.configured else "",
                "credits": state.get("credits", 0), "message": state.get("message", "未授权")}

    def consent(self, user, body):
        if not self.configured:
            raise ValueError("微信后台提醒尚未配置正式模板")
        with user.lock:
            state = user.store.load("subscription", {})
            if body.get("accepted") is True and body.get("templateId") == self.template:
                since = state.get("since", time.time()) if state.get("enabled") else time.time()
                state.update(credits=min(5, state.get("credits", 0) + 1), enabled=True, since=since, message="已记录授权，实际可发送次数由微信校验")
            elif body.get("enabled") is False:
                state.update(credits=0, enabled=False, message="已关闭后台提醒")
            else:
                raise ValueError("未取得有效订阅授权")
            user.store.save({"subscription": state})
            return self.status(user)

    def step(self, user, openid, now=None):
        if not self.configured:
            return
        now = time.time() if now is None else now
        with user.lock:
            if not user.store.valid():
                return
            state = user.store.load("subscription", {})
            outbox = user.store.load("push_outbox", {})
            if not state.get("credits") or not state.get("enabled", True):
                return
            rows = [row for row in user.alerts.values() if not row.get("acked") and (row["id"] not in outbox or
                    outbox[row["id"]].get("status") == "等待重试" and now >= outbox[row["id"]].get("retryAt", 0))
                    and row["published"] >= state.get("since", now) and now - row["published"] <= 1800
                    and ((row.get("stars") or user.calendar.get(row.get("target"), {}).get("stars", 0)) >= 3 if row["type"] in {"news", "calendar"} else row["type"] == "quote")]
            rows.sort(key=lambda row: (row["level"] != "P0", -row["published"]))
            if not rows:
                return
            event = rows[0]
            identifier = event["id"]
            payload = self.payload(user, openid, event)
            if payload is None:
                return
            attempts = outbox.get(identifier, {}).get("attempts", 0) + 1
            outbox[identifier] = {"status": "发送中", "time": now, "attempts": attempts}
            state["credits"] -= 1
            user.store.save({"subscription": state, "push_outbox": outbox})
        try:
            token = self.access_token()
            with user.lock:
                if not user.store.valid():
                    return
                current = user.store.load("subscription", {})
                if not current.get("enabled", True) or user.alerts.get(identifier, {}).get("acked"):
                    outbox = user.store.load("push_outbox", {})
                    outbox[identifier] = {"status": "已取消", "time": now, "attempts": attempts}
                    if current.get("enabled", True):
                        current["credits"] = min(5, current.get("credits", 0) + 1)
                    user.store.save({"subscription": current, "push_outbox": outbox})
                    return
            result = self.http("https://api.weixin.qq.com/cgi-bin/message/subscribe/send?access_token=" + quote(token), payload)
            code = result.get("errcode")
            if not isinstance(code, int) or isinstance(code, bool):
                raise RuntimeError("微信服务响应未确认")
            if code in {40001, 40014, 42001}:
                with self.lock:
                    self.token, self.expires = "", 0
            status = "已提交" if code == 0 else "授权次数不足" if code == 43101 else "等待重试" if code in {-1, 40001, 40014, 42001} and attempts < 3 else "微信拒绝发送"
        except RuntimeError:
            code, status = None, "发送结果待核实"
        with user.lock:
            if not user.store.valid():
                return
            state = user.store.load("subscription", {})
            outbox = user.store.load("push_outbox", {})
            outbox[identifier] = {"status": status, "time": now, "code": code, "attempts": attempts, "retryAt": now + 30}
            if state.get("enabled", True):
                if code == 43101:
                    state["credits"] = 0
                elif code not in (None, 0):
                    state["credits"] = min(5, state.get("credits", 0) + 1)
                state["message"] = status
            if identifier in user.alerts:
                user.alerts[identifier].setdefault("delivery", {})["wechat"] = {"status": status, "time": now}
            outbox = dict(sorted(outbox.items(), key=lambda item: -item[1]["time"])[:1000])
            user.store.save({"subscription": state, "push_outbox": outbox, "alerts": user.alerts})
