@echo off
setlocal
cd /d "%~dp0"
echo Starting AeroAtlas API on port 4534 ...
python main.py
echo.
echo Service stopped.
pause
