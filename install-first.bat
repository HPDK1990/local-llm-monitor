@echo off
REM ============================================================
REM  First-time install: venv + deps + icon (China PyPI mirror)
REM ============================================================
setlocal
REM %~dp0 = 这个 bat 自己所在的目录 —— 换机器/换目录都不用改脚本
set APP=%~dp0
if "%APP:~-1%"=="\" set APP=%APP:~0,-1%
cd /d "%APP%"

where uv >NUL 2>&1
if errorlevel 1 (
  echo [ERROR] uv not found. Install from https://docs.astral.sh/uv/
  pause
  exit /b 1
)

echo [1/4] Creating venv (Python 3.12)...
if not exist ".venv\Scripts\python.exe" uv venv --python 3.12 .venv || goto :err

echo [2/4] Installing deps...
set UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
uv pip install --python ".venv\Scripts\python.exe" pystray pillow psutil requests || goto :err

echo [3/4] Generating icon...
".venv\Scripts\python.exe" src\make_icon.py || goto :err

echo [4/4] Self-check...
".venv\Scripts\python.exe" src\monitor.py --cli || goto :err

echo Done. Run start-monitor.bat
pause
exit /b 0

:err
echo [ERROR] Install failed - see the error above.
pause
exit /b 1
