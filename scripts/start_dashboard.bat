@echo off
setlocal
title Local Job Agent - Job Board
cd /d "%~dp0.."

set "PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"

"%PYTHON%" "dashboard\server.py" --open
if errorlevel 1 pause
