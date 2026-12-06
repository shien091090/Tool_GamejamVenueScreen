# Game Jam 現場畫面

Game Jam 現場用的兩樣工具:

- **倒數計時畫面**: 投影用, 倒數到下一個時間點 (開始、交件、展示…), 下方會顯示點播機正在播的歌
- **Slack 點播機**: 大家在 Slack 輸入「點播 歌名」, 這台電腦就從 YouTube Music 找歌來播

```
啟動點播機.bat       點播機本體 (讀 Slack、放歌)
開啟倒數計時.bat     倒數計時畫面 (投影用)
開啟點播畫面.bat     單獨的點播清單畫面 (投影用, 可選)
切換Slack帳號.bat    清掉記住的 Slack 帳號, 換人登入
jukebox/             點播機程式與設定檔
countdown/           倒數計時網頁
```

## 一、安裝 (每台電腦一次)

1. 安裝 [Python 3](https://www.python.org/) 和 Google Chrome
2. 安裝 [mpv](https://mpv.io/) 播放器
3. 安裝 Python 套件:

   ```powershell
   pip install playwright ytmusicapi yt-dlp
   ```

4. 雙擊 `啟動點播機.bat` 一次, 它會建立 `jukebox\config.json` 後結束, 接著照下一節填好設定

## 二、設定檔 `jukebox\config.json`

每次辦活動通常只要改 `channel_url` 和 `thread_link`。這個檔案不進 git, 範本是 `jukebox\config.example.json`。

| 欄位 | 說明 |
|---|---|
| `channel_url` | 要監看的頻道網址。用瀏覽器打開 Slack 網頁版 (`https://app.slack.com`), 進到頻道, 複製網址列 (像 `https://app.slack.com/client/T.../C...`) |
| `thread_link` | 只監看某個對話串時填 (推薦, 回覆不會洗版頻道): 在那則訊息上按「⋯」→「複製連結」貼上。留空就是監看整個頻道 |
| `poll_seconds` | 幾秒讀一次新訊息 |
| `volume` | 音量 0–100 |
| `announce_next_song` | 一首播完換下一首時, 要不要在 Slack 發「現在播放」 |
| `viewer_port` | 點播畫面與倒數計時用的網址埠號, 預設 `8770`, 被別的程式佔用時才要改 |
| `mpv_path` / `ytdlp_path` | 播放器與下載工具的位置。`yt-dlp` 有在 PATH 裡就填 `yt-dlp` |

## 三、活動當天

1. 雙擊 `啟動點播機.bat`。第一次會跳出 Chrome 視窗, 在裡面登入 Slack (之後會記住, 見下一節)
2. 雙擊 `開啟倒數計時.bat`, 瀏覽器會打開倒數畫面, 按 `F` 全螢幕。滑鼠移到畫面上會出現設定按鈕, 可以設定要倒數的時間點 (設定存在這台電腦的瀏覽器裡)
3. 在 Slack 輸入指令:

| 指令 | 作用 |
|---|---|
| `點播 歌名` | 找最符合的歌, 沒在播就馬上播, 有在播就排到後面。可以加歌手: `點播 周杰倫 晴天` |
| `切歌` | 跳過目前這首 |
| `目前清單` 或 `清單` | 列出正在播放和排隊中的歌 |

注意:

- 點播機開的那個 Chrome 視窗要一直開著, **不要縮到最小**, 也不要在裡面切到別的頻道或打字。被其他視窗蓋住沒關係
- 如果 Chrome 視窗沒有自動打開對話串, 自己點那則訊息的「回覆」打開就好
- 只會處理啟動之後的新訊息, 啟動前的舊訊息不會被當成點播
- 開倒數計時時跳出的黑色視窗不能關, 關了倒數畫面就讀不到正在播的歌 (倒數本身照常)
- 關閉點播機: 在它的黑色視窗按 `Ctrl+C`

## 四、Slack 登入與換人使用

點播機是**用登入者本人的 Slack 帳號**讀訊息和回覆 (回覆開頭都是 🎵)。

- 登入資料存在 `jukebox\chrome-profile` 資料夾, 跟平常用的 Chrome 分開。只要這個資料夾在, 下次啟動就不用再登入
- **這個資料夾等於 Slack 登入憑證**, 已排除在 git 之外, 不要複製或分享給別人

換人使用:

1. 關掉點播機和它的 Chrome 視窗
2. 雙擊 `切換Slack帳號.bat`, 清掉舊的登入資料
3. 雙擊 `啟動點播機.bat`, 在跳出的 Chrome 視窗用新帳號登入

登不進去或讀不到訊息時:

| 狀況 | 處理 |
|---|---|
| 登入後看不到頻道 | 新帳號不在那個 workspace 或頻道裡, 請人邀請加入 |
| 一直停在「等待 Slack 載入」 | 確認 `channel_url`、`thread_link` 是新帳號看得到的; 對話串要自己點「回覆」打開 |
| 公司要求 SSO 或兩步驟驗證 | 在跳出的 Chrome 視窗裡照正常流程登入即可 |
| 啟動就報錯找不到 Chrome | 這台電腦要裝 Google Chrome |
| 找得到歌但播不出來 | 檢查 `mpv_path`、`ytdlp_path` 是否正確; `yt-dlp` 太舊也會失敗, 跑 `pip install -U yt-dlp` 更新 |
| 清不掉登入資料 | 點播機或它的 Chrome 視窗還開著, 全部關掉再跑 `切換Slack帳號.bat` |

## 五、Slack 改版後壞掉時

讀訊息和打字用的網頁標記都在 `jukebox\slack_web.py` 最上面幾行。先跑以下指令檢查讀不讀得到訊息:

```powershell
啟動點播機.bat --probe
```

## 開發

```powershell
cd jukebox
python -m pytest tests
```
