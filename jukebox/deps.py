"""檢查並安裝點播機需要的外部程式與 Python 套件。

- mpv: 播放器, 用 winget 安裝 (shinchiro.mpv)
- yt-dlp: 下載工具, 用 pip 安裝
- playwright、ytmusicapi: Python 套件, 用 pip 安裝
- Google Chrome: 只檢查, 不自動安裝
"""
import glob
import importlib.util
import os
import shutil
import site
import subprocess
import sys
import sysconfig
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LOCAL = Path(os.environ.get("LOCALAPPDATA", ""))
PF = [Path(os.environ.get(k, "")) for k in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(k)]
WINGET_LINKS = LOCAL / "Microsoft" / "WinGet" / "Links"
MPV_WINGET_ID = "shinchiro.mpv"
PIP_PACKAGES = ["yt-dlp", "playwright", "ytmusicapi"]
PY_MODULES = {"playwright": "playwright", "ytmusicapi": "ytmusicapi"}   # 套件名 → import 名


def _exists(p) -> str:
    """p 是完整路徑且存在, 或是 PATH 上找得到的指令 → 回傳完整路徑; 否則空字串"""
    if not p:
        return ""
    if Path(p).is_file():
        return str(Path(p))
    return shutil.which(p) or ""


def _first(cands) -> str:
    for c in cands:
        if (found := _exists(c)):
            return found
    return ""


def python_scripts_dirs():
    dirs = [sysconfig.get_path("scripts")]
    try:
        dirs.append(sysconfig.get_path("scripts", f"{os.name}_user"))
    except KeyError:
        pass
    return [Path(d) for d in dirs if d]


def find_mpv(configured: str = "") -> str:
    cands = [configured, "mpv", str(WINGET_LINKS / "mpv.exe"), str(Path.home() / "scoop" / "shims" / "mpv.exe")]
    for pf in PF:
        cands += [str(pf / "MPV Player" / "mpv.exe"), str(pf / "mpv" / "mpv.exe")]
    cands += glob.glob(str(LOCAL / "Microsoft" / "WinGet" / "Packages" / f"{MPV_WINGET_ID}*" / "**" / "mpv.exe"), recursive=True)
    return _first(cands)


def find_ytdlp(configured: str = "") -> str:
    cands = [configured, "yt-dlp"] + [str(d / "yt-dlp.exe") for d in python_scripts_dirs()] + [str(WINGET_LINKS / "yt-dlp.exe")]
    return _first(cands)


def find_chrome() -> str:
    cands = [str(pf / "Google" / "Chrome" / "Application" / "chrome.exe") for pf in PF]
    cands.append(str(LOCAL / "Google" / "Chrome" / "Application" / "chrome.exe"))
    return _first(cands)


def missing_modules():
    # pip 裝到使用者目錄時, 若那個目錄在程式啟動後才建立, 就不在搜尋路徑裡, 剛裝好的套件會找不到
    user_site = site.getusersitepackages()
    if os.path.isdir(user_site) and user_site not in sys.path:
        sys.path.append(user_site)
    return [pkg for pkg, mod in PY_MODULES.items() if importlib.util.find_spec(mod) is None]


def check(cfg: dict) -> dict:
    """回傳 {"mpv": 路徑或"", "ytdlp": 路徑或"", "modules": [缺的套件], "chrome": 路徑或""}"""
    return {
        "mpv": find_mpv(cfg.get("mpv_path", "")),
        "ytdlp": find_ytdlp(cfg.get("ytdlp_path", "")),
        "modules": missing_modules(),
        "chrome": find_chrome(),
    }


def has_winget() -> bool:
    return bool(shutil.which("winget"))


def install_commands(result: dict):
    """依檢查結果列出要跑的安裝指令: [(說明, [指令...])]"""
    cmds = []
    pip_pkgs = [p for p in PIP_PACKAGES if (p == "yt-dlp" and not result["ytdlp"]) or p in result["modules"]]
    if pip_pkgs:
        cmds.append((f"用 pip 安裝 {', '.join(pip_pkgs)}",
                     [console_python(), "-m", "pip", "install", "--upgrade", *pip_pkgs]))
    if not result["mpv"]:
        cmds.append(("用 winget 安裝 mpv",
                     ["winget", "install", "--id", MPV_WINGET_ID, "--exact", "--silent",
                      "--accept-package-agreements", "--accept-source-agreements"]))
    return cmds


def console_python() -> str:
    """控制台用 pythonw 開時, 子程序要改用同一份 Python 的 python.exe 才讀得到輸出"""
    exe = Path(sys.executable)
    console = exe.with_name("python.exe")
    return str(console if console.exists() else exe)


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "cp950"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def run(cmd, log) -> bool:
    """跑一個安裝指令, 輸出逐行交給 log; 成功回傳 True"""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                creationflags=NO_WINDOW, env=env)
    except OSError as e:
        log(f"執行失敗: {e}")
        return False
    for raw in proc.stdout:
        for line in _decode(raw).replace("\r", "\n").split("\n"):
            line = line.strip()
            # winget 的進度條和轉圈圈字元不印
            if line and not any(ch in line for ch in "█▒") and line not in ("-", "\\", "|", "/"):
                log(line)
    return proc.wait() == 0
