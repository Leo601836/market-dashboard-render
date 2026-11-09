import base64
import hashlib
import hmac
import json
import os
import re
import smtplib
import ssl
import time
import urllib.request
from email.message import EmailMessage


def sound():
    import winsound
    for frequency in (850, 1120, 850):
        winsound.Beep(frequency, 170)


class Notifications:
    def __init__(self, state, remote_enabled=True):
        self.state = state
        self.remote = {}
        self.webhook = os.getenv("DASHBOARD_FEISHU_WEBHOOK", "")
        if remote_enabled and re.fullmatch(r"https://open.feishu.cn/open-apis/bot/v2/hook/[A-Za-z0-9-]+", self.webhook):
            self.remote["飞书"] = self.feishu
        self.smtp = {key: os.getenv("DASHBOARD_SMTP_" + key, "") for key in ("HOST", "PORT", "USER", "PASSWORD", "FROM", "TO")}
        if remote_enabled and self.smtp["HOST"] and self.smtp["FROM"] and self.smtp["TO"]:
            self.remote["邮件"] = self.email
        self.local = {"电脑声音": sound} if os.name == "nt" else {}
        self.state.channels.update({
            "网页系统通知": "在网页中授权后可用",
            "电脑声音": "本机可用" if self.local else "仅 Windows",
            "微信小程序": "本地前台可收，微信服务通知需上线授权",
            "飞书": "已配置 · 待真实事件" if "飞书" in self.remote else "等待配置",
            "邮件": "已配置 · 待真实事件" if "邮件" in self.remote else "等待配置",
        })

    def feishu(self, alert):
        body = {"msg_type": "text", "content": {"text": self.message(alert)}}
        secret = os.getenv("DASHBOARD_FEISHU_SECRET")
        if secret:
            timestamp = str(int(time.time()))
            key = (timestamp + "\n" + secret).encode()
            body.update(timestamp=timestamp, sign=base64.b64encode(hmac.digest(key, b"", hashlib.sha256)).decode())
        request = urllib.request.Request(self.webhook, data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=7) as response:
            reply = json.load(response)
        if reply.get("code", reply.get("StatusCode", -1)) != 0:
            raise RuntimeError("飞书拒绝该消息")

    def email(self, alert):
        message = EmailMessage()
        message["Subject"] = f"【{alert['level']}】{alert['title']}"
        message["From"] = self.smtp["FROM"]
        message["To"] = self.smtp["TO"]
        message.set_content(self.message(alert))
        port = int(self.smtp["PORT"] or "465")
        context = ssl.create_default_context()
        if port == 465:
            connection = smtplib.SMTP_SSL(self.smtp["HOST"], port, context=context, timeout=8)
        else:
            connection = smtplib.SMTP(self.smtp["HOST"], port, timeout=8)
        with connection:
            if port != 465:
                connection.starttls(context=context)
            if self.smtp["USER"]:
                connection.login(self.smtp["USER"], self.smtp["PASSWORD"])
            if connection.send_message(message):
                raise RuntimeError("邮件服务器拒绝部分收件人")

    @staticmethod
    def message(alert):
        return f"{alert['level']}  {alert['title']}\n{alert['summary']}\n事件编号 {alert['id']}"

    def next_delivery(self, now):
        with self.state.lock:
            for alert in reversed(list(self.state.alerts.values())):
                age = now - alert["published"]
                significant = alert["level"] == "P0" or alert["type"] in {"news", "calendar"}
                if not significant or alert["acked"] or age < 0 or not self.state.alert_in_scope(alert):
                    continue
                channels = dict(self.local) if self.state.settings["sound"] and age <= 900 else {}
                fallback = self.state.settings["fallback"]
                if not alert["test"] and self.state.mode == "live" and fallback <= age <= fallback + 900:
                    channels.update(self.remote)
                for name, send in channels.items():
                    previous = alert["delivery"].get(name, {})
                    attempts = previous.get("attempts", 0)
                    if previous.get("status") == "已提交" or attempts >= 3 or now - previous.get("time", 0) < 25:
                        continue
                    alert["delivery"][name] = {"status": "发送中", "time": now, "attempts": attempts + 1}
                    self.state.changed("alerts")
                    self.state.store.save({"alerts": self.state.alerts})
                    return self.state.alert_view(alert), name, send, attempts + 1
        return None

    def step(self, now):
        delivery = self.next_delivery(now)
        if not delivery:
            return
        alert, name, send, attempts = delivery
        with self.state.lock:
            current = self.state.alerts.get(alert["id"])
            if not current or current["acked"]:
                if current:
                    current["delivery"][name]["status"] = "确认后跳过"
                    self.state.changed("alerts")
                return
        try:
            send() if name == "电脑声音" else send(alert)
            status = "已提交"
        except Exception as error:
            status = "失败 · " + type(error).__name__
        with self.state.lock:
            current = self.state.alerts.get(alert["id"])
            if current:
                current["delivery"][name] = {"status": status, "time": time.time(), "attempts": attempts}
                self.state.changed("alerts")
                self.state.store.save({"alerts": self.state.alerts})
