import argparse
import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent
TEST_APPID = "wx7350c637365d1ced"
MODULES = "app board_sources boards bridge candles catalog demo derivatives engine finance_lexicon market_quotes news_analysis news_chinese notify official_evidence paper providers public_accounts public_boards public_server releases social_news symbols translation_service wechat_push".split()
DATA_FILES = "boards-bootstrap.json news-evidence-bootstrap.json news-zh-reviewed.json news-zh-summaries-reviewed.json".split()


def validate(appid, origin, operator, contact):
    errors = []
    if not re.fullmatch(r"wx[a-f0-9]{16}", appid) or appid == TEST_APPID:
        errors.append("需要自己的正式小程序 AppID，测试号不能用于公开发布")
    try:
        url = urlsplit(origin)
        valid = url.scheme == "https" and re.fullmatch(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}", url.hostname or "") and not url.username and not url.password and url.path in {"", "/"} and not url.query and not url.fragment and not url.port
        if (url.hostname or "").endswith(("example.com", "example.org", "example.net")):
            valid = False
    except ValueError:
        valid = False
    if not valid:
        errors.append("需要实际可用并已配置到微信后台的 HTTPS 域名")
    if not operator.strip() or not contact.strip():
        errors.append("需要公开的运营方名称和联系渠道")
    return errors


def prepare(destination, appid, origin, operator, contact):
    errors = validate(appid, origin, operator, contact)
    if errors:
        raise ValueError("；".join(errors))
    destination = destination.resolve()
    release_root = (ROOT / ".releases").resolve()
    if not destination.is_relative_to(release_root) or destination == release_root or destination.exists():
        raise ValueError("交付目录必须是 .releases 中尚不存在的新目录")
    mini, backend = destination / "miniprogram", destination / "backend"
    for source in (ROOT / "miniprogram").rglob("*"):
        if source.is_file() and source.suffix in {".js", ".json", ".wxml", ".wxss", ".wav"} and source.name != "project.private.config.json":
            target = mini / source.relative_to(ROOT / "miniprogram")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    config = (mini / "config.js").read_text("utf8")
    config = re.sub(r"const endpoints = \{[^;]+;", "const endpoints = " + json.dumps({"trial": origin.rstrip("/"), "release": origin.rstrip("/")}) + ";", config, count=1)
    (mini / "config.js").write_text(config, "utf8")
    project = json.loads((mini / "project.config.json").read_text("utf8"))
    project.update(appid=appid, projectname="market-alert-dashboard-public")
    project.setdefault("setting", {})["urlCheck"] = True
    (mini / "project.config.json").write_text(json.dumps(project, ensure_ascii=False, indent=2), "utf8")
    (mini / "release-info.js").write_text("module.exports = " + json.dumps({"operator": operator, "contact": contact, "privacyUpdated": datetime.now().date().isoformat()}, ensure_ascii=False) + ";\n", "utf8")
    backend.mkdir(parents=True)
    for name in [*(module + ".py" for module in MODULES), "calendar.json", "observations.json", "requirements-public.txt", "public.env.example", "start-public.cmd", "上线准备.md"]:
        shutil.copy2(ROOT / name, backend / name)
    (backend / "data").mkdir()
    for name in DATA_FILES:
        if (ROOT / "data" / name).is_file():
            shutil.copy2(ROOT / "data" / name, backend / "data" / name)
    if (ROOT / "data/zh-model").is_dir():
        shutil.copytree(ROOT / "data/zh-model", backend / "data/zh-model")
    shutil.copy2(ROOT / "deploy/Dockerfile", backend / "Dockerfile")
    shutil.copy2(ROOT / "deploy/nginx.conf.example", destination / "nginx.conf.example")
    hashes = {str(path.relative_to(destination)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest() for path in destination.rglob("*") if path.is_file()}
    report = {"sourcePrepared": True, "publicReleaseReady": False, "files": hashes,
              "pending": ["部署实际 HTTPS 服务并验证证书、微信合法域名及微信登录", "配置并真机验证订阅模板及实际送达", "核对隐私声明、实际备份保留期、主体与服务类目", "确认新闻、行情及板块的数据授权与完整度", "新版安卓与 iOS 真机验收及小规模并发试运行"]}
    (destination / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
    return report


def main():
    parser = argparse.ArgumentParser(description="生成隔离的正式版源码包，不上传、不修改当前真机联调项目")
    parser.add_argument("--appid", default="")
    parser.add_argument("--origin", default="")
    parser.add_argument("--operator", default="")
    parser.add_argument("--contact", default="")
    parser.add_argument("--prepare", action="store_true")
    args = parser.parse_args()
    errors = validate(args.appid, args.origin, args.operator, args.contact)
    report = {"sourcePrepared": False, "publicReleaseReady": False, "missing": errors}
    if args.prepare:
        if errors:
            raise SystemExit("；".join(errors))
        destination = ROOT / ".releases" / datetime.now().strftime("%Y%m%d-%H%M%S")
        report = prepare(destination, args.appid, args.origin, args.operator, args.contact)
        print("源码包已生成：" + str(destination))
    else:
        (ROOT / "data/audit-mobile").mkdir(parents=True, exist_ok=True)
        (ROOT / "data/audit-mobile/release-readiness.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
        print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
