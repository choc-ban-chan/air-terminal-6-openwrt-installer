@echo off
setlocal
cd /d "%~dp0" || exit /b 1
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 (
    py -3 installer\air6-web-ui.py
    goto done
)
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 (
    python installer\air6-web-ui.py
    goto done
)
echo Install Python 3.9 or later. Check PATH and Windows app execution aliases.
:done
pause
