@echo off
chcp 65001 >nul
cd /d "%~dp0jukebox"
python jukebox.py %*
pause
