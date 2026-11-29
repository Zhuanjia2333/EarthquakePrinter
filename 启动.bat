@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

rem ---------------------------------------------------------------
rem 1) already running? just open the console, do not start a second one
rem ---------------------------------------------------------------
for %%p in (8848 8849 8850) do (
  curl -s -o nul --max-time 1 http://127.0.0.1:%%p/api/state
  if not errorlevel 1 (
    echo Service is already running, opening http://127.0.0.1:%%p/
    start "" http://127.0.0.1:%%p/
    exit /b 0
  )
)

rem ---------------------------------------------------------------
rem 2) locate pythonw.exe (prefer the bundled runtime over WindowsApps stub)
rem ---------------------------------------------------------------
set "PYW="
for /d %%d in ("%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\*\python") do (
  if exist "%%d\pythonw.exe" if not defined PYW set "PYW=%%d\pythonw.exe"
)
if not defined PYW (
  for /f "delims=" %%i in ('where pythonw 2^>nul') do if not defined PYW set "PYW=%%i"
)
if not defined PYW (
  for /f "delims=" %%i in ('where python 2^>nul') do (
    if not defined PYW if exist "%%~dpipythonw.exe" set "PYW=%%~dpipythonw.exe"
  )
)
if not defined PYW (
  echo.
  echo  [ERROR] Python not found on this machine.
  echo  This app needs Python 3.10+ ^(standard library only, no pip packages^).
  echo  Download: https://www.python.org/downloads/
  echo  Tick "Add python.exe to PATH" during setup, then run this script again.
  echo.
  pause
  exit /b 1
)

echo Starting the service, please wait...
start "" "%PYW%" main.py --no-browser

rem ---------------------------------------------------------------
rem 3) wait until the port answers, then open the browser (max 20s)
rem ---------------------------------------------------------------
for /l %%n in (1,1,20) do (
  ping -n 2 127.0.0.1 >nul
  curl -s -o nul --max-time 1 http://127.0.0.1:8848/api/state
  if not errorlevel 1 goto :ready
)

echo.
echo  [WARNING] No response within 20 seconds, the service failed to start.
if exist "data\startup.log" (
  echo  Last lines of data\startup.log:
  powershell -NoProfile -Command "Get-Content 'data\startup.log' -Tail 12" 2>nul
)
echo  For full error output, run the "debug" script in this folder.
echo.
pause
exit /b 1

:ready
echo Service is ready, opening http://127.0.0.1:8848/
start "" http://127.0.0.1:8848/
exit /b 0
