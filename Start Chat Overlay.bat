@echo off
cd /d "%~dp0"
title YouTube Chat Overlay

set "PY="
for %%P in (python.exe) do if not "%%~$PATH:P"=="" set "PY=python"
if defined PY (python -c "import sys" >nul 2>nul || set "PY=")
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"

if not defined PY (
  echo Python isn't installed. Installing it now, this takes a minute...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
  ) else (
    echo.
    echo Couldn't install Python automatically.
    echo Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^), then run this again.
    pause
    exit /b
  )
)

if not exist "lib\PySide6" (
  echo First run: installing libraries, this takes a few minutes...
  "%PY%" -m pip install --target lib -r requirements.txt
)
rem update check + relaunch must stay on ONE line: this file may be replaced by the update
"%PY%" updater.py & if errorlevel 3 (start "YouTube Chat Overlay" cmd /c ""%~f0" %*" & exit)
set OVERLAY_LAUNCHER=1
"%PY%" chat_overlay.py --no-update %* & if errorlevel 3 (start "YouTube Chat Overlay" cmd /c ""%~f0" %*" & exit)
pause
