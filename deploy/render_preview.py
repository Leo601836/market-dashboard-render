import os
from pathlib import Path
from tempfile import TemporaryDirectory

from app import ROOT, Dashboard, Server, Workers, ChineseNews, Handler
from deploy.restore_snapshot import restore


class PreviewHandler(Handler):
    def do_POST(self):
        self.close_connection = True
        self.result({"error": "在线试用版仅供浏览"}, 403)


def main():
    with TemporaryDirectory(prefix="market-preview-") as temporary:
        data = Path(temporary) / "state"
        restore(ROOT / "data" / "supabase-market-snapshot.json.gz", data)
        dashboard = Dashboard(data / "market.sqlite3", chinese=ChineseNews(ROOT / "data", data / "news-zh.sqlite3"))
        workers = Workers(dashboard, False)
        workers.notifications.step = lambda now: None
        with Server(int(os.environ.get("PORT", "10000")), dashboard, workers.stop,
                    board_quotes=workers.request_board_quotes, host="0.0.0.0") as server:
            server.RequestHandlerClass = PreviewHandler
            workers.start()
            try:
                server.serve_forever()
            finally:
                workers.stop.set()


if __name__ == "__main__":
    main()
