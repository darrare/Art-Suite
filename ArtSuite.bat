@echo off
rem Double-click to open ArtSuite.
cd /d "%~dp0"
if not exist "venv\Scripts\pythonw.exe" (
    echo ArtSuite isn't set up yet.
    echo Double-click setup.bat first. It only has to run once.
    pause
    exit /b 1
)
start "" "venv\Scripts\pythonw.exe" main.py
