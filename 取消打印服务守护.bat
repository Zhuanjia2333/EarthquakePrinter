@echo off
setlocal
rem Remove the two scheduled tasks that keep Windows Print Spooler alive.

net session >nul 2>&1
if not errorlevel 1 goto :elevated

echo Requesting administrator rights...
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
exit /b 0

:elevated
echo Removing Spooler guard tasks...
schtasks /delete /tn "EQPrinter-KeepSpooler-OnStart" /f 2>nul
schtasks /delete /tn "EQPrinter-KeepSpooler-10Min" /f 2>nul
echo.
echo Done. The guard is removed, the Spooler service is left as it is now.
echo.
pause
