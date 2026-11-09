import hashlib
import hmac
import io
import ipaddress
import json
import secrets
import socket
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".phone-deps"))
GET_PATHS = frozenset("health frame detail quote news releases paper symbols boards board-members chart drawings".split())
POST_PATHS = frozenset("paper refresh-news ack test-alert settings drawings".split())
PRIVATE_NETWORKS = tuple(ipaddress.ip_network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


@dataclass(frozen=True)
class Interface:
    name: str
    ip: str
    netmask: str

    @property
    def network(self):
        return ipaddress.ip_network(f"{self.ip}/{self.netmask}", strict=False)


def discover_interfaces():
    import psutil

    stats = psutil.net_if_stats()
    excluded = ("vpn", "tun", "tailscale", "wireguard", "zerotier", "vethernet", "hyper-v", "vmware", "loopback", "virtual")
    found = []
    for name, addresses in psutil.net_if_addrs().items():
        if not stats.get(name) or not stats[name].isup or any(x in name.lower() for x in excluded):
            continue
        for address in addresses:
            if address.family == socket.AF_INET and address.netmask:
                ip = ipaddress.ip_address(address.address)
                if any(ip in network for network in PRIVATE_NETWORKS):
                    found.append(Interface(name, str(ip), address.netmask))
    return found


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LinkState:
    def __init__(self, interfaces, upstream="http://127.0.0.1:8787", lifetime=12 * 3600):
        target = urlsplit(upstream)
        if target.scheme != "http" or target.hostname != "127.0.0.1" or target.path or target.query or target.fragment:
            raise ValueError("后台地址必须为本机服务")
        self.interfaces = interfaces
        self.local_addresses = {"127.0.0.1", *(i.ip for i in interfaces)}
        self.upstream = upstream
        self.lifetime = lifetime
        self.lock = threading.RLock()
        self.csrf = secrets.token_hex(24)
        self.clients = {}
        self.attempts = {}
        self.preview = {"state": "waiting", "message": "正在准备微信预览码"}
        self.rotate()

    def rotate(self):
        with self.lock:
            self.token = secrets.token_hex(32)
            self.digest = hashlib.sha256(self.token.encode()).digest()
            self.expires = int(time.time()) + self.lifetime
            self.code_revision = secrets.token_hex(8)
            self.clients.clear()
            self.attempts.clear()

    def authenticate(self, authorization):
        with self.lock:
            supplied = authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else ""
            return time.time() < self.expires and hmac.compare_digest(hashlib.sha256(supplied.encode()).digest(), self.digest)

    def code(self, ip, port):
        with self.lock:
            return {"app": "market-dashboard-phone", "v": 1, "url": f"http://{ip}:{port}", "token": self.token, "expiresAt": self.expires}

    def record(self, peer, path, status):
        with self.lock:
            previous = self.clients.get(peer, {})
            self.clients[peer] = {"ip": peer, "lastSeen": int(time.time()), "path": path,
                                  "status": status, "requests": previous.get("requests", 0) + 1,
                                  "phone": peer not in self.local_addresses}

    def status(self):
        with self.lock:
            return {"app": "market-dashboard-phone-link", "version": 1, "expiresAt": self.expires, "codeRevision": self.code_revision,
                    "interfaces": [{"name": i.name, "ip": i.ip} for i in self.interfaces],
                    "clients": list(self.clients.values()), "attempts": list(self.attempts.values()), "preview": dict(self.preview)}

    def observe(self, peer, path, status, authenticated):
        safe_path = path if path in {"/health", *("/api/" + x for x in GET_PATHS | POST_PATHS)} else "/other"
        with self.lock:
            if len(self.attempts) >= 32 and peer not in self.attempts:
                del self.attempts[min(self.attempts, key=lambda ip: self.attempts[ip]["lastSeen"])]
            self.attempts[peer] = {"ip": peer, "path": safe_path, "status": status, "lastSeen": int(time.time()),
                                   "authenticated": authenticated, "phone": peer not in self.local_addresses}


class Bindings:
    def __init__(self, state, port=8789):
        self.state = state
        self.port = port
        self.servers = {}

    def refresh(self, interfaces):
        desired = {i.ip: i for i in interfaces}
        previous = set(self.servers)
        for ip in list(self.servers):
            if ip not in desired:
                server = self.servers.pop(ip)
                server.shutdown()
                server.server_close()
        for ip, interface in desired.items():
            if ip in self.servers:
                self.servers[ip].network = interface.network
                continue
            try:
                server = Server((ip, self.port), self.state, network=interface.network)
            except OSError:
                continue
            serve_in_thread(server)
            self.servers[ip] = server
        with self.state.lock:
            self.state.interfaces = [i for i in interfaces if i.ip in self.servers]
            self.state.local_addresses.update(desired)
        return previous != set(self.servers)

    def close(self):
        for server in self.servers.values():
            server.shutdown()
            server.server_close()
        self.servers.clear()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, state, control=False, network=None, bridge_port=8789):
        self.state = state
        self.control = control
        self.network = network
        self.bridge_port = bridge_port
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, *args):
        pass

    def send(self, status, body, content_type="application/json; charset=utf-8"):
        if not self.server.control:
            try:
                path = urlsplit(self.path).path
            except ValueError:
                path = "/other"
            self.server.state.observe(self.client_address[0], path, status, getattr(self, "authenticated", False))
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if content_type.startswith("text/html"):
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self'; frame-ancestors 'none'; connect-src 'self'")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def dispatch(self):
        server, state = self.server, self.server.state
        peer = self.client_address[0]
        host, port = server.server_address
        allowed_hosts = {f"{host}:{port}"}
        if server.control:
            allowed_hosts.add(f"localhost:{port}")
        if self.headers.get("Host") not in allowed_hosts:
            return self.send(403, {"error": "地址校验失败"})
        if server.control:
            if peer != "127.0.0.1" or self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
                return self.send(403, {"error": "管理页仅限本机"})
            return self.owner()
        if not server.network or ipaddress.ip_address(peer) not in server.network:
            return self.send(403, {"error": "请连接同一局域网"})
        if self.headers.get("Origin"):
            return self.send(403, {"error": "不接受跨站访问"})
        parsed = urlsplit(self.path)
        if parsed.scheme or parsed.netloc or parsed.fragment:
            return self.send(400, {"error": "地址格式错误"})
        if self.command == "GET" and self.path == "/health":
            return self.send(200, {"app": "market-dashboard-phone-link", "version": 1})
        if not state.authenticate(self.headers.get("Authorization", "")):
            return self.send(401, {"error": "连接码无效或已过期，请重新扫码"})
        self.authenticated = True
        allowed = GET_PATHS if self.command == "GET" else POST_PATHS
        if parsed.path not in {"/api/" + x for x in allowed}:
            return self.send(404, {"error": "此接口未向手机开放"})
        body = None
        if self.command == "POST":
            body = self.read_json()
            if body is None:
                return
        target = state.upstream + self.path
        request = Request(target, data=body, method=self.command, headers={"Content-Type": "application/json"})
        try:
            try:
                response = build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=18)
            except HTTPError as error:
                response = error
            with response:
                content = response.read(8 * 1024 * 1024 + 1)
                status = response.code
                if len(content) > 8 * 1024 * 1024:
                    return self.send(502, {"error": "后台响应过大"})
                if not response.headers.get("Content-Type", "").startswith("application/json"):
                    return self.send(502, {"error": "后台响应格式错误"})
            state.record(peer, parsed.path, status)
            client_version = self.headers.get("X-Market-Client-Version", "")
            if client_version and len(client_version) <= 80 and all(ch.isalnum() or ch in ".-_" for ch in client_version):
                with state.lock:
                    state.clients[peer]["clientVersion"] = client_version
            self.send(status, content)
        except (OSError, ValueError, TimeoutError):
            state.record(peer, parsed.path, 502)
            self.send(502, {"error": "电脑后台暂时无法访问，请检查启动窗口"})

    def read_json(self):
        if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            self.send(400, {"error": "仅支持 JSON"})
            return None
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if not 0 <= length <= 256 * 1024:
            self.send(413, {"error": "请求体长度不合法"})
            return None
        body = self.rfile.read(length)
        try:
            if len(body) != length or not isinstance(json.loads(body), dict):
                raise ValueError()
        except (ValueError, UnicodeDecodeError):
            self.send(400, {"error": "JSON 内容无效"})
            return None
        return body

    def owner(self):
        state = self.server.state
        path = urlsplit(self.path)
        if self.command == "POST":
            expected_origin = "http://" + self.headers.get("Host", "")
            if self.headers.get("Origin") != expected_origin or not hmac.compare_digest(self.headers.get("X-Link-CSRF", ""), state.csrf):
                return self.send(403, {"error": "请在本机管理页操作"})
            if path.path == "/reset":
                state.rotate()
                return self.send(200, {"ok": True})
            if path.path == "/preview":
                callback = getattr(self.server, "preview_callback", None)
                if callback:
                    callback()
                    return self.send(200, {"ok": True})
            return self.send(404, {"error": "页面不存在"})
        if path.path == "/status":
            return self.send(200, state.status())
        if path.path == "/qr.svg":
            ip = parse_qs(path.query).get("ip", [""])[0]
            if ip not in {i.ip for i in state.interfaces}:
                return self.send(404, {"error": "网络地址无效"})
            import qrcode
            from qrcode.image.svg import SvgPathImage
            image = qrcode.make(json.dumps(state.code(ip, self.server.bridge_port), separators=(",", ":")), image_factory=SvgPathImage, box_size=12, border=4)
            buffer = io.BytesIO()
            image.save(buffer)
            return self.send(200, buffer.getvalue(), "image/svg+xml")
        if path.path == "/preview.png":
            preview = ROOT / "data" / "phone" / "preview.png"
            if state.preview["state"] == "ready" and preview.is_file():
                return self.send(200, preview.read_bytes(), "image/png")
            return self.send(404, {"error": "微信预览码尚未生成"})
        if path.path == "/":
            html = (ROOT / "static" / "phone-link.html").read_text("utf-8").replace("__CSRF__", state.csrf)
            return self.send(200, html.encode(), "text/html; charset=utf-8")
        return self.send(404, {"error": "页面不存在"})


def serve_in_thread(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    server.serving_thread = thread
    return thread
