@echo off
setlocal
title Gamepad Mouse Launcher
cd /d "%~dp0"

rem ============ 1. find a Python that has tkinter ============
set "PY="
for %%P in (py python py3) do (
    call :find "%%P" && goto :found
)
echo [ERROR] No Python with tkinter found.
echo Install Python 3.10+ from https://www.python.org and check "tcl/tk and IDLE".
pause
exit /b 1

:found
echo Using interpreter: %PY%
echo.

rem ============ 2. install dependencies if missing ============
"%PY%" -c "import pygame,pynput" >nul 2>nul || (
    echo Installing dependencies, first run may take a while...
    "%PY%" -m pip install -r requirements.txt
)

rem ============ 3. run (keep console open to show errors) ============
"%PY%" main.py
if errorlevel 1 pause
exit /b

rem ============ helper: check tkinter, set PY on success ============
:find
    "%~1" -c "import tkinter" >nul 2>nul
    if not errorlevel 1 set "PY=%~1" & exit /b 0
exit /b 1