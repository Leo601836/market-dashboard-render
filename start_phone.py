import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from phone_link import Bindings, LinkState, Server, discover_interfaces, serve_in_thread
from start_miniprogram import devtools, start_backend


ROOT = Path(__file__).resolve().parent
PANEL = "http://127.0.0.1:8790"


def existing():
    try:
        with build_opener(ProxyHandler({})).open(PANEL + "/status", timeout=1) as response:
            status = json.load(response)
            return status if status.get("app") == "market-dashboard-phone-link" else None
    except (OSError, ValueError):
        return False


def main():
    current = existing()
    if current:
        webbrowser.open(PANEL)
        print("已打开现有手机联调页。连接码请只在本机页面查看。", flush=True)
        return
    start_backend()
    interfaces = discover_interfaces()
    if not interfaces:
        raise RuntimeError("没有可用的局域网地址。请先将电脑和手机连到同一 Wi-Fi 后重试。")
    try:
        import qrcode
    except ImportError:
        raise RuntimeError("缺少二维码组件，请在此目录运行 python -m pip install --target .phone-deps -r requirements-phone.txt")
    state = LinkState(interfaces)
    servers = []
    bindings = Bindings(state)
    try:
        bindings.refresh(interfaces)
        if not bindings.servers:
            raise RuntimeError("局域网连接端口 8789 不可用，请检查是否被其他程序占用。")
        control = Server(("127.0.0.1", 8790), state, control=True)
        servers.append(control)
        preview_lock = threading.Lock()

        def preview():
            if not preview_lock.acquire(blocking=False):
                return

            def run():
                try:
                    state.preview = {"state": "working", "message": "微信正在编译并生成预览码，请稍候"}
                    executable = devtools()
                    if not executable:
                        raise RuntimeError("未找到微信开发者工具")
                    output = ROOT / "data" / "phone"
                    output.mkdir(parents=True, exist_ok=True)
                    image = output / "preview.png"
                    if image.exists():
                        image.unlink()
                    result = subprocess.run([str(executable.with_name("cli.bat")), "preview", "--project", str(ROOT / "miniprogram"),
                                             "--qr-format", "image", "--qr-output", str(image), "--qr-size", "600", "--lang", "zh"],
                                            cwd=executable.parent, capture_output=True, timeout=100,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if result.returncode != 0 or not image.is_file() or image.stat().st_size < 300:
                        raise RuntimeError("请在微信开发者工具项目列表选择 market-alert-dashboard 并打开，再点击顶部“预览”，扫描工具显示的微信码。此页第二步的电脑连接码仍可正常使用。")
                    state.preview = {"state": "ready", "message": "用当前开发者工具登录的微信扫码，进入小程序后继续第二步", "generatedAt": int(time.time())}
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                    message = str(error) if isinstance(error, RuntimeError) else "自动生成暂不可用，请到微信开发者工具点击顶部“预览”。"
                    state.preview = {"state": "manual", "message": message}
                finally:
                    preview_lock.release()

            threading.Thread(target=run, daemon=True).start()

        control.preview_callback = preview
        for server in servers:
            serve_in_thread(server)
        metadata = {"pid": os.getpid(), "controlURL": PANEL, "bridgePort": 8789,
                    "interfaces": state.status()["interfaces"], "startedAt": int(time.time()), "tokenSaved": False}
        (ROOT / "data" / "phone-link.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), "utf-8")
        webbrowser.open(PANEL)
        if "--no-preview" in sys.argv:
            state.preview = {"state": "manual", "message": "手机已进入小程序时，直接在小程序内扫描第二步的电脑连接码。需要重新进入时，在微信开发者工具点击顶部“预览”。"}
        else:
            preview()
        print("手机联调页：" + PANEL, flush=True)
        print("电脑和手机请连接同一 Wi-Fi。请保持此窗口开启；Ctrl+C 只关闭手机连接服务。", flush=True)
        if len(bindings.servers) != len(interfaces):
            print("部分网络地址无法监听，已使用其余地址。", flush=True)
        while True:
            time.sleep(1)
            if bindings.refresh(discover_interfaces()):
                metadata["interfaces"] = state.status()["interfaces"]
                (ROOT / "data" / "phone-link.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), "utf-8")
    except KeyboardInterrupt:
        print("手机连接服务已关闭，电脑看板仍可继续使用。", flush=True)
    finally:
        bindings.close()
        for server in servers:
            if getattr(server, "serving_thread", None):
                server.shutdown()
            server.server_close()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError) as error:
        raise SystemExit(str(error))
