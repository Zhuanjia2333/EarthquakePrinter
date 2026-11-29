@echo off
setlocal
cd /d "%~dp0"

rem ---------------------------------------------------------------
rem Fix Windows Print Spooler: restore Autostart and start it now.
rem Requires administrator rights, UAC prompt will appear.
rem ---------------------------------------------------------------
net session >nul 2>&1
if not errorlevel 1 goto :elevated

echo Requesting administrator rights...
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
exit /b 0

:elevated
echo.
echo [1/3] Set Print Spooler startup type to Automatic
sc.exe config Spooler start= auto

echo.
echo [2/3] Start Print Spooler
sc.exe start Spooler

echo.
echo [3/3] Current state
sc.exe query Spooler

echo.
echo Done. Printing should work now.
echo If it stops again after a reboot, an optimizer software keeps changing it:
echo   - Microsoft PC Manager: turn off System Boost / service optimization
echo   - Or simply run this file again.
echo.
pause
