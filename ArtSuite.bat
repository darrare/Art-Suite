@echo off
rem Double-click to open ArtSuite.
cd /d "%~dp0"
if not exist "venv\Scripts\pythonw.exe" (
    echo ArtSuite's "venv" folder is missing, so it can't start.
    echo Ask Claude to set it up again from requirements.txt.
    pause
    exit /b 1
)
start "" "venv\Scripts\pythonw.exe" main.py
