@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\pythonw.exe" (
  echo YoRHaDIve environment not found.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m localdive.control %*
