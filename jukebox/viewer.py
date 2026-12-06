"""倒數計時畫面的小伺服器: 提供倒數頁 (/countdown), 以及 /state (點播機存的 state.json + 伺服器時間)。
只讀檔不寫檔, 開關它都不影響點歌。平常由控制台 (panel.py) 在背景啟動。

單獨測試: python viewer.py  → 瀏覽器打開 http://127.0.0.1:8770/countdown (埠號在 config.json 的 viewer_port)
"""
import json
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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


def read_state() -> dict:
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
    return data


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")   # 讓直接開本機檔案的倒數頁也能讀
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/state":
            self._send(200, json.dumps(read_state(), ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
        elif path in ("/countdown", "/countdown/"):
            self._send(200, COUNTDOWN.read_bytes(), "text/html; charset=utf-8")
        elif path == "/":
            self._send(302, b"", "text/plain", [("Location", "/countdown")])
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, *a):   # 不要每秒洗一行紀錄
        pass


def start_server(port: int) -> ThreadingHTTPServer:
    """在背景執行緒啟動; 埠號被佔用時丟 OSError"""
    ThreadingHTTPServer.allow_reuse_address = False   # Windows 上不關掉的話, 兩個程式可以搶同一個埠
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    port = load_port()
    url = f"http://127.0.0.1:{port}/countdown"
    print(f"倒數計時: {url}  (關掉這個視窗就停止)")
    srv = start_server(port)
    webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()
