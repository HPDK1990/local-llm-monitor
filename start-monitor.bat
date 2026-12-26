@echo off
REM ============================================================
REM  Local Model Monitor - launcher (ASCII only)
REM  Uses PowerShell Start-Process so the child is fully detached
REM  from the parent console (a `start`+redirect keeps the pipe open).
REM
REM  If an instance is already running, monitor.py wakes it and
REM  exits by itself -- so double-clicking always brings the panel
REM  up instead of silently doing nothing.
REM ============================================================
REM  The launcher redirects stdout/stderr to monitor.console.log ONLY.
REM  monitor.log is owned by instance.setup_logging() -- if both wrote to
REM  the same file, the two independent file offsets would interleave and
REM  garble the text (observed: "监控程序已在运行... mutex").
setlocal
REM %~dp0 = 这个 bat 自己所在的目录 —— 换机器/换目录都不用改脚本
set APP=%~dp0
if "%APP:~-1%"=="\" set APP=%APP:~0,-1%
set PY=%APP%\.venv\Scripts\python.exe
set LOG=%APP%\logs\monitor.console.log

if not exist "%APP%\logs" mkdir "%APP%\logs"

if not exist "%PY%" (
  echo [ERROR] venv not found: %PY%
  echo Run: %APP%\install-first.bat
  pause
  exit /b 1
)

powershell.exe -NoProfile -Command "Start-Process -FilePath '%PY%' -ArgumentList '%APP%\src\monitor.py' -WorkingDirectory '%APP%' -WindowStyle Hidden -RedirectStandardOutput '%LOG%' -RedirectStandardError '%LOG%.err'"
exit /b 0
