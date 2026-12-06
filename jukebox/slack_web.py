"""操作 Slack 網頁版: 讀頻道或對話串的新訊息、在輸入框送出回覆。只讀 DOM, 不碰 token 或 cookie。

範圍怎麼決定: 從輸入框往外找, 第一個包含訊息列表的外框就是要看的區域。
- 頻道模式: 從頻道主畫面的輸入框往外找
- 對話串模式: 直接用右側的對話串面板, 而且面板裡要有指定的那則訊息, 回覆也會送進對話串
"""
import asyncio
import re
import time

REOPEN_AFTER = 30   # 對話串不見多久後才自動重新打開 (秒)

# Slack 網頁版的 DOM 標記。Slack 改版時通常只要改這裡。
SEL_ITEM = '[data-qa="virtual-list-item"]'
SEL_TEXT = '[data-qa="message-text"]'
SEL_SENDER = '[data-qa="message_sender_name"]'
SEL_INPUT = '[data-qa="message_input"] [contenteditable="true"]:not(.ql-clipboard)'   # 排除隱藏的剪貼簿區塊
SEL_THREAD_PANE = '[data-qa="threads_flexpane"]'

# 在頁面裡跑: 找到範圍, 取出每則訊息的 時間戳 / 寄件者 / 文字; 找不到範圍回傳 null
_READ_JS = """
([selItem, selText, selSender, selInput, selPane, threadTs]) => {
  let root;
  if (threadTs) {
    root = document.querySelector(selPane);                 // 右側對話串面板
    if (!root || !root.querySelector(selInput)) return null;
  } else {
    root = document.querySelector(selInput);                // 頻道主畫面的輸入框, 往外找訊息列表
    while (root && !root.querySelector(selItem)) root = root.parentElement;
  }
  if (!root) return null;
  const out = []; let lastSender = '';
  for (const el of root.querySelectorAll(selItem)) {
    const key = el.getAttribute('data-item-key') || el.id || '';
    if (!/^\\d+\\.\\d+$/.test(key)) { continue; }          // 日期分隔線之類的不是訊息
    const s = el.querySelector(selSender);
    if (s) lastSender = s.innerText.trim();                 // 同一人連發時只有第一則有名字
    const t = el.querySelector(selText);
    let text = '';
    if (t) {
      // Slack 把 emoji 畫成圖片, innerText 會漏掉; 複製一份把 emoji 圖換回文字再取字
      const c = t.cloneNode(true);
      c.querySelectorAll('img').forEach(img => img.replaceWith(img.getAttribute('data-stringify-emoji') || img.alt || ''));
      c.querySelectorAll('br').forEach(br => br.replaceWith('\\n'));
      text = c.textContent;
    }
    out.push({ key, sender: s ? s.innerText.trim() : lastSender, text });
  }
  if (threadTs) {
    // 確認打開的是指定的對話串。回覆很多時, 最上面那則原始訊息會捲出畫面、不在網頁裡,
    // 所以改看每則訊息的內部 id, 格式是「頻道-原始訊息時間戳-thread-list-Thread_這則的時間戳」
    const mine = [...root.querySelectorAll(selItem)].some(el => (el.id || '').includes('-' + threadTs + '-thread-list'))
              || out.some(m => m.key === threadTs);
    if (!mine) return null;
  }
  return out;
}
"""


def _ts(key: str) -> tuple:
    a, b = key.split(".")
    return (int(a), int(b))


def parse_thread_link(link: str):
    """Slack「複製連結」的網址 → (頻道 ID, 訊息時間戳)。例: .../archives/C0CPQ7JK18E/p1764918780123456"""
    m = re.search(r"/archives/([A-Z0-9]+)/p(\d{10})(\d{6})", link or "")
    return (m.group(1), f"{m.group(2)}.{m.group(3)}") if m else (None, None)


class ChromeClosed(Exception):
    """點播機的 Chrome 視窗被關掉了"""


class Stopped(Exception):
    """控制台要求停止"""


