@echo off
chcp 65001 >nul
cd /d "%~dp0jukebox"
echo 這會清掉點播機記住的 Slack 登入資料, 下次啟動點播機時要重新登入.
echo 請先關掉點播機 (黑色視窗按 Ctrl+C) 和它開的 Chrome 視窗.
echo.
choice /M "確定要清掉嗎"
if errorlevel 2 exit /b
if not exist chrome-profile (
  echo 目前沒有記住任何帳號, 直接啟動點播機登入就好.
  pause
  exit /b
)
rmdir /s /q chrome-profile
if exist chrome-profile (
  echo 清不掉: 點播機或它的 Chrome 視窗可能還開著, 關掉後再試一次.
) else (
  echo 已清除. 雙擊「啟動點播機.bat」, 在跳出的 Chrome 視窗用新帳號登入.
)
pause
