@echo off
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
    python installer\air6-web-ui.py
) else (
    py -3 installer\air6-web-ui.py
)
pause
