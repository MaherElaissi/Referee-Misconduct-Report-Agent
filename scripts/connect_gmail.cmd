@echo off
rem Signs in to Gmail once, so that the bot can email reports. See docs\gmail-setup.md.
title Connect Gmail
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
    echo The Python environment is missing. See "Development setup" in README.md.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -X utf8 -m referee_report_agent.mailer
pause
