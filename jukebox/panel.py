"""Game Jam 現場控制台: 一個小視窗統合所有設定與操作。

- 填寫/儲存 config.json 的所有設定
- 啟動/停止點播機 (jukebox.py), 輸出顯示在視窗下方
- 開啟倒數計時畫面 (在背景跑 viewer 伺服器)
- 檢查 Slack 連線 (jukebox.py --probe)
- 切換 Slack 帳號 (清掉 chrome-profile)

用法: 雙擊根目錄的「開啟控制台.bat」
"""
import importlib
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import deps
from slack_web import parse_thread_link
import viewer

HERE = Path(__file__).parent
CONFIG = HERE / "config.json"
EXAMPLE = HERE / "config.example.json"
PROFILE = HERE / "chrome-profile"
STOP = HERE / "stop.flag"
STOP_WAIT = 20   # 按停止後等點播機自己收尾幾秒, 超過就強制結束
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FONT = ("Microsoft JhengHei UI", 10)


def load_config() -> dict:
    cfg = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    if CONFIG.exists():
        cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    return cfg


def update_config(**kv):
    """只改指定欄位, 其他照舊 (不做檢查, 給自動偵測用)"""
    cfg = load_config()
    cfg.update(kv)
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class Panel:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.proc = None          # 點播機或連線檢查的程序
        self.proc_kind = ""       # "run" / "probe"
        self.server = None        # 倒數畫面伺服器
        self.server_port = None
        self.installing = False   # 正在安裝 mpv / yt-dlp 等, 期間不能啟動點播機
        self.lines = queue.Queue()
        root.title("Game Jam 現場控制台")
        root.option_add("*Font", FONT)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.build()
        self.fill(load_config())
        self.refresh()
        root.after(200, self.pump)
        root.after(300, self.check_deps)

    # ---------- 畫面 ----------
    def build(self):
        pad = dict(padx=6, pady=3)
        box = ttk.LabelFrame(self.root, text="設定")
        box.pack(fill="x", padx=10, pady=(10, 4))
        box.columnconfigure(1, weight=1)
        self.v = {
            "channel_url": tk.StringVar(), "thread_link": tk.StringVar(),
            "volume": tk.IntVar(), "poll_seconds": tk.IntVar(),
            "announce_next_song": tk.BooleanVar(), "viewer_port": tk.IntVar(),
            "mpv_path": tk.StringVar(), "ytdlp_path": tk.StringVar(),
        }
        rows = [
            ("Slack 頻道網址", "channel_url", "Slack 網頁版進到頻道後, 網址列的網址 (https://app.slack.com/client/T.../C...)"),
            ("對話串連結", "thread_link", "訊息上「⋯」→「複製連結」。留空 = 監看整個頻道"),
        ]
        r = 0
        for label, key, hint in rows:
            ttk.Label(box, text=label).grid(row=r, column=0, sticky="w", **pad)
            ttk.Entry(box, textvariable=self.v[key], width=60).grid(row=r, column=1, columnspan=2, sticky="ew", **pad)
            ttk.Label(box, text=hint, foreground="#777", font=(FONT[0], 9)).grid(row=r + 1, column=1, columnspan=2, sticky="w", padx=6)
            r += 2

        ttk.Label(box, text="音量").grid(row=r, column=0, sticky="w", **pad)
        vol = ttk.Frame(box)
        vol.grid(row=r, column=1, columnspan=2, sticky="w", **pad)
        ttk.Scale(vol, from_=0, to=100, variable=self.v["volume"], length=200,
                  command=lambda s: self.v["volume"].set(int(float(s)))).pack(side="left")
        ttk.Label(vol, textvariable=self.v["volume"], width=4).pack(side="left", padx=6)
        r += 1

        ttk.Label(box, text="幾秒讀一次訊息").grid(row=r, column=0, sticky="w", **pad)
        ttk.Spinbox(box, from_=1, to=30, textvariable=self.v["poll_seconds"], width=6).grid(row=r, column=1, sticky="w", **pad)
        r += 1
        ttk.Checkbutton(box, text="換下一首時在 Slack 發「現在播放」", variable=self.v["announce_next_song"]).grid(
            row=r, column=1, columnspan=2, sticky="w", **pad)
        r += 1
        ttk.Label(box, text="倒數畫面埠號").grid(row=r, column=0, sticky="w", **pad)
        ttk.Spinbox(box, from_=1024, to=65535, textvariable=self.v["viewer_port"], width=8).grid(row=r, column=1, sticky="w", **pad)
        r += 1
        for label, key in (("mpv 位置", "mpv_path"), ("yt-dlp 位置", "ytdlp_path")):
            ttk.Label(box, text=label).grid(row=r, column=0, sticky="w", **pad)
            ttk.Entry(box, textvariable=self.v[key]).grid(row=r, column=1, sticky="ew", **pad)
            ttk.Button(box, text="瀏覽…", command=lambda k=key: self.browse(k)).grid(row=r, column=2, **pad)
            r += 1
        ttk.Button(box, text="儲存設定", command=self.save).grid(row=r, column=1, sticky="w", **pad)

        ops = ttk.LabelFrame(self.root, text="操作")
        ops.pack(fill="x", padx=10, pady=4)
        self.btn_run = ttk.Button(ops, text="▶ 啟動點播機", command=self.toggle_run, width=16)
        self.btn_run.grid(row=0, column=0, **pad)
        ttk.Button(ops, text="⏱ 開啟倒數計時畫面", command=self.open_countdown, width=18).grid(row=0, column=1, **pad)
        self.btn_probe = ttk.Button(ops, text="檢查 Slack 連線", command=self.probe, width=16)
        self.btn_probe.grid(row=0, column=2, **pad)
        self.btn_switch = ttk.Button(ops, text="切換 Slack 帳號", command=self.switch_account, width=16)
        self.btn_switch.grid(row=0, column=3, **pad)
        self.status = tk.StringVar()
        ttk.Label(ops, textvariable=self.status, foreground="#2a6").grid(row=1, column=0, columnspan=4, sticky="w", **pad)

        logbox = ttk.LabelFrame(self.root, text="訊息")
        logbox.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        self.log_text = tk.Text(logbox, height=12, wrap="word", state="disabled", font=("Consolas", 9))
        sb = ttk.Scrollbar(logbox, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_text.pack(fill="both", expand=True)

    def fill(self, cfg):
        for k, var in self.v.items():
            val = cfg.get(k, "")
            if "貼上" in str(val):   # 範本裡的提示文字不要填進欄位
                val = ""
            var.set(val)

    def browse(self, key):
        p = filedialog.askopenfilename(title="選擇程式", filetypes=[("程式", "*.exe"), ("全部", "*.*")])
        if p:
            self.v[key].set(p)

    def log(self, msg):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", msg.rstrip("\n") + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def refresh(self):
        busy = self.proc is not None or self.installing
        self.btn_run.configure(text="■ 停止點播機" if self.proc_kind == "run" else "▶ 啟動點播機",
                               state="disabled" if self.proc_kind == "probe" or self.installing else "normal")
        self.btn_probe.configure(state="disabled" if busy else "normal")
        self.btn_switch.configure(state="disabled" if busy else "normal")
        if self.installing:
            parts = ["正在安裝必要程式…"]
        else:
            parts = ["點播機: " + {"run": "執行中", "probe": "檢查連線中"}.get(self.proc_kind, "已停止")]
        if self.server:
            parts.append(f"倒數畫面: http://127.0.0.1:{self.server_port}/countdown")
        self.status.set("    ".join(parts))

    # ---------- 設定 ----------
    def collect(self):
        """讀欄位並檢查, 有錯就跳訊息並回傳 None"""
        try:
            cfg = {k: var.get() for k, var in self.v.items()}
        except tk.TclError:
            messagebox.showerror("設定有誤", "數字欄位 (音量、秒數、埠號) 請填數字")
            return None
        cfg = {k: v.strip() if isinstance(v, str) else v for k, v in cfg.items()}
        if not cfg["channel_url"].startswith("https://app.slack.com/client/"):
            messagebox.showerror("設定有誤", "Slack 頻道網址要長得像 https://app.slack.com/client/T.../C...\n"
                                 "(用瀏覽器打開 Slack 網頁版, 進到頻道後複製網址列)")
            return None
        if cfg["thread_link"] and not parse_thread_link(cfg["thread_link"])[0]:
            messagebox.showerror("設定有誤", "對話串連結看不懂, 請在訊息上按「⋯」→「複製連結」貼上, 或留空監看整個頻道")
            return None
        if not 1024 <= cfg["viewer_port"] <= 65535:
            messagebox.showerror("設定有誤", "埠號請填 1024–65535")
            return None
        cfg["volume"] = max(0, min(100, cfg["volume"]))
        cfg["poll_seconds"] = max(1, cfg["poll_seconds"])
        return cfg

    def save(self, quiet=False):
        cfg = self.collect()
        if cfg is None:
            return None
        CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if not quiet:
            self.log("設定已儲存" + (" (點播機執行中, 重新啟動後才會套用)" if self.proc_kind == "run" else ""))
        return cfg

    # ---------- 點播機 ----------
    def spawn(self, kind, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        self.proc = subprocess.Popen(
            [deps.console_python(), "jukebox.py", *args], cwd=HERE, env=env, creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.proc_kind = kind
        proc = self.proc
        threading.Thread(target=self.reader, args=(proc,), daemon=True).start()
        self.refresh()

    def reader(self, proc):
        for raw in proc.stdout:
            self.lines.put(raw.decode("utf-8", errors="replace"))
        proc.wait()
        self.lines.put(proc)   # 程序結束的通知

    def pump(self):
        while True:
            try:
                item = self.lines.get_nowait()
            except queue.Empty:
                break
            if callable(item):   # 背景執行緒要求在畫面執行緒做的事
                item()
            elif isinstance(item, subprocess.Popen):
                if item is self.proc:
                    self.log(f"—— 點播機已結束 (代碼 {item.returncode}) ——" if self.proc_kind == "run" else "—— 連線檢查結束 ——")
                    self.proc, self.proc_kind = None, ""
                    self.refresh()
            else:
                self.log(item)
        self.root.after(200, self.pump)

    def toggle_run(self):
        if self.proc_kind == "run":
            self.stop()
            return
        if self.save(quiet=True) is None:
            return
        self.log("啟動點播機… 第一次使用會跳出 Chrome 視窗, 請在裡面登入 Slack")
        self.spawn("run")

    def probe(self):
        if self.save(quiet=True) is None:
            return
        self.log("檢查 Slack 連線: 會開 Chrome 讀一次訊息, 不回覆也不播歌")
        self.spawn("probe", "--probe")

    def stop(self, wait=False):
        """先請點播機自己收尾 (停音樂、關 Chrome), 等太久才強制結束"""
        proc = self.proc
        if not proc:
            return
        self.log("停止點播機中…")
        STOP.touch()
        self.btn_run.configure(state="disabled")

        def force():
            if proc.poll() is None:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
            STOP.unlink(missing_ok=True)

        if self.proc_kind == "probe":   # 連線檢查沒有要收尾的東西, 直接結束
            force()
        elif wait:   # 關視窗時: 等它結束再離開
            deadline = time.time() + STOP_WAIT
            while proc.poll() is None and time.time() < deadline:
                time.sleep(0.3)
            force()
        else:
            self.root.after(STOP_WAIT * 1000, force)

    # ---------- 必要程式檢查 ----------
    def check_deps(self, after_install=False):
        """檢查 mpv、yt-dlp、Python 套件、Chrome; 找到的位置自動填進設定, 缺的詢問要不要安裝"""
        importlib.invalidate_caches()   # 剛用 pip 裝好的套件才看得到
        r = deps.check({"mpv_path": self.v["mpv_path"].get(), "ytdlp_path": self.v["ytdlp_path"].get()})
        found = {k: r[name] for k, name in (("mpv_path", "mpv"), ("ytdlp_path", "ytdlp")) if r[name]}
        changed = {k: p for k, p in found.items() if p != self.v[k].get()}
        for k, p in changed.items():
            self.v[k].set(p)
        if changed:
            update_config(**changed)
        cmds = deps.install_commands(r)
        if not cmds:
            self.log("必要程式檢查: mpv、yt-dlp、Python 套件都已安裝")
        if not r["chrome"]:
            messagebox.showwarning("缺少 Google Chrome", "點播機要用 Google Chrome 開 Slack, 這台電腦沒找到。\n"
                                   "請到 https://www.google.com/chrome/ 下載安裝")
        if not cmds:
            return
        names = (["mpv"] if not r["mpv"] else []) + (["yt-dlp"] if not r["ytdlp"] else []) + r["modules"]
        if after_install:
            messagebox.showerror("安裝沒有完成", f"還是找不到: {', '.join(names)}\n請看下方訊息區的錯誤, 或照 README.txt 手動安裝")
            return
        if not r["mpv"] and not deps.has_winget():
            messagebox.showerror("缺少 mpv", "這台電腦沒有 winget, 沒辦法自動安裝 mpv。\n"
                                 "請到 https://mpv.io/installation/ 下載, 再在設定裡選 mpv 位置")
            cmds = [c for c in cmds if c[1][0] != "winget"]
            if not cmds:
                return
        steps = "\n".join(f"・{desc}" for desc, _ in cmds)
        if not messagebox.askyesno("缺少必要程式", f"點播機需要但這台電腦還沒裝: {', '.join(names)}\n\n"
                                   f"要現在自動安裝嗎? 會執行:\n{steps}\n\n需要幾分鐘, 進度顯示在下方訊息區"):
            self.log("略過安裝: 缺少 " + ", ".join(names) + ", 點播機可能無法執行")
            return
        self.installing = True
        self.refresh()

        def work():
            for desc, cmd in cmds:
                self.lines.put(f"—— {desc} ——")
                ok = deps.run(cmd, lambda s: self.lines.put(s))
                self.lines.put(f"—— {desc}: {'完成' if ok else '失敗'} ——")
            self.lines.put(self.install_done)

        threading.Thread(target=work, daemon=True).start()

    def install_done(self):
        self.installing = False
        self.refresh()
        self.check_deps(after_install=True)

    # ---------- 倒數畫面 ----------
    def open_countdown(self):
        if not self.server:
            cfg = self.save(quiet=True)
            if cfg is None:
                return
            try:
                self.server = viewer.start_server(cfg["viewer_port"])
                self.server_port = cfg["viewer_port"]
            except OSError:
                messagebox.showerror("開不起來", f"埠號 {cfg['viewer_port']} 被別的程式佔用了。\n"
                                     "請關掉其他倒數畫面或點播畫面程式, 或在設定裡換一個埠號")
                return
            self.refresh()
        elif self.v["viewer_port"].get() != self.server_port:
            self.log(f"倒數畫面已在埠號 {self.server_port} 執行, 新埠號要重開控制台才會套用")
        url = f"http://127.0.0.1:{self.server_port}/countdown"
        self.log(f"開啟倒數計時畫面: {url} (按 F 全螢幕, S 設定時間點)")
        webbrowser.open(url)

    # ---------- 帳號 ----------
    def switch_account(self):
        if not PROFILE.exists():
            messagebox.showinfo("切換 Slack 帳號", "目前沒有記住任何帳號, 直接啟動點播機, 在跳出的 Chrome 視窗登入就好")
            return
        if not messagebox.askyesno("切換 Slack 帳號", "要清掉目前記住的 Slack 登入資料嗎?\n"
                                   "下次啟動點播機時, 要在跳出的 Chrome 視窗重新登入"):
            return
        try:
            shutil.rmtree(PROFILE)
        except OSError:
            messagebox.showerror("清不掉", "點播機的 Chrome 視窗可能還開著, 關掉後再試一次")
            return
        self.log("已清除 Slack 登入資料, 下次啟動點播機時請用新帳號登入")

    def on_close(self):
        if self.proc:
            if not messagebox.askyesno("關閉控制台", "點播機還在執行, 要停止點播機並關閉控制台嗎?"):
                return
            self.root.configure(cursor="watch")
            self.root.update()
            self.stop(wait=True)
        if self.server:
            self.server.shutdown()
        self.root.destroy()


def main():
    try:   # 高解析度螢幕上字才不會糊
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    try:
        Panel(root)
    except Exception as e:   # 用 pythonw 開時看不到錯誤輸出, 至少跳個訊息
        messagebox.showerror("控制台開不起來", repr(e))
        raise
    root.mainloop()


if __name__ == "__main__":
    main()
