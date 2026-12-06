"""純邏輯: 指令解析、搜尋結果相關度、播放佇列。不碰網路與瀏覽器, 方便測試。"""
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

# 「點播 歌名」「點播：歌名」「點播歌名」都算, 「點歌」開頭也可以
_REQUEST = re.compile(r"^點(?:播|歌)[\s:：]*(.+)$", re.S)
_EDITED = re.compile(r"\s*\((已編輯|edited)\)\s*$")
_OWN_REPLY = re.compile(r"^(點播|點歌)?\s*(已加入第 \d+ 首：|現在播放：|找不到「|已切歌：|正在播放：|目前沒有|這首卡住了|這首播不出來|搜尋「)")


def parse_command(text: str):
    """回傳 ("request", 歌名) / ("skip", None) / ("list", None) / None"""
    t = _EDITED.sub("", (text or "").strip()).strip()
    # 點播機自己的回覆: 帶 🎵 (網頁上可能變成 :musical_note:), 或是回覆固定的開頭用語。
    # 就算前面黏到草稿的「點播」也不當成指令
    if "🎵" in t or ":musical_note:" in t or _OWN_REPLY.search(t):
        return None
    if t == "切歌":
        return ("skip", None)
    if t in ("目前清單", "清單"):
        return ("list", None)
    m = _REQUEST.match(t)
    if m:
        q = re.sub(r"\s+", " ", m.group(1)).strip()
        return ("request", q) if q else None
    return None


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[\s\-_.,，、()（）\[\]【】'\"!！?？~～/&＆]+", "", s)


def _covered(query: str, target: str) -> float:
    """query 有多少比例的字, 以連續 2 字以上的片段出現在 target 裡"""
    if not query:
        return 0.0
    min_len = 1 if len(query) <= 2 else 2
    blocks = SequenceMatcher(None, query, target, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= min_len) / len(query)


def relevance(query: str, title: str, artists: str) -> float:
    q, t, a = _norm(query), _norm(title), _norm(artists)
    return max(_covered(q, t + a), _covered(q, a + t))


def _artists(r) -> str:
    return " ".join(x.get("name", "") for x in (r.get("artists") or []))


def pick_best(query: str, results, threshold: float = 0.5):
    """從搜尋結果挑最相關的一首; 都不夠相關就回傳 None (=找不到)"""
    best, best_score = None, -1.0
    for r in results:  # 同分取排前面的 (YouTube Music 自己的排序)
        if not r.get("videoId"):
            continue
        s = relevance(query, r.get("title", ""), _artists(r))
        if s > best_score:
            best, best_score = r, s
    return best if best_score >= threshold else None


@dataclass
class Song:
    title: str
    artist: str
    duration: str
    video_id: str
    requester: str = ""

    @classmethod
    def from_result(cls, r, requester=""):
        artist = ", ".join(x.get("name", "") for x in (r.get("artists") or []))
        return cls(r.get("title", ""), artist, r.get("duration") or "", r["videoId"], requester)

    def label(self) -> str:
        s = f"{self.title} - {self.artist}" if self.artist else self.title
        return f"{s}（{self.duration}）" if self.duration else s


@dataclass
class SongQueue:
    items: list = field(default_factory=list)

    def add(self, song: Song) -> int:
        """加到最後, 回傳排在第幾首 (1 = 下一首)"""
        self.items.append(song)
        return len(self.items)

    def pop(self):
        return self.items.pop(0) if self.items else None
