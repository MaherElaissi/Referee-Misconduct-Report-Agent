@echo off
rem Starts the Telegram bot. Double-click it, or use the desktop shortcut; close the window to stop the bot.
title Referee Report Bot
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
    echo The Python environment is missing. See "Development setup" in README.md.
    pause
    exit /b 1
)

echo Starting the bot. Keep this window open; press Ctrl+C or close it to stop.
echo.
".venv\Scripts\python.exe" -X utf8 -m referee_report_agent
set "code=%errorlevel%"

echo.
echo The bot has stopped.
pause
exit /b %code%
