@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$lnk=Join-Path ([Environment]::GetFolderPath('Startup')) '地震播报终端.lnk';" ^
 "if (Test-Path $lnk) { Remove-Item $lnk -Force; Write-Host '已取消开机自启。' } else { Write-Host '没有找到自启快捷方式，无需处理。' }"
pause
