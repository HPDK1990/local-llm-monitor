@echo off
REM ============================================================
REM  Local Model Monitor - full self test
REM  1) selftest.py  : every module / every function (fast)
REM  2) livetest.py  : start the real app, watch it survive
REM ============================================================
setlocal
REM %~dp0 = 这个 bat 自己所在的目录 —— 换机器/换目录都不用改脚本
set APP=%~dp0
if "%APP:~-1%"=="\" set APP=%APP:~0,-1%
set PY=%APP%\.venv\Scripts\python.exe

if not exist "%PY%" (
  echo [ERROR] venv not found: %PY%
  echo Run: %APP%\install-first.bat
  pause
  exit /b 1
)

echo.
echo ############################################################
echo #  STEP 1/2  Functional self test
echo ############################################################
"%PY%" "%APP%\src\selftest.py"
set RC1=%ERRORLEVEL%

echo.
echo ############################################################
echo #  STEP 2/2  Crash / survival test (takes ~2 min)
echo ############################################################
"%PY%" "%APP%\src\livetest.py"
set RC2=%ERRORLEVEL%

echo.
echo ############################################################
if %RC1%==0 if %RC2%==0 (
  echo #  RESULT: ALL GREEN
) else (
  echo #  RESULT: FAILED  ^(selftest=%RC1% livetest=%RC2%^)
)
echo ############################################################
echo.
pause
exit /b %RC2%
