@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "PY="
for /f "delims=" %%i in ('where pythonw 2^>nul') do if not defined PY set "PY=%%i"
if not defined PY (
  for /f "delims=" %%i in ('where python 2^>nul') do if not defined PY set "PY=%%i"
)
if not defined PY (
  for /d %%d in ("%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\*\python") do (
    if exist "%%d\pythonw.exe" set "PY=%%d\pythonw.exe"
  )
)
if not defined PY (
  echo.
  echo  [错误] 这台电脑没有找到 Python。
  echo  本程序需要 Python 3.10 及以上版本（纯标准库，无需安装任何第三方包）。
  echo  请到 https://www.python.org/downloads/ 下载安装，安装时勾选 "Add python.exe to PATH"。
  echo.
  pause
  exit /b 1
)

start "" "%PY%" main.py
exit /b 0
