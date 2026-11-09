import json
import os
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class AzureTranslation:
    def __init__(self):
        self.key = os.getenv("DASHBOARD_AZURE_TRANSLATOR_KEY", "").strip()
        self.region = os.getenv("DASHBOARD_AZURE_TRANSLATOR_REGION", "").strip()
        self.retry_at = 0

    @property
    def configured(self):
        return bool(self.key)

    def translate(self, texts):
        if not self.configured or time.monotonic() < self.retry_at:
            raise RuntimeError("官方云翻译暂未就绪")
        headers = {"Content-Type": "application/json", "Ocp-Apim-Subscription-Key": self.key}
        if self.region:
            headers["Ocp-Apim-Subscription-Region"] = self.region
        request = Request("https://api.cognitive.microsofttranslator.com/translate?api-version=3.0&to=zh-Hans",
                          data=json.dumps([{"Text": text} for text in texts]).encode(), headers=headers, method="POST")
        try:
            with urlopen(request, timeout=12) as response:
                body = response.read(2 * 1024 * 1024)
            rows = json.loads(body)
            if not isinstance(rows, list) or len(rows) != len(texts):
                raise ValueError("云翻译返回条数不匹配")
            outputs = [row["translations"][0]["text"] for row in rows]
            if not all(isinstance(text, str) and text.strip() for text in outputs):
                raise ValueError("云翻译返回空内容")
            return outputs
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            self.retry_at = time.monotonic() + 60
            raise RuntimeError("官方云翻译暂不可用，使用本地翻译") from None
