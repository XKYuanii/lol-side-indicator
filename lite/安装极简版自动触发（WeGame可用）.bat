@echo off
chcp 65001 >nul
set "PS_SCRIPT=%~dp0..\setup_trigger.ps1"
set "PYW="
for /f "delims=" %%i in ('where pythonw.exe 2^>nul') do (
    if not defined PYW set "PYW=%%i"
)
powershell -NoProfile -Command "$argList = '-NoProfile -ExecutionPolicy Bypass -File \"' + $env:PS_SCRIPT + '\" -Action install -Edition lite -PywPath \"' + $env:PYW + '\" -Pause'; Start-Process powershell.exe -Verb RunAs -ArgumentList $argList"
