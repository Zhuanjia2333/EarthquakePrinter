@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  for /d %%d in ("%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\*\python") do (
    if exist "%%d\python.exe" set "PY=%%d\python.exe"
  )
)
if not defined PY (
  echo 未找到 Python，请先安装 Python 3.10+
  pause
  exit /b 1
)
"%PY%" main.py
if errorlevel 1 pause
