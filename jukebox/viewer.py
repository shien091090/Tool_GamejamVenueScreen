"""點播畫面的小伺服器: 提供 web/player.html、倒數計時頁 (/countdown), 以及 /state (點播機存的 state.json + 伺服器時間)。
跟點播機分開跑, 只讀檔不寫檔, 開關它都不影響點歌。

用法: python viewer.py  → 瀏覽器打開 http://127.0.0.1:8770 (埠號可在 config.json 的 viewer_port 改)
      python viewer.py --countdown  → 打開倒數計時頁
"""
import json
import sys
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
STATE = HERE / "state.json"
COUNTDOWN = HERE.parent / "countdown" / "index.html"
DEFAULT_PORT = 8770
_seen = {}   # 舊版點播機沒存開始時間時, 記下第一次看到目前這首的時間


def load_port() -> int:
    for name in ("config.json", "config.example.json"):
        try:
            return int(json.loads((HERE / name).read_text(encoding="utf-8")).get("viewer_port", DEFAULT_PORT))
        except (OSError, ValueError):
            continue
    return DEFAULT_PORT


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(HERE / "web"), **kw)

    def _send(self, body: bytes, ctype: str):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")   # 讓倒數計時網頁 (直接開本機檔案時) 也能讀
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/state":
            try:
                data = json.loads(STATE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            data.pop("last_key", None)
            data["now"] = time.time()
            # 舊版點播機沒存開始時間: 用「這個畫面第一次看到這首歌」的時間代替
            cur = data.get("current")
            if cur and not data.get("current_started"):
                if _seen.get("vid") != cur["video_id"]:
                    _seen.update(vid=cur["video_id"], at=time.time())
                data["current_started"] = _seen["at"]
            self._send(json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
            return
        if path in ("/countdown", "/countdown/"):
            self._send(COUNTDOWN.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/":
            self.path = "/player.html"
        super().do_GET()

    def log_message(self, *a):   # 不要每秒洗一行紀錄
        pass


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    port = load_port()
    url = f"http://127.0.0.1:{port}"
    print(f"點播畫面: {url}   倒數計時: {url}/countdown   (關掉這個視窗就停止)")
    if "--no-open" not in sys.argv:
        webbrowser.open(url + "/countdown" if "--countdown" in sys.argv else url)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
