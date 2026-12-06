@echo off
chcp 65001 >nul
cd /d "%~dp0jukebox"
python viewer.py --countdown
pause
