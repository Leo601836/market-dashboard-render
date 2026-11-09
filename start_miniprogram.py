import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT / "miniprogram"
URL = "http://127.0.0.1:8787/api/health"
APP = "微信开发者工具.exe"


def health():
    try:
        with build_opener(ProxyHandler({})).open(URL, timeout=1) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


def start_backend():
    current = health()
    if not current:
        process = subprocess.Popen(
            [sys.executable, "-B", str(ROOT / "app.py")], cwd=ROOT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(24):
            current = health()
            if current or process.poll() is not None:
                break
            time.sleep(.25)
    if (not current or current.get("app") != "global-market-dashboard"
            or current.get("version", 0) < 5 or current.get("mode") != "live"):
        raise RuntimeError("需要新版本机看板。请在旧看板启动窗口按 Ctrl+C，再双击 start.cmd 后重试。")


def devtools():
    paths = [ROOT / ".wechat-tools" / "ide" / APP]
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.getenv(variable)
        if base:
            paths.extend(Path(base) / name / APP for name in (
                "Tencent/微信开发者工具", "Tencent/微信web开发者工具", "微信开发者工具", "Programs/微信开发者工具",
            ))
    return next((path for path in paths if path.is_file()), None)


def main():
    executable = devtools()
    if not executable:
        raise RuntimeError("未找到微信开发者工具。安装后重新运行此脚本。\n项目目录 " + str(PROJECT))
    start_backend()
    cli = executable.with_name("cli.bat")
    if cli.is_file():
        try:
            result = subprocess.run(
                [str(cli), "open", "--project", str(PROJECT), "--lang", "zh"],
                cwd=executable.parent, stdin=subprocess.DEVNULL, capture_output=True,
                encoding="utf-8", errors="replace", timeout=22,
            )
            output = result.stdout + result.stderr
            if result.returncode == 0 and "[error]" not in output and "×" not in output and (
                "打开 IDE 项目" in result.stdout or "success" in result.stdout.lower() or "√" in result.stdout
            ):
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
    subprocess.Popen([str(executable)], cwd=executable.parent)
    print("在微信开发者工具中登录后，选择导入并打开 " + str(PROJECT), flush=True)
    print("AppID 选择测试号。", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError) as error:
        raise SystemExit(str(error))
