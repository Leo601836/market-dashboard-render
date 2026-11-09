import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from app import ROOT, Dashboard, Server, ChineseNews, Handler
from deploy.restore_snapshot import restore


class PreviewHandler(Handler):
    def valid_host(self):
        hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
        host = self.headers.get("Host", "")
        return super().valid_host() or bool(hostname and host in {hostname, f"{hostname}:443"})

    def do_POST(self):
        self.close_connection = True
        self.result({"error": "在线试用版仅供浏览"}, 403)


def main():
    with TemporaryDirectory(prefix="market-preview-") as temporary:
        data = Path(temporary) / "state"
        restore(ROOT / "data" / "supabase-market-snapshot.json.gz", data)
        dashboard = Dashboard(data / "market.sqlite3", chinese=ChineseNews(ROOT / "data", data / "news-zh.sqlite3"))
        dashboard.source("snapshot", "试用快照", "off", message="当前显示已保存的市场数据")
        with Server(int(os.environ.get("PORT", "10000")), dashboard, threading.Event(),
                    offline=True, host="0.0.0.0") as server:
            server.RequestHandlerClass = PreviewHandler
            try:
                server.serve_forever()
            finally:
                server.stop.set()
                dashboard.close()


if __name__ == "__main__":
    main()
