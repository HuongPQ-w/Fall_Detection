@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
python --version
if errorlevel 1 (
    echo Hay cai Python 3.10+ va chon Add Python to PATH.
    pause
    exit /b 1
)
if exist ".installed" del ".installed"
python -m venv .venv
if errorlevel 1 exit /b 1
echo Cai thu vien CUDA trong moi truong rieng cua Fall Monitor. Can GPU NVIDIA.
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Cai dat that bai. Kiem tra mang va Python, sau do chay lai.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pip check
if errorlevel 1 (
    echo Thu vien bi xung dot. Kiem tra thong bao ben tren.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -c "import torch; raise SystemExit(0 if torch.cuda.is_available() else 1)"
if errorlevel 1 (
    echo Khong nhan GPU NVIDIA/CUDA. Kiem tra driver NVIDIA. Ung dung khong chay CPU.
    pause
    exit /b 1
)
echo fall-monitor-v4-gpu> .installed
echo Cai dat hoan tat. Chay run.bat de mo ung dung.
