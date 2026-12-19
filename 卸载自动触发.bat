@echo off
chcp 65001 >nul
set "PS_SCRIPT=%~dp0setup_trigger.ps1"
powershell -NoProfile -Command "$argList = '-NoProfile -ExecutionPolicy Bypass -File \"' + $env:PS_SCRIPT + '\" -Action uninstall -Pause'; Start-Process powershell.exe -Verb RunAs -ArgumentList $argList"
