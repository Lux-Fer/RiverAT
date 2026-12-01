import json, urllib.request
import os

_PROXY = os.getenv("HTTPS_PROXY") or "http://127.0.0.1:7892"
urllib.request.install_opener(
    urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": _PROXY, "https": _PROXY})
    )
)

MAX_LEN = 4000

class Telegram:
    def __init__(self, token, timeout=30):
        self.base = f"https://api.telegram.org/bot{token}/"
        self.timeout = timeout
        self.offset = 0
        self.pending = []
    
    def _call(self, method, **params):
        req = urllib.request.Request(self.base + method, data=json.dumps(params).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout + 10) as r:
            body = json.loads(r.read())
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API错误：{body}")
        return body["result"]

    def fetch(self, timeout=None):
        updates = self._call("getUpdates", offset=self.offset, timeout=self.timeout if timeout is None else timeout)
        out = []
        for u in updates:
            self.offset = u["update_id"] + 1
            m = u.get("message")
            if m and "text" in m and m["chat"]["type"] == "private":
                out.append((m["chat"]["id"], m["from"]["id"], m["text"]))
        return out
    
    def poll(self, timeout=None):
        if self.pending:
            out, self.pending = self.pending, []
            return out    
        return self.fetch(timeout)

    def send(self, chat_id, text):
        text = text or "（空回复）"
        for i in range(0, len(text), MAX_LEN):
            self._call("sendMessage", chat_id=chat_id, text=text[i:i + MAX_LEN])