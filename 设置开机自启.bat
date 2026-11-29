@echo off
setlocal
cd /d "%~dp0"

set "PYW="
for /d %%d in ("%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\*\python") do (
  if exist "%%d\pythonw.exe" if not defined PYW set "PYW=%%d\pythonw.exe"
)
if not defined PYW (
  for /f "delims=" %%i in ('where pythonw 2^>nul') do if not defined PYW set "PYW=%%i"
)
if not defined PYW (
  echo.
  echo  [ERROR] pythonw.exe not found. Install Python 3.10+ and add it to PATH.
  echo.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$lnk=Join-Path ([Environment]::GetFolderPath('Startup')) 'EarthquakePrinter.lnk';" ^
 "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($lnk);" ^
 "$s.TargetPath='%PYW%';" ^
 "$s.Arguments='main.py --no-browser';" ^
 "$s.WorkingDirectory='%~dp0';" ^
 "$s.WindowStyle=7;" ^
 "$s.Description='Earthquake printer - silent background start';" ^
 "$s.Save();" ^
 "Write-Host ('Startup shortcut created: ' + $lnk)"

echo.
echo  Autostart enabled: the service runs silently in background after sign-in.
echo  Open the console manually at http://127.0.0.1:8848
echo.
pause
