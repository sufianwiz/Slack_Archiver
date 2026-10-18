@echo off
rem Double-click this file to open Slack Archiver.
rem The first time, it sets up a private Python environment in the ".venv" folder (needs internet, about a minute).
setlocal
cd /d "%~dp0"
title Slack Archiver

set "VENV_PY=.venv\Scripts\python.exe"
set "VENV_PYW=.venv\Scripts\pythonw.exe"

if exist "%VENV_PY%" goto check_packages

echo Setting up Slack Archiver for the first time...
set "SYS_PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "SYS_PY=py -3"
if not defined SYS_PY (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "SYS_PY=python"
)
if not defined SYS_PY (
    echo.
    echo  Python 3.9 or newer was not found on this computer.
    echo.
    echo  1. Download it from https://www.python.org/downloads/
    echo  2. When installing, tick "Add python.exe to PATH" on the first screen.
    echo  3. Then double-click this file again.
    echo.
    start "" "https://www.python.org/downloads/"
    pause
    exit /b 1
)

%SYS_PY% -m venv .venv
if errorlevel 1 (
    echo.
    echo  Could not create the Python environment. See README.md, "Troubleshooting".
    pause
    exit /b 1
)

:check_packages
"%VENV_PY%" -c "import slack_sdk, PIL, certifi, tkinter" >nul 2>&1
if not errorlevel 1 goto launch

echo Installing the packages Slack Archiver needs (one time only)...
"%VENV_PY%" -m pip install --disable-pip-version-check -q --upgrade pip
"%VENV_PY%" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo.
    echo  Installing packages failed. Check your internet connection and try again.
    echo  If it keeps failing, delete the ".venv" folder next to this file and try again.
    pause
    exit /b 1
)
"%VENV_PY%" -c "import tkinter" >nul 2>&1
if errorlevel 1 (
    echo.
    echo  Your Python was installed without Tk ^(needed for the window^).
    echo  Re-run the python.org installer, choose "Modify", and tick "tcl/tk and IDLE".
    pause
    exit /b 1
)

:launch
start "" "%VENV_PYW%" slack_archiver_gui.py
exit /b 0
