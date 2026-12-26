@echo off
REM  Runs the monitor in the FOREGROUND on purpose: the cmd process stays
REM  alive as the parent, so a non-blocking WScript.Shell.Run cannot
REM  tear down the python child when this bat exits.
REM
REM  Output goes to monitor.console.log -- NOT monitor.log, which is
REM  owned by instance.setup_logging(). Two writers on one file with
REM  independent offsets interleave and garble the text.
setlocal
REM %~dp0 = 这个 bat 自己所在的目录 —— 换机器/换目录都不用改脚本
set APP=%~dp0
if "%APP:~-1%"=="\" set APP=%APP:~0,-1%
set PY=%APP%\.venv\Scripts\python.exe
if not exist "%APP%\logs" mkdir "%APP%\logs"
"%PY%" "%APP%\src\monitor.py" >> "%APP%\logs\monitor.console.log" 2>&1
exit /b 0
