@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "INSTALL_REQUIRED="
if not exist ".venv\Scripts\python.exe" set "INSTALL_REQUIRED=1"
if not exist ".venv\pyvenv.cfg" set "INSTALL_REQUIRED=1"
findstr /x /c:"fall-monitor-v4-gpu" ".installed" >nul 2>&1
if errorlevel 1 set "INSTALL_REQUIRED=1"
findstr /i /c:"include-system-site-packages = true" ".venv\pyvenv.cfg" >nul 2>&1
if not errorlevel 1 set "INSTALL_REQUIRED=1"
if defined INSTALL_REQUIRED (
    call install.bat
    if errorlevel 1 exit /b 1
)
set "FALL_OPEN_BROWSER=1"
set "PYTHONUNBUFFERED=1"
echo Fall Monitor - http://127.0.0.1:5002
echo Dung phien tren web truoc, roi nhan Ctrl+C de tat server an toan.
".venv\Scripts\python.exe" app.py
if errorlevel 1 pause
