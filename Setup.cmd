@echo off
rem One-time setup: creates a Python environment, installs the packages and makes config.json.
cd /d "%~dp0"
title Horde Hunter setup
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
if not exist ".venv\Scripts\python.exe" (
    echo Creating the Python environment...
    %PY% -m venv .venv || goto :fail
)
echo Installing packages...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :fail
echo.
".venv\Scripts\python.exe" horde_hunter.py --setup || goto :fail
echo.
echo Setup done. Next:
echo   1. Optional: in the ntfy phone app, subscribe to the alert topic above (or scan phone-alerts-qr.png),
echo      then double-click Test-PhoneAlert.cmd.
echo   2. Double-click Start-HordeHunter.cmd.
pause
exit /b 0

:fail
echo.
echo Setup failed. Install Python 3.10 or newer from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH" in the installer), then run Setup.cmd again.
pause
exit /b 1
