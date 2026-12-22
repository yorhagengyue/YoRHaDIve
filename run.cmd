@echo off
rem Start YoRHaDIve without a console window. Shortcuts follow config.json. The tray menu has Quit.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m localdive %*
