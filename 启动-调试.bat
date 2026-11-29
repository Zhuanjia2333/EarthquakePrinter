@echo off
cd /d "%~dp0"
set "PY="
for /d %%d in ("%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\*\python") do (
  if exist "%%d\python.exe" if not defined PY set "PY=%%d\python.exe"
)
if not defined PY (
  for /f "delims=" %%i in ('where python 2^>nul') do if not defined PY set "PY=%%i"
)
if not defined PY (
  echo.
  echo  [ERROR] Python not found. Install Python 3.10+ and add it to PATH.
  echo.
  pause
  exit /b 1
)

echo Running with full console output, close this window to stop the service.
echo.
"%PY%" main.py
if errorlevel 1 (
  echo.
  echo  The service exited with an error, see the message above.
  pause
)
