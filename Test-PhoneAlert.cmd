@echo off
rem Sends a test alert to your phone (subscribe to the topic in config.json in the ntfy app first).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run Setup.cmd first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" horde_hunter.py --test-alert
pause
