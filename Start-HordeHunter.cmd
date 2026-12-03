@echo off
rem Double-click to start hunting for a Horde slot on the WoW Forever PvP ruleset.
rem Extra arguments are passed through, e.g.  Start-HordeHunter.cmd --until 09:00
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run Setup.cmd first.
    pause
    exit /b 1
)
title Horde Hunter  (stop: Ctrl+Shift+Q or mouse to top-left corner)
".venv\Scripts\python.exe" -u horde_hunter.py %*
echo.
echo Horde Hunter has stopped. Logs are in "%~dp0logs".
pause
