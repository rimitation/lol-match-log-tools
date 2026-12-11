@echo off
chcp 65001 >nul
cd /d %~dp0
py -3 -m pip install --upgrade pyinstaller requests
py -3 -m PyInstaller --onefile --name lol-replay-capture replay_capture.py
echo.
echo dist\lol-replay-capture.exe ができました
pause
