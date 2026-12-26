@echo off
setlocal
if not exist "%~dp0runtime\pythonw.exe" (
    echo Extract the whole spacedive package before opening this file.
    pause
    exit /b 1
)
start "" "%~dp0runtime\pythonw.exe" -B -X utf8 -m spacedive.connect_ui
