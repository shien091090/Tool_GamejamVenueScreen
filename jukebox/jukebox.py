"""Slack 點播機: 讀 Slack 網頁版頻道 →「點播 歌名」搜 YouTube Music → 用 mpv 播放並排隊。

用法:
  python jukebox.py          正常執行
  python jukebox.py --probe  只檢查能不能讀到頻道訊息, 不回覆、不播歌
"""
import asyncio
import json
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path

from playwright.async_api import async_playwright
from ytmusicapi import YTMusic

from core import Song, SongQueue, parse_command, pick_best
from player import STALL_GRACE, UNKNOWN_LIMIT, Player, duration_seconds
from slack_web import ChromeClosed, SlackWeb, Stopped

HERE = Path(__file__).parent
PROFILE = HERE / "chrome-profile"   # 專用的 Chrome 設定檔, 登入狀態存在這裡
STATE = HERE / "state.json"         # 排隊清單存檔, 重啟後接著播
STATE_MAX_AGE = 30 * 60             # 存檔超過這麼久 (秒) 就不接續, 免得補處理一大堆舊留言
STOP = HERE / "stop.flag"           # 控制台要求停止的訊號檔
PROBE_TIMEOUT = 5 * 60              # 連線檢查最多等幾秒 (含第一次登入的時間)


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def mpv_running() -> bool:
    """有沒有 mpv 在播 (例如重啟前上一個點播機留下、還在播的那首)"""
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq mpv.exe"], capture_output=True, text=True).stdout
    return "mpv.exe" in out.lower()


