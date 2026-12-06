"""先用 yt-dlp 把整首音訊下載到 cache/, 再用 mpv 播本機檔案。
直接串流 YouTube 時常在歌曲尾段卡住無聲, 改成播本機檔就不受網路影響。
下一首會在目前這首播放時先下載好 (prefetch)。
"""
import asyncio
import time
from pathlib import Path

CACHE = Path(__file__).parent / "cache"
STALL_GRACE = 45          # 超過歌曲長度多少秒還沒播完, 就當作卡住了
UNKNOWN_LIMIT = 15 * 60   # 不知道歌曲長度時, 最多讓它播多久
DOWNLOAD_TIMEOUT = 180    # 下載一首最多等多久 (秒)


def duration_seconds(text: str):
    """"4:13" / "1:02:03" → 秒數; 看不懂就回傳 None"""
    try:
        parts = [int(p) for p in (text or "").split(":")]
    except ValueError:
        return None
    if not parts or len(parts) > 3:
        return None
    sec = 0
    for p in parts:
        sec = sec * 60 + p
    return sec


class Player:
    def __init__(self, mpv_path: str, ytdlp_path: str, volume: int):
        self.mpv = mpv_path
        self.ytdlp = ytdlp_path
        self.volume = volume
        self.proc = None
        self.skipped = False
        self.downloads = {}   # video_id → 下載中的 Task
        CACHE.mkdir(exist_ok=True)

    # ---------- 下載 ----------
    def _cached(self, video_id):
        files = [p for p in CACHE.glob(f"{video_id}.*") if p.suffix not in (".part", ".ytdl")]
        return files[0] if files else None

    async def _download(self, video_id):
        if (f := self._cached(video_id)):
            return f
        proc = await asyncio.create_subprocess_exec(
            self.ytdlp, "-f", "bestaudio/best", "--no-playlist", "--quiet", "--no-warnings",
            "-o", str(CACHE / "%(id)s.%(ext)s"), f"https://music.youtube.com/watch?v={video_id}",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await asyncio.wait_for(proc.wait(), timeout=DOWNLOAD_TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            return None
        return self._cached(video_id)

    def prefetch(self, video_id):
        """開始在背景下載 (重複呼叫不會重複下載), 回傳那個 Task"""
        task = self.downloads.get(video_id)
        if task is None:
            task = self.downloads[video_id] = asyncio.create_task(self._download(video_id))
        return task

    def forget(self, video_id):
        """播完就刪檔, cache 不會越堆越大 (同一首排了兩次的話, 第二次會重新下載)"""
        self.downloads.pop(video_id, None)
        for p in CACHE.glob(f"{video_id}.*"):
            try:
                p.unlink()
            except OSError:
                pass

    # ---------- 播放 ----------
    async def play(self, video_id: str, duration: str = "") -> str:
        """播到結束才回傳: "done" 播完 / "skipped" 被切歌 / "failed" 放不出來 / "stalled" 卡住被跳過"""
        self.skipped = False
        path = await self.prefetch(video_id)
        if not path:
            self.forget(video_id)
            return "failed"
        # 輸入輸出一定要接到空裝置: 沿用點播機的輸入輸出時, mpv 播完不會自己結束
        self.proc = await asyncio.create_subprocess_exec(
            self.mpv, "--no-video", "--force-window=no", "--no-terminal",
            f"--volume={self.volume}", str(path),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        sec = duration_seconds(duration)
        limit = sec + STALL_GRACE if sec else UNKNOWN_LIMIT
        started = time.monotonic()
        try:
            code = await asyncio.wait_for(self.proc.wait(), timeout=limit)
        except asyncio.TimeoutError:
            self.proc.kill()
            await self.proc.wait()
            self.proc = None
            self.forget(video_id)
            return "stalled"
        self.proc = None
        self.forget(video_id)
        if self.skipped:
            return "skipped"
        if code != 0 and time.monotonic() - started < 5:
            return "failed"
        return "done"

    def skip(self):
        if self.proc and self.proc.returncode is None:
            self.skipped = True
            self.proc.terminate()
