import os
from pathlib import Path
from tempfile import TemporaryDirectory

from app import ROOT, Dashboard, Server, ChineseNews, Handler, Workers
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
        workers = Workers(dashboard, False)
        jobs = {"yahoo", "stream_binance", "okx", "fed", "bls", "hkgov", "bbc_business",
                "rthk_finance", "cnbc", "coindesk", "consensus_calendar", "maint"}
        workers.jobs = [job for job in workers.jobs if job[0] in jobs]
        workers.notifications.step = lambda now: None
        with Server(int(os.environ.get("PORT", "10000")), dashboard, workers.stop,
                    offline=True, host="0.0.0.0") as server:
            server.RequestHandlerClass = PreviewHandler
            workers.start()
            try:
                server.serve_forever()
            finally:
                server.stop.set()


if __name__ == "__main__":
    main()
