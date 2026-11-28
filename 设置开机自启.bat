@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PYW="
for /f "delims=" %%i in ('where pythonw 2^>nul') do if not defined PYW set "PYW=%%i"
if not defined PYW (
  for /d %%d in ("%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\*\python") do (
    if exist "%%d\pythonw.exe" set "PYW=%%d\pythonw.exe"
  )
)
if not defined PYW (
  echo 未找到 pythonw.exe，请先安装 Python 3.10+ 并加入 PATH。
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$lnk=Join-Path ([Environment]::GetFolderPath('Startup')) '地震播报终端.lnk';" ^
 "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($lnk);" ^
 "$s.TargetPath='%PYW%';" ^
 "$s.Arguments='main.py --no-browser';" ^
 "$s.WorkingDirectory='%~dp0';" ^
 "$s.WindowStyle=7;" ^
 "$s.Description='地震实时播报终端（后台静默启动）';" ^
 "$s.Save();" ^
 "Write-Host ('已创建开机自启: ' + $lnk)"

echo.
echo 已设置开机自启（静默后台，不弹浏览器；控制台仍可手动打开 http://127.0.0.1:8848 ）
pause
