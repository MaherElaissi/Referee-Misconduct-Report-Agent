@echo off
rem Opens the dashboard in the browser. Close the window to stop it; the bot is not affected.
title Referee Bot Dashboard
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
    echo The Python environment is missing. See "Development setup" in README.md.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -X utf8 -m referee_report_agent.dashboard
if errorlevel 1 pause
