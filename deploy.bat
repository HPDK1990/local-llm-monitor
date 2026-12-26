@echo off
REM ============================================================
REM  One-click deploy: shortcuts + Startup autostart + self-check
REM  (run install-first.bat FIRST - it creates the venv + deps)
REM ============================================================
setlocal
REM %~dp0 = 这个 bat 自己所在的目录 —— 换机器/换目录都不用改脚本
set APP=%~dp0
if "%APP:~-1%"=="\" set APP=%APP:~0,-1%
cd /d "%APP%"

if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] venv missing. Run install-first.bat first.
  pause
  exit /b 1
)

echo [1/3] Creating desktop shortcuts...
".venv\Scripts\python.exe" src\make_shortcuts.py || goto :err

echo [2/3] Registering Startup autostart (hidden, no console)...
set VBS=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\LocalModelMonitor.vbs
copy /y "start-monitor-hidden.vbs" "%VBS%" > NUL
if errorlevel 1 (
  echo   [ERROR] cannot write to Startup folder
  goto :err
)
REM VBS 自己不知道程序在哪 —— 把程序根目录写给它旁边的 app_root.txt
echo %APP%> "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\app_root.txt"
echo   created: %VBS%

echo [3/3] Self-check...
".venv\Scripts\python.exe" src\monitor.py --cli || goto :err

echo.
echo Done.
echo   Desktop shortcuts:
echo     本地模型监控.lnk       ^- full panel + floating widget
echo     本地模型悬浮窗.lnk     ^- floating only, full size 140x112
echo     本地模型精简浮窗.lnk   ^- floating only, compact 68x118
echo   Autostart: Startup\LocalModelMonitor.vbs
pause
exit /b 0

:err
echo [ERROR] Deploy failed - see the error above.
pause
exit /b 1
