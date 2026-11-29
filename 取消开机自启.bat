@echo off
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$lnk=Join-Path ([Environment]::GetFolderPath('Startup')) 'EarthquakePrinter.lnk';" ^
 "if (Test-Path $lnk) { Remove-Item $lnk -Force; Write-Host 'Autostart shortcut removed.' } else { Write-Host 'No autostart shortcut found, nothing to do.' }"
pause
