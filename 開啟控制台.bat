@echo off
chcp 65001 >nul
cd /d "%~dp0jukebox"
where pythonw >nul 2>nul
if errorlevel 1 (
  python panel.py
  pause
) else (
  start "" pythonw panel.py
)