class SlackWeb:
    def __init__(self, page, channel_url: str, thread_link: str = "", should_stop=lambda: False):
        self.page = page
        self.should_stop = should_stop
        self.channel_url = channel_url.rstrip("/")
        chan, self.thread_ts = parse_thread_link(thread_link)
        self.thread = bool(self.thread_ts)
        # 試著直接開對話串的網址; Slack 不吃的話就請使用者手動點開
        self.url = f"{self.channel_url}/thread/{chan}-{self.thread_ts}" if self.thread else self.channel_url
        self.last_key = None
        self._missing_since = None
        self._logged_in_once = False
        self._post_lock = asyncio.Lock()

    def check_alive(self):
        """Chrome 被關掉或控制台要求停止時丟例外, 不要卡在無止盡的等待裡"""
        if self.page.is_closed():
            raise ChromeClosed()
        if self.should_stop():
            raise Stopped()

    async def _read(self):
        return await self.page.evaluate(
            _READ_JS, [SEL_ITEM, SEL_TEXT, SEL_SENDER, SEL_INPUT, SEL_THREAD_PANE, self.thread_ts or ""])

    async def open(self, log):
        try:
            await self.page.goto(self.url)
        except Exception:
            self.check_alive()   # Chrome 被關掉造成的就改丟 ChromeClosed
            raise
        await self.wait_ready(log)

    async def wait_ready(self, log):
        """等到訊息和輸入框都出現 (第一次要使用者自己在視窗裡登入)"""
        waited = 0
        while True:
            self.check_alive()
            try:
                if await self._read():
                    self._logged_in_once = True
                    return
            except Exception:
                pass
            if waited == 3 and not self._logged_in_once:
                log("等待 Slack 載入…第一次使用請在跳出的 Chrome 視窗裡登入 Slack。")
            if self.thread and waited == 15:
                log("還沒看到指定的對話串: 請在 Chrome 視窗裡點那則訊息的「回覆」, 把右邊的對話串打開。")
            if self.thread and waited and waited % 20 == 0:   # 每 40 秒自己再試著打開一次
                log("再試一次打開對話串")
                try:
                    await self.page.goto(self.url)
                except Exception:
                    pass
            waited += 1
            await asyncio.sleep(2)

    async def read_visible(self):
        return await self._read() or []

    async def mark_existing_as_read(self):
        msgs = await self.read_visible()
        self.last_key = max((m["key"] for m in msgs), key=_ts, default="0.0")

    async def new_messages(self, log):
        self.check_alive()
        msgs = await self._read()
        if msgs is None:
            # 對話串面板被關掉或頁面跑掉了。先等一下, 免得有人正在這個視窗裡操作就被拉回去
            if self._missing_since is None:
                self._missing_since = time.monotonic()
                log(f"對話串不見了, {REOPEN_AFTER} 秒後自動重新打開 (請不要在點播機的 Chrome 視窗裡操作 Slack)")
            elif time.monotonic() - self._missing_since >= REOPEN_AFTER:
                log("重新打開對話串")
                self._missing_since = None
                await self.open(log)
            return []
        self._missing_since = None
        fresh = sorted((m for m in msgs if _ts(m["key"]) > _ts(self.last_key)), key=lambda m: _ts(m["key"]))
        if fresh:
            self.last_key = fresh[-1]["key"]
        return fresh

    async def post(self, text: str):
        """在輸入框打字送出。多行用 Shift+Enter 換行。"""
        async with self._post_lock:
            scope = f"{SEL_THREAD_PANE} {SEL_INPUT}" if self.thread else SEL_INPUT
            box = self.page.locator(scope).first
            await box.click()
            # Slack 會把同帳號其他裝置還沒送出的草稿同步過來, 有字才清掉, 不然會黏在回覆前面。
            # 輸入框是空的時候不要按全選+刪除: Slack 會把它當成別的操作, 把對話串關掉
            if (await box.inner_text()).strip():
                await self.page.keyboard.press("Control+A")
                await self.page.keyboard.press("Delete")
            lines = text.split("\n")
            for i, line in enumerate(lines):
                if line:
                    await self.page.keyboard.insert_text(line)
                if i < len(lines) - 1:
                    await self.page.keyboard.press("Shift+Enter")
            await self.page.keyboard.press("Enter")
            await asyncio.sleep(0.8)
