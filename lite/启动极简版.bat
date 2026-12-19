@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PYW="
for /f "delims=" %%i in ('where pythonw.exe 2^>nul') do (
    if not defined PYW set "PYW=%%i"
)
if not defined PYW (
    echo 未找到 pythonw.exe，请确认已安装 Python 3。
    pause
    exit /b 1
)

net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath '%PYW%' -ArgumentList '\"%~dp0lol_side_lite.pyw\" --auto-exit' -WorkingDirectory '%~dp0' -Verb RunAs"
    exit /b
)

start "" "%PYW%" "%~dp0lol_side_lite.pyw" --auto-exit