class Jukebox:
    def __init__(self, cfg, slack: SlackWeb):
        self.cfg = cfg
        self.slack = slack
        self.yt = YTMusic(language="zh_TW", location="TW")
        self.player = Player(cfg["mpv_path"], cfg["ytdlp_path"], cfg.get("volume", 70))
        self.queue = SongQueue()
        self.current = None
        self.current_started = None   # 目前這首開始播的時間 (存檔用, 重啟後判斷有沒有卡住)
        self.wake = asyncio.Event()
        self.announced = set()   # 已經回覆過「現在播放」的歌, 不重複講

    # ---------- 存檔 / 接續 ----------
    def save_state(self):
        data = {
            "saved_at": time.time(),
            "last_key": self.slack.last_key,
            "current": asdict(self.current) if self.current else None,
            "current_started": self.current_started,
            "queue": [asdict(s) for s in self.queue.items],
        }
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(STATE)

    def load_state(self) -> bool:
        """讀存檔接續排隊清單與已讀位置; 沒有存檔或太舊就回傳 False"""
        try:
            data = json.loads(STATE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if time.time() - data.get("saved_at", 0) > STATE_MAX_AGE:
            return False
        self.slack.last_key = data["last_key"]
        self.queue.items = [Song(**s) for s in data.get("queue", [])]
        if data.get("current") and mpv_running():   # 上一首還在播: 先把它當作正在播放
            self.current = Song(**data["current"])
            self.current_started = data.get("current_started")
        log(f"接續上次的清單: 排隊 {len(self.queue.items)} 首" + (f", 正在播 {self.current.label()}" if self.current else ""))
        return True

    # ---------- 找歌 ----------
    def _search(self, query):
        for kind in ("songs", "videos"):   # 先找正式歌曲, 找不到再找影片
            best = pick_best(query, self.yt.search(query, filter=kind, limit=10))
            if best:
                return best
        return None

    # ---------- 指令 ----------
    async def handle(self, msg):
        cmd = parse_command(msg["text"])
        if not cmd:
            return
        kind, arg = cmd
        who = msg.get("sender") or ""
        log(f"{who}: {msg['text'].strip()}")
        if kind == "request":
            await self.request(arg, who)
        elif kind == "skip":
            await self.skip()
        elif kind == "list":
            await self.show_list()

    async def request(self, query, who):
        try:
            r = await asyncio.to_thread(self._search, query)
        except Exception as e:
            log(f"搜尋失敗: {e}")
            await self.slack.post(f"🎵 搜尋「{query}」時出錯了，請稍後再試")
            return
        if not r:
            await self.slack.post(f"🎵 找不到「{query}」")
            return
        song = Song.from_result(r, who)
        idle = self.current is None and not self.queue.items
        pos = self.queue.add(song)
        self.save_state()
        if pos == 1:   # 馬上要播或下一首就是它: 先開始下載
            self.player.prefetch(song.video_id)
        if idle:
            self.announced.add(id(song))
        self.wake.set()
        await asyncio.sleep(0)   # 讓播放迴圈先把歌拿走, 排隊序號才會對
        if idle:
            await self.slack.post(f"🎵 現在播放：{song.label()}")
        else:
            await self.slack.post(f"🎵 已加入第 {pos} 首：{song.label()}")

    async def skip(self):
        if not self.current:
            await self.slack.post("🎵 目前沒有在播歌")
            return
        cur = self.current
        nxt = self.queue.items[0] if self.queue.items else None
        if nxt:
            self.announced.add(id(nxt))
        if self.player.proc:
            self.player.skip()
        else:   # 重啟前留下來、還在播的那首, 不是這個程式開的
            subprocess.run(["taskkill", "/IM", "mpv.exe", "/F"], capture_output=True)
        tail = f"\n下一首：{nxt.label()}" if nxt else "\n清單空了，輸入「點播 歌名」來點歌"
        await self.slack.post(f"🎵 已切歌：{cur.label()}{tail}")

    async def show_list(self):
        def by(s):
            return f"（點播：{s.requester}）" if s.requester else ""
        if not self.current and not self.queue.items:
            await self.slack.post("🎵 目前沒有歌，輸入「點播 歌名」來點歌")
            return
        lines = []
        if self.current:
            lines.append(f"🎵 正在播放：{self.current.label()}{by(self.current)}")
        if self.queue.items:
            lines.append("接下來：")
            lines += [f"{i}. {s.label()}{by(s)}" for i, s in enumerate(self.queue.items, 1)]
        else:
            lines.append("後面還沒有歌")
        await self.slack.post("\n".join(lines))

    # ---------- 播放迴圈 ----------
    async def player_loop(self):
        # 重啟前那首還在播的話, 等它播完再接下一首; 超過「開始時間 + 歌曲長度 + 寬限」就當作卡住, 直接關掉
        if mpv_running():
            sec = duration_seconds(self.current.duration) if self.current else None
            started = self.current_started or time.time()
            deadline = started + (sec + STALL_GRACE if sec else UNKNOWN_LIMIT)
            while mpv_running() and time.time() < deadline:
                await asyncio.sleep(2)
            if mpv_running():
                log("重啟前留下的那首卡住了, 關掉它接下一首")
                subprocess.run(["taskkill", "/IM", "mpv.exe", "/F"], capture_output=True)
        if self.current and not self.player.proc:
            self.current = None
        if self.queue.items:
            self.player.prefetch(self.queue.items[0].video_id)
            self.wake.set()
        while True:
            await self.wake.wait()
            self.wake.clear()
            while (song := self.queue.pop()):
                self.current = song
                self.current_started = time.time()
                self.save_state()
                if id(song) not in self.announced and self.cfg.get("announce_next_song"):
                    await self.slack.post(f"🎵 現在播放：{song.label()}")
                self.announced.discard(id(song))
                log(f"▶ {song.label()}")
                if self.queue.items:   # 這首在播的時候, 先把下一首下載好
                    self.player.prefetch(self.queue.items[0].video_id)
                result = await self.player.play(song.video_id, song.duration)
                self.current = None
                self.save_state()
                if result == "stalled":
                    log(f"卡住了, 跳過: {song.label()}")
                    await self.slack.post(f"🎵 這首卡住了，直接跳下一首：{song.label()}")
                elif result == "failed":
                    log(f"播放失敗: {song.label()}")
                    await self.slack.post(f"🎵 這首播不出來，跳過：{song.label()}")


async def main():
    sys.stdout.reconfigure(encoding="utf-8")
    probe = "--probe" in sys.argv
    STOP.unlink(missing_ok=True)   # 上次沒清掉的停止訊號不算數
    cfg_path = HERE / "config.json"
    if not cfg_path.exists():   # 第一次使用: 從範本複製一份, 請使用者填好再啟動
        cfg_path.write_text((HERE / "config.example.json").read_text(encoding="utf-8"), encoding="utf-8")
        log(f"已建立設定檔 {cfg_path}, 請填好 channel_url 與 thread_link 後再啟動一次")
        return
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    url = cfg["channel_url"]
    if "貼上" in url:
        log("請先在 config.json 填入 channel_url (Slack 網頁版的頻道或對話串網址)")
        return

    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=False, no_viewport=True,
            ignore_default_args=["--no-sandbox"],   # 保留 Chrome 的沙箱防護
            # 視窗被蓋住時 Chrome 預設會暫停畫面更新, 會漏讀訊息
            args=["--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                  "--disable-backgrounding-occluded-windows"],
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        slack = SlackWeb(page, url, cfg.get("thread_link", ""), should_stop=STOP.exists)
        log("監看對話串" if slack.thread else "監看整個頻道")
        box = None
        try:
            if probe:
                await asyncio.wait_for(slack.open(log), PROBE_TIMEOUT)
                msgs = await slack.read_visible()
                log(f"讀到 {len(msgs)} 則訊息, 其中有文字的 {sum(1 for m in msgs if m['text'].strip())} 則")
                for m in msgs[-3:]:
                    log(f"  {m['key']} | {m['sender'] or '(沒抓到名字)'} | {m['text'].strip()[:40]}")
                log("檢查完成, 10 秒後關閉")
                await asyncio.sleep(10)
                return

            await slack.open(log)
            box = Jukebox(cfg, slack)
            if not box.load_state():
                await slack.mark_existing_as_read()
            box.save_state()
            asyncio.create_task(box.player_loop())
            log("點播機啟動！在頻道輸入「點播/點歌 歌名」「切歌」「目前清單」。")
            while True:
                try:
                    fresh = await slack.new_messages(log)
                    for m in fresh:
                        await box.handle(m)
                    if fresh:
                        box.save_state()
                except (ChromeClosed, Stopped):
                    raise
                except Exception as e:
                    log(f"讀訊息時出錯 (會自動重試): {e}")
                await asyncio.sleep(cfg.get("poll_seconds", 3))
        except ChromeClosed:
            log("Chrome 視窗被關掉了, " + ("連線檢查中止" if probe else "點播機結束。要繼續點歌請重新啟動"))
        except Stopped:
            log("收到停止指令, " + ("連線檢查中止" if probe else "關閉點播機"))
        except asyncio.TimeoutError:
            log(f"檢查逾時: {PROBE_TIMEOUT // 60} 分鐘內還沒讀到訊息。請確認已登入 Slack, 且頻道網址、對話串連結正確")
        finally:
            if box:
                box.player.skip()
            STOP.unlink(missing_ok=True)
            try:
                await ctx.close()
            except Exception:
                pass   # 使用者自己關掉 Chrome 時, 這裡可能已經關了


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
