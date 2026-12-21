@echo off
rem Start localdive without a console window. Ctrl+Space opens and minimizes it; the tray icon has Quit.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m localdive %*
